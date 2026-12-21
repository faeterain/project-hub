from datetime import datetime
from pathlib import Path

_SUMMARY_DEFAULTS = {
    "id": "",
    "tool": "",
    "sub": False,
    "parent": "",
    "title": "",
    "project": "",
    "start": "",
    "end": "",
    "minutes": 0,
    "tokens": 0,
    "turns": 0,
    "model": "",
    "last": "",
    "brief_tokens": 0,
    "full_tokens": 0,
    "running": False,
    "last_files": [],
}


def _day(ts: str) -> str:
    # Match JS day() on empty or invalid timestamps
    if not ts:
        return "NaN-aN-aN"
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return "NaN-aN-aN"
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%Y-%m-%d")


def _in_range(start: str, end: str, frm: str, to: str) -> bool:
    return (not frm or _day(end) >= frm) and (not to or _day(start) <= to)


def _visible(s: dict, frm: str, to: str, tool: str) -> bool:
    if tool and s.get("tool") != tool:
        return False
    return _in_range(s.get("start", ""), s.get("end", ""), frm, to)


def _parse_offset(cursor: str) -> int:
    if isinstance(cursor, str) and cursor.isascii() and cursor.isdecimal():
        try:
            return int(cursor)
        except ValueError:
            return 0
    return 0


def _clamp_limit(limit: int) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        return 50
    return max(1, min(200, n))


def _paginate(items: list[dict], limit: int, cursor: str) -> dict:
    step = _clamp_limit(limit)
    offset = _parse_offset(cursor)
    total = len(items)
    page = items[offset : offset + step]
    next_cursor = str(offset + step) if offset + step < total else None
    return {"items": page, "next_cursor": next_cursor, "total": total}


def _collect(
    sessions: list[dict],
    key: str,
    id_key: str,
    *,
    q: str,
    q_fields: tuple[str, ...],
    accept,
) -> list[dict]:
    seen: set[str] = set()
    deduped: list[dict] = []
    for s in sessions:
        title = s.get("title", "")
        sid = s.get("id", "")
        for item in s.get(key) or ():
            ident = item.get(id_key, "")
            if ident in seen or not accept(s, item):
                continue
            seen.add(ident)
            deduped.append({**item, "session": title, "session_id": sid})

    # Dedupe during traversal before sorting to match page.html collect()
    deduped.sort(key=lambda x: x.get("at", ""), reverse=True)

    if q:
        ql = q.lower()
        deduped = [
            item
            for item in deduped
            if ql in " ".join(item.get(f) or "" for f in q_fields).lower()
        ]

    return deduped


def session_summary(s: dict) -> dict:
    """Return session metadata with file, draft, and URL counts instead of full lists."""
    out = {k: s.get(k, default) for k, default in _SUMMARY_DEFAULTS.items()}
    out["last_files"] = list(out["last_files"])[:12]
    files = s.get("files") or ()
    out["n_files"] = len(files)
    out["n_drafts"] = sum(1 for f in files if f.get("draft"))
    out["n_urls"] = len(s.get("urls") or ())
    return out


def list_sessions(
    data: dict,
    project: str | None = None,
    limit: int = 50,
    cursor: str = "",
) -> dict:
    """Return paginated session summaries sorted newest end first."""
    sessions = [
        s
        for s in data.get("sessions") or ()
        if not project or s.get("project") == project
    ]
    sessions.sort(key=lambda s: s.get("end", ""), reverse=True)
    return _paginate([session_summary(s) for s in sessions], limit, cursor)


def list_files(
    data: dict,
    project: str | None = None,
    *,
    drafts: bool = False,
    frm: str = "",
    to: str = "",
    tool: str = "",
    q: str = "",
    old: str = "",
    ext: str = "",
    sort: str = "",
    limit: int = 50,
    cursor: str = "",
) -> dict:
    """Return paginated deduplicated files matching page.html collect() rules."""
    sessions = [s for s in data.get("sessions") or () if _visible(s, frm, to, tool)]

    def accept(_s: dict, f: dict) -> bool:
        if project and f.get("project") != project:
            return False
        if not drafts and f.get("draft"):
            return False
        if project and f.get("at") and not _in_range(f["at"], f["at"], frm, to):
            return False
        return True

    items = _collect(
        sessions,
        "files",
        "path",
        q=q,
        q_fields=("short", "session"),
        accept=accept,
    )
    pinned = {pin["path"] for pin in data.get("pins", [])
              if _valid_pin(pin) and pin["project"] == project}
    if not q:
        items = [item for item in items if item.get("old") or item["path"] not in pinned]
    exts = sorted({Path(item["path"]).suffix.lower() for item in items if item.get("path") and Path(item["path"]).suffix})
    if ext:
        ext_norm = ext.lower() if ext.startswith(".") else "." + ext.lower()
        items = [item for item in items if Path(item.get("path", "")).suffix.lower() == ext_norm]
    old_total = sum(1 for item in items if item.get("old"))
    if old == "0":
        items = [item for item in items if not item.get("old")]
    elif old == "1":
        items = [item for item in items if item.get("old")]
    if sort == "name":
        items.sort(key=lambda x: (Path(x.get("path", "")).name.lower(), x.get("path", "").lower()))
    res = _paginate(items, limit, cursor)
    res["old_total"] = old_total
    res["exts"] = exts
    return res


def list_urls(
    data: dict,
    project: str | None = None,
    *,
    frm: str = "",
    to: str = "",
    tool: str = "",
    q: str = "",
    limit: int = 50,
    cursor: str = "",
) -> dict:
    """Return paginated deduplicated URLs matching page.html projectLinks() rules."""
    sessions = [
        s
        for s in data.get("sessions") or ()
        if (not project or s.get("project") == project) and _visible(s, frm, to, tool)
    ]
    items = _collect(
        sessions,
        "urls",
        "url",
        q=q,
        q_fields=("url", "session"),
        accept=lambda _s, _u: True,
    )
    return _paginate(items, limit, cursor)


def _valid_pin(pin) -> bool:
    return (isinstance(pin, dict) and isinstance(pin.get("project"), str) and bool(pin["project"])
            and isinstance(pin.get("path"), str) and bool(pin["path"]))


def pinned_files(data: dict) -> list[dict]:
    """Resolve each pin to its newest listed copy."""
    newest = {}
    for session in data.get("sessions", []):
        for file in session.get("files") or ():
            path = file.get("path")
            if path not in newest or (file.get("at") or "") > (newest[path].get("at") or ""):
                newest[path] = {**file, "session": session.get("title", ""), "session_id": session.get("id", "")}
    return [{**newest[pin["path"]], "project": pin["project"]}
            for pin in data.get("pins", []) if _valid_pin(pin) and pin["path"] in newest]
