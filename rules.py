from collections import Counter
from datetime import datetime, timezone
import functools
import os
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit, urlunsplit

UNKNOWN = "Chưa phân loại"

PROJECT_RULES: list[tuple[str, tuple[str, ...], re.Pattern[str]]] = [
    ("C-CodeX", ("Work/ZP/formbuilder-main/ccodex", "Work/CCodex"), re.compile(r"c-?codex")),
    ("ZP TH EDI", ("Work/ZP/formbuilder-main/zp",), re.compile(r"workato|thedi|formbuilder|rama\b")),
    ("Presale", ("Work/ZP/formbuilder-main/my-presale", "Work/presale-hub"), re.compile(r"presale|proposal|deal\b")),
    ("Web / Dojo", ("Work/ZP/formbuilder-main/web",), re.compile(r"dojo|portal")),
    ("Personal", ("Work/ZP/formbuilder-main/personal", "Work/wearos", "Work/newtab-ext"), re.compile(r"\bcv\b|phỏng vấn|pet ")),
]

_VER_RE = re.compile(r"^(.*)[_-][vV](\d+)$")
_DATE_RE = re.compile(r"^(.*)[_-](\d{4})(?:-(\d{2})-(\d{2})|(\d{2})(\d{2}))$")
_DRAFT_DIRS = ("/.agents/", "/.claude/", "/memory/", "/tmp/", "/private/tmp/", "/node_modules/")
_SECRET_KEY_RE = re.compile(r"token|sig|key|secret|password|auth|jwt|credential", re.I)


# Tests patching PROJECT_RULES must call folder_project.cache_clear()
@functools.lru_cache(maxsize=65536)
def folder_project(path: str, home: Path) -> str | None:
    """Return the project name matching a path under home, or None."""
    if not path:
        return None
    norm = path.rstrip("/")
    for name, rel_roots, _ in PROJECT_RULES:
        for rel in rel_roots:
            root = str(home / rel).rstrip("/")
            if norm == root or norm.startswith(root + "/"):
                return name
    return None


def project_for(session: dict, home: Path, choices: dict[str, str], tree: dict[str, str]) -> str:
    """Determine project for a session by priority: choice > tree > files > cwd > title > UNKNOWN."""
    sid = session.get("id", "")
    if sid in choices and choices[sid]:
        return choices[sid]
    if sid in tree and tree[sid]:
        return tree[sid]

    hits = Counter()
    for f in session.get("files") or []:
        proj = folder_project(f.get("path", ""), home)
        if proj:
            hits[proj] += 1
    if hits:
        return hits.most_common(1)[0][0]

    cwd_proj = folder_project(session.get("cwd", ""), home)
    if cwd_proj:
        return cwd_proj

    head = (session.get("head") or "").lower()
    for name, _, pat in PROJECT_RULES:
        if pat.search(head):
            return name
    return UNKNOWN


def version_key(path: str) -> tuple[tuple[str, str], int]:
    """Return ((base_path, ext), version_number) for versioned filenames."""
    stem, ext = os.path.splitext(path)
    m = _VER_RE.match(stem)
    if m:
        return (m.group(1), ext), int(m.group(2))
    m = _DATE_RE.match(stem)
    if m:
        y = m.group(2)
        mo = m.group(3) or m.group(5)
        d = m.group(4) or m.group(6)
        return (m.group(1), ext), int(f"{y}{mo}{d}")
    return (stem, ext), 1


def _parse_epoch(ts: str) -> float:
    if not ts:
        return 0.0
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def mark_old(files: dict[str, str], overrides: dict[str, str]) -> dict[str, str]:
    """Return {path: reason} for old or missing files, applying user overrides."""
    exists_map: dict[str, bool] = {}
    edited: dict[str, float] = {}
    best: dict[tuple[str, str], tuple[int, str]] = {}

    for path, log_ts in files.items():
        exists = os.path.exists(path)
        exists_map[path] = exists
        mtime = os.stat(path).st_mtime if exists else 0.0
        edited[path] = max(mtime, _parse_epoch(log_ts))
        if exists:
            k, ver = version_key(path)
            if ver > best.get(k, (0, ""))[0]:
                best[k] = (ver, path)

    old: dict[str, str] = {}
    for path in files:
        if not exists_map[path]:
            old[path] = "đã xoá"
            continue
        k, ver = version_key(path)
        top_ver, newer = best.get(k, (ver, path))
        if top_ver > ver and edited[newer] >= edited[path]:
            old[path] = f"đã có {os.path.basename(newer)}"

    for path, state in overrides.items():
        if state == "current":
            old.pop(path, None)
        elif state == "old" and path in files:
            old[path] = "bạn đánh dấu cũ"

    return old


def is_draft(path: str) -> bool:
    """Return True for hidden/draft filenames and noise directories."""
    name = os.path.basename(path)
    return name.startswith((".", "agy_brief")) or any(d in path for d in _DRAFT_DIRS)


def _mask_params(raw: str) -> str:
    if not raw or "=" not in raw:
        return raw
    parts = []
    for item in raw.split("&"):
        if "=" in item:
            k, _ = item.split("=", 1)
            if _SECRET_KEY_RE.search(unquote(k)):
                parts.append(f"{k}=***")
                continue
        parts.append(item)
    return "&".join(parts)


def mask_url(url: str) -> str:
    """Mask userinfo passwords and sensitive query/fragment parameters in a URL."""
    parts = urlsplit(url)
    netloc = parts.netloc
    if "@" in netloc:
        userinfo, host = netloc.rsplit("@", 1)
        if ":" in userinfo:
            netloc = f"***@{host}"
    query = _mask_params(parts.query)
    fragment = _mask_params(parts.fragment)
    return urlunsplit((parts.scheme, netloc, parts.path, query, fragment))
