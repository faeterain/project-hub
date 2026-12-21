from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

import store

from claude_log import DOC_EXTS, PROMPT_SKIP, REMINDER_RE, TOKEN_KEYS, URL_RE, URL_SKIP_RE, _TS_RE, ClaudeLog, _iso_utc, _text_of

LOG_STATE_VERSION = 1

CACHE_VERSION = 8  # bump when parsing changes, so cached sessions are parsed again
ACTIVE_TTL = 600  # seconds before a silent in-turn session stops showing as active


def _with_claude_running(sess: dict | None, mtime: float, now: float) -> dict | None:
    if sess is None:
        return None
    end_dt = _iso_utc(sess.get("end", ""))
    end_ok = end_dt is not None and (now - end_dt.timestamp()) < ACTIVE_TTL
    is_running = bool(sess.get("in_turn")) and (now - mtime) < ACTIVE_TTL and end_ok
    return {**sess, "running": is_running}


def _parse_claude_main(path: Path, home: Path | None = None) -> dict | None:
    log = ClaudeLog(home, path.stem)
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.endswith("\n"):
                log.feed(line)
    return _with_claude_running(log.result(), path.stat().st_mtime, time.time())


def _log_state_path(path: Path, home: Path) -> Path:
    digest = hashlib.sha1(str(path).encode()).hexdigest()[:8]
    return store.data_dir(home) / "logstate" / f"{path.stem}-{digest}.json"


def _fingerprints(f, offset: int) -> tuple[str, str]:
    length = min(4096, offset)
    f.seek(0)
    head = hashlib.sha1(f.read(length)).hexdigest()
    f.seek(offset - length)
    tail = hashlib.sha1(f.read(length)).hexdigest()
    return head, tail


def _restore_log(state: dict, home: Path, session_id: str) -> ClaudeLog:
    fresh = ClaudeLog(home, session_id).to_state()
    if not isinstance(state, dict) or state.keys() != fresh.keys():
        raise ValueError("invalid parser state keys")
    for key, default in fresh.items():
        value = state[key]
        if key in ("min_t", "max_t", "last_prompt_t"):
            valid = value is None or type(value) is int
        else:
            valid = type(value) is type(default)
        if not valid:
            raise ValueError("invalid parser state type")
    for key in ("files", "urls", "candidates", "turn_files", "turn_candidates"):
        if any(not isinstance(k, str) or not isinstance(v, str) for k, v in state[key].items()):
            raise ValueError("invalid path state")
    if any(not isinstance(v, str) for v in state["first_prompts"]):
        raise ValueError("invalid prompts")
    if any(type(v) is not int for v in state["window"]):
        raise ValueError("invalid timestamps")
    if state["evicted"] and not state["window"]:
        raise ValueError("missing time window")
    for counts in state["usage"].values():
        if not isinstance(counts, dict) or set(counts) != {"input", "output", "cache_read", "cache_write"}:
            raise ValueError("invalid usage fields")
        if any(type(v) is not int for v in counts.values()):
            raise ValueError("invalid usage counts")
    return ClaudeLog.from_state(state, home, session_id)


def parse_claude_incremental(path: Path, home: Path) -> dict | None:
    """Resume at the last complete line if the saved log still matches."""
    state_path = _log_state_path(path, home)
    log = ClaudeLog(home, path.stem)
    offset = 0
    with path.open("rb") as f:
        st = os.fstat(f.fileno())
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            candidate = saved["offset"]
            if type(candidate) is not int or not 0 <= candidate <= st.st_size:
                raise ValueError("invalid offset")
            if (type(saved["v"]) is not int or saved["v"] != LOG_STATE_VERSION
                    or type(saved.get("cache_version")) is not int or saved["cache_version"] != CACHE_VERSION
                    or saved["path"] != str(path)
                    or type(saved["inode"]) is not int or saved["inode"] != st.st_ino
                    or type(saved["size"]) is not int or saved["size"] < candidate
                    or type(saved["mtime_ns"]) is not int):
                raise ValueError("log identity changed")
            if st.st_size == saved["size"] and st.st_mtime_ns != saved["mtime_ns"]:
                raise ValueError("log rewritten")
            # shortcut: a middle rewrite followed by growth can escape both fingerprints
            if _fingerprints(f, candidate) != (saved["head"], saved["tail"]):
                raise ValueError("log bytes changed")
            restored = _restore_log(saved["state"], home, path.stem)
            restored.result()
            log, offset = restored, candidate
        except Exception:
            pass

        f.seek(offset)
        while offset < st.st_size:
            line = f.readline(st.st_size - offset)
            if not line.endswith(b"\n"):
                break
            log.feed(line.decode("utf-8", errors="ignore"))
            offset += len(line)
        head, tail = _fingerprints(f, offset)
        saved = {
            "v": LOG_STATE_VERSION, "cache_version": CACHE_VERSION, "path": str(path), "inode": st.st_ino,
            "offset": offset, "head": head, "tail": tail,
            "size": st.st_size, "mtime_ns": st.st_mtime_ns, "state": log.to_state(),
        }

    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=state_path.parent, prefix=".logstate-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(saved, f, ensure_ascii=False)
            os.replace(tmp, state_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except OSError:
        pass
    return _with_claude_running(log.result(), st.st_mtime, time.time())


def scan_claude(home: Path, cache: dict, warnings: list[str] | None = None) -> list[dict]:
    """Scan Claude Code session logs under home."""
    projects_dir = home / ".claude" / "projects"
    try:
        paths = sorted(projects_dir.glob("*/*.jsonl"))
    except OSError:
        paths = []
    state_dir = store.data_dir(home) / "logstate"
    active = {_log_state_path(path, home) for path in paths}
    for state_path in state_dir.glob("*.json"):
        if state_path in active:
            continue
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            saved_path = Path(saved["path"])
            try:
                saved_path.stat()
            except FileNotFoundError:
                state_path.unlink()
        except (OSError, ValueError, TypeError, KeyError):
            pass
    cutoff = time.time() - 3600
    for tmp in state_dir.glob(".logstate-*.tmp"):
        try:
            if tmp.stat().st_mtime < cutoff:
                tmp.unlink()
        except OSError:
            pass

    sessions: list[dict] = []
    now = time.time()
    for path in paths:
        try:
            st = path.stat()
            key = str(path)
            memo = [st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino]
            cached = cache.get(key)
            if isinstance(cached, list) and len(cached) == 5 and cached[:4] == memo:
                sess = cached[4]
            else:
                sess = parse_claude_incremental(path, home)
                cache[key] = memo + [sess]
        except FileNotFoundError:
            continue
        except OSError as e:
            if warnings is not None:
                warnings.append(f"Claude: {path}: {e}")
            continue
        if sess is not None:
            sessions.append(_with_claude_running(sess, st.st_mtime, now))

    return sessions


def open_ro(path: Path) -> sqlite3.Connection:
    """Open a live SQLite file read-only so committed WAL frames are visible (immutable=1 ignores the -wal)."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        con.execute("select 1 from sqlite_master limit 1")  # fails here, not later, if the -shm cannot be used
        return con
    except sqlite3.OperationalError:
        # shortcut: checkpointed data only when -shm is unavailable, never locks
        return sqlite3.connect(f"file:{path}?immutable=1", uri=True)


def _query_sqlite(path: Path, sql: str) -> list[tuple]:
    if not path.exists():
        return []
    con = open_ro(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}


def _codex_rollout_running(rollout_path: str, now: float) -> bool:
    if not rollout_path:
        return False
    try:
        st = os.stat(rollout_path)
    except OSError:
        return False
    if (now - st.st_mtime) >= ACTIVE_TTL:
        return False
    for tail_bytes in (262_144, 2_097_152):
        read_len = min(st.st_size, tail_bytes)
        if read_len <= 0:
            return False
        try:
            with open(rollout_path, "rb") as f:
                if read_len < st.st_size:
                    f.seek(st.st_size - read_len)
                raw = f.read(read_len)
        except OSError:
            return False
        lines = raw.decode("utf-8", errors="ignore").splitlines()
        if read_len < st.st_size and lines:
            lines = lines[1:]
        saw_json = False
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            saw_json = True
            otype = obj.get("type")
            pl = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
            ptype = pl.get("type")
            if otype == "event_msg" and ptype in ("task_complete", "turn_aborted"):
                return False
            if (otype == "event_msg" and ptype in (
                "task_started", "user_message", "agent_reasoning",
                "item_completed", "exec_command_begin", "exec_command_end",
            )) or otype == "response_item":
                return True
        if saw_json or read_len >= st.st_size:
            break
    return False


def _raw_row(sid: str, tool: str, sub: bool, title: str, end: str, tokens: int = 0, model: str = "", parent: str = "", cwd: str = "", head: str = "", running: bool = False) -> dict:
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
        "last_files": [],
        "running": running,
        "urls": [],
        "cwd": cwd,
        "head": head or clean_title,
    }


def scan_codex(home: Path) -> list[dict]:
    """Scan Codex CLI sqlite database under home."""
    db = home / ".codex" / "state_5.sqlite"
    if not db.exists():
        return []
    con = open_ro(db)
    try:
        cols = _table_columns(con, "threads")
        spawned = dict(con.execute("select child_thread_id, parent_thread_id from thread_spawn_edges").fetchall())
        rollout_col = "rollout_path" if "rollout_path" in cols else "''"
        rows = con.execute(
            f"select id, coalesce(nullif(name,''), title), first_user_message, cwd, updated_at, tokens_used, source, originator, model, {rollout_col} from threads",
        ).fetchall()
    finally:
        con.close()
    sessions = []
    now = time.time()
    for sid, title, first, cwd, updated, tokens, source, origin, model, rollout_path in rows:
        name = title or first or ""
        is_sub = (source or "").startswith('{"subagent') or origin == "codex_exec"
        end = datetime.fromtimestamp(updated, timezone.utc).isoformat() if updated is not None else ""
        head = (name + " " + (first or "")[:800]).strip()
        running = (
            not is_sub
            and bool(rollout_path)
            and updated is not None
            and (now - updated) < ACTIVE_TTL + 300
            and _codex_rollout_running(str(rollout_path), now)
        )
        sessions.append(_raw_row(sid, "Codex", is_sub, name, end, tokens or 0, model or "", spawned.get(sid, ""), cwd or "", head, running=running))
    return sessions


def scan_agy(home: Path, warnings: list[str] | None = None) -> list[dict]:
    """Scan agy conversation summary databases under home; a broken one is reported in warnings."""
    seen: set[str] = set()
    sessions: list[dict] = []
    for d in ("antigravity", "antigravity-cli"):
        db = home / ".gemini" / d / "conversation_summaries.db"
        try:
            if not db.exists():
                rows = []
            else:
                con = open_ro(db)
                try:
                    cols = _table_columns(con, "conversation_summaries")
                    status_col = "status" if "status" in cols else "''"
                    nfi_col = "not_fully_idle" if "not_fully_idle" in cols else "0"
                    killed_col = "killed" if "killed" in cols else "0"
                    rows = con.execute(
                        f"select conversation_id, title, preview, workspace_uris, last_modified_time, nesting_depth, parent_conversation_id, {status_col}, {nfi_col}, {killed_col} from conversation_summaries",
                    ).fetchall()
                finally:
                    con.close()
        except Exception as e:
            if warnings is None:
                raise
            warnings.append(f"agy ({d}): {e}")
            continue
        for sid, title, preview, uris, modified, depth, parent, status, not_fully_idle, killed in rows:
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
            running = (not is_sub) and (not bool(killed)) and (status == "CASCADE_RUN_STATUS_RUNNING" or bool(not_fully_idle))
            sessions.append(_raw_row(sid, "agy", is_sub, name, end, parent=parent or "", cwd=cwd, head=head, running=running))
    return sessions


def scan_all(home: Path, cache_path: Path | None = None) -> tuple[list[dict], list[str]]:
    """Scan Claude, Codex and agy sources; return (sessions newest first, warnings)."""
    cache: dict = {}
    original_cache = None
    if cache_path is not None and cache_path.exists():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            original_cache = loaded.copy() if isinstance(loaded, dict) else None
            if isinstance(loaded, dict) and loaded.get("version") == CACHE_VERSION:
                cache = loaded
        except (OSError, ValueError):
            cache = {}

    sessions: list[dict] = []
    warnings: list[str] = []
    for label, fn in (
        ("Claude", lambda: scan_claude(home, cache, warnings)),
        ("Codex", lambda: scan_codex(home)),
        ("agy", lambda: scan_agy(home, warnings)),
    ):
        try:
            sessions.extend(fn())
        except Exception as e:
            warnings.append(f"{label}: {e}")

    if cache_path is not None:
        cache["version"] = CACHE_VERSION
        # Compare to the loaded value before any session entries were updated.
        unchanged = cache == original_cache
    if cache_path is not None and not unchanged:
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
