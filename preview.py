from concurrent.futures import ThreadPoolExecutor
import functools
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from urllib.parse import quote, unquote

import store

RENDERER_VERSION = "fullscreen-5"
MAX_FILE_BYTES = 50 * 1024 * 1024
SUBPROCESS_TIMEOUT = 40
MAX_PNG_WORKERS = 8

PREVIEW_TYPES = {
    ".docx": ("office", "Preview.html"),
    ".xlsx": ("office", "Preview.html"),
    ".pptx": ("slides", "slides.html"),
    ".md": ("markdown", "markdown.html"),
    ".html": ("html", "page.html"),
    ".csv": ("text", "text.html"),
    ".pdf": ("pdf", "document.pdf"),
    ".png": ("image", "image.png"),
}

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
}

NO_CSP_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".gif"}
_ROOT = Path(__file__).resolve().parent
_VENDOR_MD = _ROOT / "vendor" / "markdown-it.min.js"
_SLIDES_PAGE = _ROOT / "slides.html"
_SLIDES_LIB = _ROOT / "vendor" / "pptx-renderer" / "pptx-renderer.js"
# the only files a slides page loads with fetch/import, which need CORS from its sandboxed (null) origin
_SLIDES_CORS = {"pptx-renderer.js", "deck.pptx"}
_LOCKS_GUARD = threading.Lock()
_KEY_LOCKS: dict[str, threading.Lock] = {}

_DOC_CSS = (
    ":root{color-scheme:dark;--bg:#111827;--text:#F8FAFC;--muted:#CBD5E1;--line:#1E293B;--quote-line:#334155;--code-bg:#0B101B;--link:#60A5FA}"
    ':root[data-look="clear"]{color-scheme:light;--bg:#FFFFFF;--text:#111113;--muted:#3F434A;--line:#E8E9EC;--quote-line:#CBD5E1;--code-bg:#F4F4F3;--link:#15803D}'
    "*{box-sizing:border-box}"
    "body{margin:0;background:var(--bg);color:var(--text);"
    'font:var(--doc-size,15px)/1.65 -apple-system,BlinkMacSystemFont,"SF Pro Text","IBM Plex Sans","Inter","Segoe UI",system-ui,sans-serif}'
    "@media (prefers-reduced-motion:no-preference){body{transition:background-color 160ms ease,color 160ms ease}}"
    ".doc{max-width:820px;margin:0 auto;padding:24px 20px;overflow-wrap:break-word}"
    "@media (min-width:1060px){.doc{max-width:min(1600px,100%);padding:28px clamp(32px,4vw,72px)}}"
    "h1,h2,h3,h4{line-height:1.3;margin:1.3em 0 .5em}"
    "a{color:var(--link)}"
    "hr{border:0;border-top:1px solid var(--line);margin:1.5em 0}"
    "pre{overflow-x:auto;padding:12px 14px;border-radius:8px;background:var(--code-bg);border:1px solid var(--line);font-size:.92em}"
    'code{font-family:"SF Mono","JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.92em}'
    "code:not(pre code){background:var(--code-bg);padding:1px 5px;border-radius:4px}"
    "pre code{font-size:.96em}"
    ".table-wrap{overflow-x:auto;margin:1em 0}"
    "table{border-collapse:collapse;min-width:100%}"
    "th,td{border:1px solid var(--line);padding:6px 10px;text-align:left;vertical-align:top}"
    "th{background:var(--code-bg)}"
    "blockquote{margin:1em 0;padding-left:14px;border-left:3px solid var(--quote-line);color:var(--muted)}"
    "img{max-width:100%;height:auto}"
)

_LOOK_BOOT_JS = (
    '(function(){var p=new URLSearchParams(location.hash.slice(1));'
    'if(p.get("look")==="clear"||location.hash==="#look=clear")document.documentElement.setAttribute("data-look","clear");'
    'var fs=parseInt(p.get("fs"),10);'
    'if(fs>=12&&fs<=24)document.documentElement.style.setProperty("--doc-size",fs+"px");})();'
)

_ESCAPE_JS = (
    'document.addEventListener("keydown", function(e){\n'
    '  if (e.key === "Escape") {\n'
    '    e.preventDefault();\n'
    '    parent.postMessage({hubKey: "Escape"}, "*");\n'
    '  }\n'
    '});\n'
    'window.addEventListener("message", function(e){\n'
    '  if (e.source !== parent || !e.data) return;\n'
    '  if (e.data.hubLook === "clear" || e.data.hubLook === "default") {\n'
    '    document.documentElement.setAttribute("data-look", e.data.hubLook);\n'
    '  }\n'
    '  if (typeof e.data.hubFontSize === "number" && e.data.hubFontSize >= 12 && e.data.hubFontSize <= 24) {\n'
    '    document.documentElement.style.setProperty("--doc-size", e.data.hubFontSize + "px");\n'
    '  }\n'
    '});\n'
)


class UnsupportedTypeError(Exception):
    """Raised when the file extension is not supported by the in-page viewer."""


class FileTooLargeError(Exception):
    """Raised when the file exceeds MAX_FILE_BYTES."""


class PreviewBuildError(Exception):
    """Raised when generating or copying the preview fails or times out."""


@functools.lru_cache(maxsize=1)
def _markdown_it_js() -> str:
    return _VENDOR_MD.read_text(encoding="utf-8")


def clear_cache(home: Path) -> None:
    """Delete the preview cache directory under home."""
    shutil.rmtree(store.data_dir(home) / "preview", ignore_errors=True)


def default_quicklook(src: str, outdir: str) -> None:
    """Render Office file via macOS Quick Look into outdir/*.qlpreview/."""
    subprocess.run(
        ["qlmanage", "-p", "-o", outdir, src],
        check=True,
        timeout=SUBPROCESS_TIMEOUT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def default_to_png(pdf: str, png: str) -> None:
    """Convert a PDF attachment to PNG via macOS sips."""
    subprocess.run(
        ["sips", "-s", "format", "png", pdf, "--out", png],
        check=True,
        timeout=SUBPROCESS_TIMEOUT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


_MD_IMG_RE = re.compile(r"(!\[[^\]\n]*\]\()(<[^>\n]+>|[^)\s\n]+)((?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'))?\))")
_IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg")
MAX_IMG_BYTES = 10 * 1024 * 1024


def _stage_markdown_images(text: str, src_path: Path, stage_dir: Path) -> str:
    """Copy local images the markdown points to next to the preview and rewrite the links to them."""
    copied: dict[str, str] = {}

    def repl(m: re.Match) -> str:
        target = m.group(2).strip("<>")
        low = target.lower()
        if "://" in low or low.startswith(("data:", "/", "#")) or not low.endswith(_IMG_EXTS):
            return m.group(0)
        if target not in copied:
            img = (src_path.parent / unquote(target)).resolve()
            try:
                ok = img.is_file() and img.stat().st_size <= MAX_IMG_BYTES
            except OSError:
                ok = False
            if not ok:
                return m.group(0)
            name = f"img/{len(copied)}{img.suffix.lower()}"
            (stage_dir / "img").mkdir(exist_ok=True)
            shutil.copyfile(img, stage_dir / name)
            copied[target] = name
        return f"{m.group(1)}{copied[target]}{m.group(3)}"

    return _MD_IMG_RE.sub(repl, text)


def _render_markdown_html(src_path: Path, stage_dir: Path | None = None) -> str:
    text = src_path.read_text(encoding="utf-8", errors="replace")
    if stage_dir is not None:
        text = _stage_markdown_images(text, src_path, stage_dir)
    escaped_json = (
        json.dumps(text, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return (
        "<!doctype html>\n<html lang=\"vi\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<script>{_LOOK_BOOT_JS}\n{_markdown_it_js()}</script>\n"
        f"<style>{_DOC_CSS}</style>\n"
        "</head>\n<body>\n"
        "<main id=\"doc\" class=\"doc\"></main>\n"
        f"<script>\n{_ESCAPE_JS}(function(){{\n"
        f"  const src = {escaped_json};\n"
        "  const md = window.markdownit({ html: false, linkify: true });\n"
        "  const orig = md.renderer.rules.link_open || function(t, i, o, e, s) { return s.renderToken(t, i, o); };\n"
        "  md.renderer.rules.link_open = function(t, i, o, e, s) {\n"
        "    t[i].attrSet(\"target\", \"_blank\");\n"
        "    t[i].attrSet(\"rel\", \"noopener noreferrer\");\n"
        "    return orig(t, i, o, e, s);\n"
        "  };\n"
        "  const el = document.getElementById(\"doc\");\n"
        "  el.innerHTML = md.render(src);\n"
        "  el.querySelectorAll(\"table\").forEach(function(t) {\n"
        "    const w = document.createElement(\"div\");\n"
        "    w.className = \"table-wrap\";\n"
        "    t.parentNode.insertBefore(w, t);\n"
        "    w.appendChild(t);\n"
        "  });\n"
        "})();\n</script>\n</body>\n</html>\n"
    )


def _render_text_html(src_path: Path) -> str:
    text = src_path.read_text(encoding="utf-8", errors="replace")
    return (
        "<!doctype html>\n<html lang=\"vi\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<script>{_LOOK_BOOT_JS}</script>\n"
        f"<style>{_DOC_CSS}</style>\n"
        "</head>\n<body>\n"
        f"<main class=\"doc\"><pre>{html.escape(text)}</pre></main>\n"
        f"<script>{_ESCAPE_JS}</script>\n"
        "</body>\n</html>\n"
    )


def _convert_pdf_attachments(stage_dir: Path, to_png) -> None:
    pdfs = [
        p for p in stage_dir.rglob("*")
        if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".pdf"
    ]
    if not pdfs:
        return

    def _convert_one(pdf_path: Path) -> tuple[str, str] | None:
        fd, png_name = tempfile.mkstemp(prefix=".preview-", suffix=".png", dir=pdf_path.parent)
        os.close(fd)
        png_path = Path(png_name)
        try:
            to_png(str(pdf_path), str(png_path))
        except Exception:
            png_path.unlink(missing_ok=True)
            return None
        if not png_path.is_file() or png_path.stat().st_size == 0:
            png_path.unlink(missing_ok=True)
            return None
        return pdf_path.name, png_path.name

    converted: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=min(MAX_PNG_WORKERS, len(pdfs))) as pool:
        for res in pool.map(_convert_one, pdfs):
            if res is None:
                continue
            old_name, new_name = res
            converted[old_name] = new_name
            q_old, q_new = quote(old_name), quote(new_name)
            if q_old != old_name:
                converted[q_old] = q_new

    if not converted:
        return

    alts = "|".join(re.escape(k) for k in sorted(converted, key=len, reverse=True))
    pat = re.compile(rf"(?<![A-Za-z0-9._-])({alts})(?![A-Za-z0-9._-])")
    for asset in stage_dir.rglob("*"):
        if not asset.is_file() or asset.is_symlink() or asset.suffix.lower() not in (".html", ".css"):
            continue
        raw = asset.read_text(encoding="utf-8", errors="replace")
        updated = pat.sub(lambda m: converted[m.group(1)], raw)
        if updated != raw:
            asset.write_text(updated, encoding="utf-8")


def _build_office(src_path: Path, stage_dir: Path, preview_root: Path, key: str, quicklook, to_png) -> None:
    ql_tmp = Path(tempfile.mkdtemp(dir=preview_root, prefix=f".ql-{key}-"))
    try:
        quicklook(str(src_path), str(ql_tmp))
        ql_dirs = sorted(
            d for d in ql_tmp.glob("*.qlpreview")
            if d.is_dir() and not d.is_symlink() and (d / "Preview.html").is_file()
        )
        if not ql_dirs:
            raise PreviewBuildError("Quick Look produced no Preview.html")
        for item in ql_dirs[0].iterdir():
            shutil.move(str(item), str(stage_dir / item.name))
    finally:
        shutil.rmtree(ql_tmp, ignore_errors=True)
    _convert_pdf_attachments(stage_dir, to_png)


def _lock_for(cache_dir: Path) -> threading.Lock:
    k = str(cache_dir)
    with _LOCKS_GUARD:
        lock = _KEY_LOCKS.get(k)
        if lock is None:
            lock = threading.Lock()
            _KEY_LOCKS[k] = lock
        return lock


def build_preview(home: Path, fp: str, quicklook=None, to_png=None, fallback=False) -> tuple[Path, str, str]:
    """Return (cache_dir, kind, entry_name) for fp, converting and caching atomically.

    fallback swaps the slides view of a pptx for the Quick Look one.
    """
    ext = Path(fp).suffix.lower()
    spec = PREVIEW_TYPES.get(ext)
    if spec is None:
        raise UnsupportedTypeError(ext)
    kind, name = spec
    if fallback and kind == "slides":
        kind, name = "office", "Preview.html"

    src_path = Path(fp)
    try:
        st = src_path.stat()
    except OSError as e:
        raise PreviewBuildError(str(e)) from e
    if st.st_size > MAX_FILE_BYTES:
        raise FileTooLargeError(fp)

    raw_key = f"{fp}|{st.st_mtime_ns}|{st.st_size}|{kind}|{RENDERER_VERSION}".encode("utf-8")
    key = hashlib.sha256(raw_key).hexdigest()[:32]
    preview_root = store.data_dir(home) / "preview"
    cache_dir = preview_root / key

    ql_fn = quicklook or default_quicklook
    png_fn = to_png or default_to_png

    with _lock_for(cache_dir):
        if cache_dir.is_dir() and (cache_dir / name).is_file():
            return cache_dir, kind, name

        preview_root.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(dir=preview_root, prefix=f".stage-{key}-"))
        try:
            if kind == "office":
                _build_office(src_path, stage_dir, preview_root, key, ql_fn, png_fn)
            elif kind == "slides":
                shutil.copyfile(src_path, stage_dir / "deck.pptx")
                shutil.copyfile(_SLIDES_LIB, stage_dir / "pptx-renderer.js")
                shutil.copyfile(_SLIDES_PAGE, stage_dir / name)
            elif kind == "markdown":
                (stage_dir / name).write_text(_render_markdown_html(src_path, stage_dir), encoding="utf-8")
            elif kind == "text":
                (stage_dir / name).write_text(_render_text_html(src_path), encoding="utf-8")
            else:
                shutil.copyfile(src_path, stage_dir / name)

            if not (stage_dir / name).is_file():
                raise PreviewBuildError("Missing preview output")
            os.replace(stage_dir, cache_dir)
        except Exception as e:
            shutil.rmtree(stage_dir, ignore_errors=True)
            if isinstance(e, PreviewBuildError):
                raise
            raise PreviewBuildError(str(e)) from e

    return cache_dir, kind, name


def resolve_view_file(cache_dir: Path, raw_name: str) -> tuple[Path, str] | None:
    """Resolve raw_name safely inside cache_dir, rejecting traversal, symlinks, and non-files."""
    rel = unquote(raw_name)
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    if not cache_dir.is_dir():
        return None

    cur = cache_dir
    for p in parts:
        cur = cur / p
        if cur.is_symlink():
            return None

    try:
        root = cache_dir.resolve(strict=True)
        target = cur.resolve(strict=True)
        st = cur.lstat()
    except (OSError, RuntimeError, ValueError):
        return None

    if target == root or not target.is_relative_to(root) or not stat.S_ISREG(st.st_mode):
        return None
    return cur, rel


def content_type_for(rel_name: str) -> str:
    """Return Content-Type for rel_name based on its extension."""
    return CONTENT_TYPES.get(Path(rel_name).suffix.lower(), "application/octet-stream")


def cors_for(cache_dir: Path, rel_name: str) -> str | None:
    """Return the Access-Control-Allow-Origin value, only for what a slides page has to load."""
    if rel_name in _SLIDES_CORS and (cache_dir / "slides.html").is_file():
        return "null"
    return None


def csp_for(host: str, ticket: str, rel_name: str) -> str | None:
    """Return the Content-Security-Policy header value, or None for pdf/raster images."""
    if Path(rel_name).suffix.lower() in NO_CSP_EXTS:
        return None
    prefix = f"http://{host}/view/{ticket}/"
    sandbox = (
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox"
        if rel_name == "markdown.html"
        else "sandbox allow-scripts"
    )
    slides = rel_name == "slides.html"
    blob = " blob:" if slides else ""
    connect = f"{prefix}deck.pptx" if slides else "'none'"
    return (
        f"{sandbox}; default-src 'none'; script-src {prefix} 'unsafe-inline'; "
        f"style-src {prefix} 'unsafe-inline'; img-src {prefix} data:{blob}; font-src {prefix} data:{blob}; "
        f"frame-src {prefix}; connect-src {connect}; form-action 'none'; base-uri 'none'"
    )
