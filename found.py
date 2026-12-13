import os
from pathlib import Path
import re
import stat
from urllib.parse import unquote

FOUND_EXTS = (".docx", ".xlsx", ".pptx", ".pdf", ".html", ".md", ".drawio", ".png", ".csv")  # types agents write via Bash; is_session_file filters by mtime
MAX_TEXT_LEN = 100_000

_MD_HTTP_RE = re.compile(r"\]\(https?://[^)\r\n]{0,2000}\)", re.I)
_QUOTED_HTTP_RE = re.compile(r"[\"']https?://[^\"'\r\n]{0,2000}[\"']", re.I)
_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]|\\]{1,2000}", re.I)

_MD_LINK_RE = re.compile(r"\]\(([^()\r\n]{1,1000})\)")
_QUOTED_RES = (
    re.compile(r'"([^"\r\n]{1,1000})"'),
    re.compile(r"'([^'\r\n]{1,1000})'"),
    re.compile(r"`([^`\r\n]{1,1000})`"),
)
_TOKEN_RE = re.compile(r"[^\s,;\"'`<>()\[\]{}]+")
_MD_TITLE_RE = re.compile(r"""\s+(?:"[^"]*"|'[^']*')\s*$""")


def _has_found_ext(value: str) -> bool:
    low = value.lower()
    return "http://" not in low and "https://" not in low and low.endswith(FOUND_EXTS)


def _blank_spans(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    buf = list(text)
    for start, end in spans:
        for i in range(start, end):
            buf[i] = " "
    return "".join(buf)


def extract_candidates(text: str) -> list[str]:
    """Extract candidate document paths (FOUND_EXTS) from Bash commands or assistant text."""
    if not isinstance(text, str) or not text:
        return []
    work = text[:MAX_TEXT_LEN]
    work = _MD_HTTP_RE.sub(" ", work)
    work = _QUOTED_HTTP_RE.sub(" ", work)
    work = _URL_RE.sub(" ", work)

    out: list[str] = []

    md_spans: list[tuple[int, int]] = []
    for m in _MD_LINK_RE.finditer(work):
        target = _MD_TITLE_RE.sub("", m.group(1)).strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1].strip()
        decoded = unquote(target)
        if _has_found_ext(decoded):
            out.append(decoded)
            md_spans.append((m.start(1), m.end(1)))
    work = _blank_spans(work, md_spans)

    for q_re in _QUOTED_RES:
        q_spans: list[tuple[int, int]] = []
        for m in q_re.finditer(work):
            val = m.group(1).strip()
            if val.startswith("-") and "=" in val:
                val = val.split("=", 1)[1].strip()
            if _has_found_ext(val):
                out.append(val)
                q_spans.append((m.start(), m.end()))
        work = _blank_spans(work, q_spans)

    for tok in _TOKEN_RE.findall(work):
        clean = tok.lstrip("\"'`([<*").rstrip(".,;:!?)'\"`]>_*")
        if not clean:
            continue
        if "=" in clean:
            rhs = clean.split("=", 1)[1].lstrip("\"'`([<*").rstrip(".,;:!?)'\"`]>_*")
            if rhs and _has_found_ext(rhs):
                out.append(rhs)
            if not clean.startswith("-") and _has_found_ext(clean):
                out.append(clean)
        elif _has_found_ext(clean):
            out.append(clean)

    return out


def resolve_candidate(raw: str, cwd: str, home: Path | None = None) -> str | None:
    """Expand ~ and relative paths, dropping temp Office locks (~$) and node_modules."""
    if not raw:
        return None
    low = raw.lower()
    if "http://" in low or "https://" in low:
        return None

    if raw == "~" or raw.startswith("~/"):
        expanded = (str(home).rstrip("/") + raw[1:]) if home is not None else os.path.expanduser(raw)
    elif raw.startswith("~"):
        expanded = os.path.expanduser(raw)
        if expanded.startswith("~"):
            return None
    else:
        expanded = raw

    if os.path.isabs(expanded):
        norm = os.path.normpath(expanded)
    else:
        if not cwd:
            return None
        base = cwd
        if base == "~" or base.startswith("~/"):
            base = (str(home).rstrip("/") + base[1:]) if home is not None else os.path.expanduser(base)
        if not os.path.isabs(base):
            base = os.path.abspath(base)
        norm = os.path.normpath(os.path.join(base, expanded))

    if os.path.basename(norm).startswith("~$"):
        return None
    if "/node_modules/" in norm:
        return None
    return norm


def is_session_file(path: str, start_ts: float, end_ts: float) -> bool:
    """Return True if path is an existing regular file created or modified in [start-60s, end+600s]."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    win_lo = start_ts - 60.0
    win_hi = end_ts + 600.0
    birth = getattr(st, "st_birthtime", None)
    return (win_lo <= st.st_mtime <= win_hi) or (birth is not None and win_lo <= birth <= win_hi)


def collect_candidates(text: str, cwd: str, home: Path | None, at: str, out: dict[str, str]) -> None:
    """Resolve document candidates in text and record their mention timestamp."""
    if not text:
        return
    for raw in extract_candidates(text):
        norm = resolve_candidate(raw, cwd, home)
        if norm is not None:
            out[norm] = at


_CD_RE = re.compile(r"""^\s*cd\s+("[^"\r\n]+"|'[^'\r\n]+'|[^\s;&|]+)\s*(?:;|&&)""")


def command_cwd(cmd: str, cwd: str, home: Path | None = None) -> str:
    """Directory a Bash command runs in: its leading `cd <dir> ;|&&`, else the session cwd."""
    m = _CD_RE.match(cmd or "")
    if not m:
        return cwd
    d = m.group(1).strip("\"'")
    if d == "~" or d.startswith("~/"):
        d = (str(home).rstrip("/") + d[1:]) if home is not None else os.path.expanduser(d)
    return os.path.normpath(d if os.path.isabs(d) else os.path.join(cwd or "", d)) if (os.path.isabs(d) or cwd) else cwd
