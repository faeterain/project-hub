from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from claude_log import DOC_EXTS, PROMPT_SKIP, REMINDER_RE, TOKEN_KEYS, URL_RE, URL_SKIP_RE, _TS_RE, ClaudeLog, _iso_utc, _text_of

CACHE_VERSION = 6  # bump when parsing changes, so cached sessions are parsed again


def _parse_claude_main(path: Path, home: Path | None = None) -> dict | None:
    log = ClaudeLog(home, path.stem)
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.endswith("\n"):
                log.feed(line)
    return log.result()


def scan_claude(home: Path, cache: dict) -> list[dict]:
    """Scan Claude Code session logs under home."""
    projects_dir = home / ".claude" / "projects"
    if not projects_dir.exists():
        return []

    sessions: list[dict] = []
    for path in sorted(projects_dir.glob("*/*.jsonl")):
        st = path.stat()
        key = str(path)
        cached = cache.get(key)
        if isinstance(cached, list) and len(cached) == 3 and cached[0] == st.st_mtime and cached[1] == st.st_size:
            sess = cached[2]
        else:
            sess = _parse_claude_main(path, home=home)
            cache[key] = [st.st_mtime, st.st_size, sess]
        if sess is not None:
            sessions.append(sess)

    return sessions


def open_ro(path: Path) -> sqlite3.Connection:
    """Open a live SQLite file read-only so committed WAL frames are visible (immutable=1 ignores the -wal)."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        con.execute("select 1 from sqlite_master limit 1")  # fails here, not later, if the -shm cannot be used
        return con
    except sqlite3.OperationalError:
        # shortcut: checkpointed data only, but never locks; used when the -shm file is unavailable
        return sqlite3.connect(f"file:{path}?immutable=1", uri=True)


def _query_sqlite(path: Path, sql: str) -> list[tuple]:
    if not path.exists():
        return []
    con = open_ro(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _raw_row(sid: str, tool: str, sub: bool, title: str, end: str, tokens: int = 0, model: str = "", parent: str = "", cwd: str = "", head: str = "") -> dict:
    clean_title = " ".join(title.split())[:90] or "(không tên)"
    return {
        "id": sid,
        "tool": tool,
        "sub": sub,
        "parent": parent,
        "title": clean_title,
        "start": end,
        "end": end,
        "minutes": 0,
        "tokens": tokens or 0,
        "turns": 0,
        "model": model,
        "last": "",
        "brief_tokens": 0,
        "full_tokens": 0,
        "files": [],
        "urls": [],
        "cwd": cwd,
        "head": head or clean_title,
    }


def scan_codex(home: Path) -> list[dict]:
    """Scan Codex CLI sqlite database under home."""
    db = home / ".codex" / "state_5.sqlite"
    if not db.exists():
        return []
    spawned = dict(_query_sqlite(db, "select child_thread_id, parent_thread_id from thread_spawn_edges"))
    rows = _query_sqlite(
        db,
        "select id, coalesce(nullif(name,''), title), first_user_message, cwd, updated_at, tokens_used, source, originator, model from threads",
    )
    sessions = []
    for sid, title, first, cwd, updated, tokens, source, origin, model in rows:
        name = title or first or ""
        is_sub = (source or "").startswith('{"subagent') or origin == "codex_exec"
        end = datetime.fromtimestamp(updated, timezone.utc).isoformat() if updated is not None else ""
        head = (name + " " + (first or "")[:800]).strip()
        sessions.append(_raw_row(sid, "Codex", is_sub, name, end, tokens or 0, model or "", spawned.get(sid, ""), cwd or "", head))
    return sessions


def scan_agy(home: Path, warnings: list[str] | None = None) -> list[dict]:
    """Scan agy conversation summary databases under home; a broken one is reported in warnings."""
    seen: set[str] = set()
    sessions: list[dict] = []
    for d in ("antigravity", "antigravity-cli"):
        db = home / ".gemini" / d / "conversation_summaries.db"
        try:
            rows = _query_sqlite(
                db,
                "select conversation_id, title, preview, workspace_uris, last_modified_time, nesting_depth, parent_conversation_id from conversation_summaries",
            )
        except Exception as e:
            if warnings is None:
                raise
            warnings.append(f"agy ({d}): {e}")
            continue
        for sid, title, preview, uris, modified, depth, parent in rows:
            if sid in seen:
                continue
            seen.add(sid)
            name = title or preview or ""
            try:
                uri_list = json.loads(uris or "[]")
            except ValueError:
                uri_list = []
            cwd = (uri_list[0] if uri_list else "").removeprefix("file://")
            is_sub = (depth or 0) > 0 or (preview or "").startswith("[")
            if isinstance(modified, (int, float)):
                end = datetime.fromtimestamp(modified, timezone.utc).isoformat()
            else:
                dt = _iso_utc(str(modified))
                end = dt.isoformat() if dt is not None else ""
            head = (name + " " + (preview or "")[:800]).strip()
            sessions.append(_raw_row(sid, "agy", is_sub, name, end, parent=parent or "", cwd=cwd, head=head))
    return sessions


def scan_all(home: Path, cache_path: Path | None = None) -> tuple[list[dict], list[str]]:
    """Scan Claude, Codex and agy sources; return (sessions newest first, warnings)."""
    cache: dict = {}
    if cache_path is not None and cache_path.exists():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("version") == CACHE_VERSION:
                cache = loaded
        except (OSError, ValueError):
            cache = {}

    sessions: list[dict] = []
    warnings: list[str] = []
    for label, fn in (
        ("Claude", lambda: scan_claude(home, cache)),
        ("Codex", lambda: scan_codex(home)),
        ("agy", lambda: scan_agy(home, warnings)),
    ):
        try:
            sessions.extend(fn())
        except Exception as e:
            warnings.append(f"{label}: {e}")

    if cache_path is not None:
        cache["version"] = CACHE_VERSION
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=cache_path.parent, prefix=".cache-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(cache, f, ensure_ascii=False)
                os.replace(tmp, cache_path)
            except Exception:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
        except OSError:
            pass

    # sub-agent runs carry no documents and outnumber real sessions, so they are not listed
    sessions = [s for s in sessions if not s["sub"]]
    sessions.sort(key=lambda s: s["end"], reverse=True)
    return sessions, warnings
