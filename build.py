import json
import os
from pathlib import Path
import re

import rules
import scan
import store

ALIAS = {"Ccodex": "C-CodeX", "ZP": "ZP TH EDI"}
_SECRET_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+|\b(?:sk-|ghp_)[A-Za-z0-9_-]{8,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\beyJ(?:[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|[A-Za-z0-9_-]{20,}(?:\.[A-Za-z0-9_-]*)*)")
_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]|\\]+")


def state_db_path(home: Path) -> Path:
    """Return the Antigravity IDE state.vscdb path under home."""
    return home / "Library/Application Support/Antigravity IDE/User/globalStorage/state.vscdb"


def tree_groups(home: Path) -> dict[str, str]:
    """Read Claude Code session groups from Antigravity IDE's state.vscdb."""
    db = state_db_path(home)
    if not db.exists():
        return {}
    con = scan.open_ro(db)
    try:
        rows = con.execute("SELECT value FROM ItemTable WHERE key='Anthropic.claude-code'").fetchall()
    finally:
        con.close()

    groups_map: dict[str, str] = {}
    for (raw_val,) in rows:
        text = raw_val.decode("utf-8") if isinstance(raw_val, bytes) else raw_val
        state = json.loads(text)
        for k, groups in state.items():
            if not k.startswith("sessionGroups:") or not isinstance(groups, list):
                continue
            for g in groups:
                name = g.get("name", "")
                if not name or name == "Other":
                    continue
                mapped = ALIAS.get(name, name)
                for sid in g.get("sessionIds") or []:
                    groups_map[sid] = mapped
    return groups_map


def _short_path(path: str, home: Path) -> str:
    w_prefix = str(home / "Work/ZP/formbuilder-main") + "/"
    h_str = str(home)
    if path.startswith(w_prefix):
        return path[len(w_prefix):]
    if path == h_str or path.startswith(h_str + "/"):
        return "~" + path[len(h_str):]
    return path


def _mask_urls_in_text(text: str) -> str:
    return _SECRET_RE.sub("***", _URL_RE.sub(lambda m: rules.mask_url(m.group(0)), text))


def _load_path_map(home: Path) -> list[tuple[str, str]]:
    """Read old-to-new path prefixes from path_map.json, longest old prefix first."""
    p = store.data_dir(home) / "path_map.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    pairs = [(m["from"].rstrip("/"), m["to"].rstrip("/")) for m in raw if isinstance(m, dict) and m.get("from") and m.get("to")]
    return sorted(pairs, key=lambda x: -len(x[0]))


def _remap_path(path: str, pairs: list[tuple[str, str]]) -> str:
    """Follow a moved folder: only when the logged path is gone and the moved one exists."""
    if os.path.exists(path):
        return path
    for old, new in pairs:
        if path == old or path.startswith(old + "/"):
            cand = new + path[len(old):]
            if os.path.exists(cand):
                return cand
    return path


def _remap_files(items: list[dict], pairs: list[tuple[str, str]]) -> list[dict]:
    latest: dict[str, str] = {}
    for f in items:
        p = _remap_path(f["path"], pairs)
        if f["at"] >= latest.get(p, ""):
            latest[p] = f["at"]
    return [{"path": p, "at": a} for p, a in latest.items()]


def _format_file(f: dict, home: Path, proj: str, old_map: dict[str, str]) -> dict:
    p = f["path"]
    return {
        "path": p,
        "short": _short_path(p, home),
        "at": f["at"],
        "project": rules.folder_project(p, home) or proj,
        "old": old_map.get(p, ""),
        "draft": rules.is_draft(p),
    }


def build_data(home: Path) -> dict:
    """Scan logs, apply rules and user overrides, and return the Data contract dict."""
    raw_sessions, warnings = scan.scan_all(home, cache_path=store.data_dir(home) / "cache.json")
    st = store.load(home)
    pairs = _load_path_map(home)
    if pairs:
        for s in raw_sessions:
            s["files"] = _remap_files(s["files"], pairs)
            if s.get("last_files"):
                s["last_files"] = _remap_files(s["last_files"], pairs)
    try:
        tree = tree_groups(home)
    except Exception as e:
        warnings.append(f"state.vscdb: {e}")
        tree = {}

    choices = st["choices"]
    renames = st["renames"]
    local_titles = st["local_titles"]
    moves = st["moves"]

    assigned = {
        s["id"]: rules.project_for(s, home, choices, tree)
        for s in raw_sessions
    }
    edited: dict[str, str] = {}
    for s in raw_sessions:
        for f in s["files"]:
            p, at = f["path"], f["at"]
            if at >= edited.get(p, ""):
                edited[p] = at
    old_map = rules.mark_old(edited, st["doc_state"])

    sessions: list[dict] = []
    projects: list[str] = []
    seen_projects: set[str] = set()

    for s in raw_sessions:
        sid = s["id"]
        proj = assigned[sid]
        if proj not in seen_projects and proj != rules.UNKNOWN:
            seen_projects.add(proj)
            projects.append(proj)

        files = [_format_file(f, home, proj, old_map) for f in s["files"]]
        last_files = [_format_file(f, home, proj, old_map) for f in (s.get("last_files") or ())]
        last_files.sort(key=lambda f: f["at"], reverse=True)
        last_files.sort(key=lambda f: bool(f["old"]))
        urls = [{"url": _mask_urls_in_text(u["url"]), "at": u["at"]} for u in s["urls"]]
        sessions.append({
            "id": sid,
            "tool": s["tool"],
            "sub": s["sub"],
            "parent": s["parent"],
            "title": _mask_urls_in_text(renames.get(sid, local_titles.get(sid, s["title"]))),
            "project": proj,
            "start": s["start"],
            "end": s["end"],
            "minutes": s["minutes"],
            "tokens": s["tokens"],
            "turns": s["turns"],
            "model": s["model"],
            "last": _mask_urls_in_text(s["last"]),
            "brief_tokens": s["brief_tokens"],
            "full_tokens": s["full_tokens"],
            "running": bool(s.get("running", False)),
            "last_files": last_files,
            "files": files,
            "urls": urls,
        })

    for p in st["projects"]:
        if p and p != rules.UNKNOWN and p not in seen_projects:
            seen_projects.add(p)
            projects.append(p)
    if any(s["project"] == rules.UNKNOWN for s in sessions):
        projects.append(rules.UNKNOWN)

    queue = classify_pending(sessions, st)
    return {
        "projects": projects,
        "sessions": sessions,
        "pins": st["pins"],
        "folders": st["folders"],
        "pending": len(queue["renames"]) + len(queue["moves"]),
        "warnings": warnings,
    }


def classify_pending(sessions: list[dict], st: dict) -> dict:
    """Classify queued renames and moves by session tool from server scan."""
    tools = {s["id"]: s.get("tool", "") for s in sessions}
    renames: list[dict] = []
    moves: list[dict] = []
    local_renames = 0
    for sid, title in st["renames"].items():
        if tools.get(sid) in ("Codex", "agy"):
            local_renames += 1
        else:
            renames.append({"id": sid, "title": _mask_urls_in_text(title)})
    for sid, proj in st["moves"].items():
        if tools.get(sid) in ("Codex", "agy"):
            continue
        moves.append({"id": sid, "project": proj})
    return {
        "renames": renames,
        "moves": moves,
        "local_count": len(st.get("local_titles", {})) + local_renames,
    }
