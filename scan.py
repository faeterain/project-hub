from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

import found

DOC_EXTS = (".md", ".html", ".docx", ".pptx", ".xlsx", ".pdf", ".drawio", ".png", ".csv")
PROMPT_SKIP = ("<", "Base directory", "This session is being", "Caveat:", "[Request")
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
URL_RE = re.compile(r"https?://[^\s<>\"'`)\]|\\]+")
URL_SKIP_RE = re.compile(r"localhost|127\.0\.0\.1|example\.|schemas?\.|definite\.app|claude\.com/claude-code|\$|\{|<")
REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_TS_RE = re.compile(r'\{"type":"api-request","sessionId":"[^"\\]*","id":"[^"\\]*","timestamp":"([^"\\]+)",')
CACHE_VERSION = 6  # bump when parsing changes, so cached sessions are parsed again


def _iso_utc(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def _parse_claude_main(path: Path, home: Path | None = None) -> dict | None:
    ai_title = custom_title = model = cwd = last_cwd = ""
    prompts, files, urls, seen, times = [], {}, {}, set(), []
    candidates: dict[str, str] = {}
    tokens = chars = 0
    last_ts = ""

    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if not line.endswith("\n"):
                continue
            line = line.strip()
            if not line:
                continue
            m = _TS_RE.match(line)
            if m and '"message":' not in line and '"isSidechain":' not in line:
                # shortcut: these lines are huge so only the head is read, a later top-level "cwd" or a corrupt tail goes unseen
                o = {"type": "api-request", "timestamp": m.group(1)}
            else:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(o, dict):
                    continue

            rtype = o.get("type")
            if rtype == "ai-title":
                ai_title = o.get("aiTitle", ai_title)
            elif rtype == "custom-title":
                custom_title = o.get("customTitle", custom_title)

            if o.get("isSidechain"):
                continue

            if isinstance(o.get("cwd"), str) and o["cwd"]:
                last_cwd = o["cwd"]
                if not cwd:
                    cwd = last_cwd
            rec_cwd = last_cwd

            ts_raw = o.get("timestamp")
            if isinstance(ts_raw, str) and ts_raw:
                dt = _iso_utc(ts_raw)
                if dt is not None:
                    times.append(dt)
                    last_ts = dt.isoformat()

            # a message typed while Claude was working is stored as a queued_command, not a user record
            a = o.get("attachment")
            if rtype == "attachment" and isinstance(a, dict) and a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind") == "human":
                queued = _text_of(a.get("prompt")).strip()
                if queued and not queued.startswith(PROMPT_SKIP):
                    prompts.append(queued)
                    chars += len(queued)
                continue

            m = o.get("message")
            if not isinstance(m, dict):
                continue

            c = m.get("content")
            t = _text_of(c).strip()
            chars += len(t)

            if rtype == "user" and t and not o.get("isMeta") and not t.startswith(PROMPT_SKIP):
                prompts.append(t)

            if not o.get("isMeta") and t:
                clean = REMINDER_RE.sub("", t)
                for u in URL_RE.findall(clean):
                    u = u.rstrip(".,:;*_")
                    if len(u) > 14 and not URL_SKIP_RE.search(u):
                        urls[u] = last_ts

            if rtype == "assistant":
                if isinstance(m.get("model"), str):
                    model = m["model"]
                mid = m.get("id")
                if mid is None or mid not in seen:
                    if mid is not None:
                        seen.add(mid)
                    use = m.get("usage") or {}
                    tokens += sum((use.get(k, 0) or 0) for k in TOKEN_KEYS)
                found.collect_candidates(t, rec_cwd, home, last_ts, candidates)
                for b in c if isinstance(c, list) else []:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    bname = b.get("name")
                    binp = b.get("input") or {}
                    if bname in ("Write", "Edit"):
                        fp = binp.get("file_path", "")
                        if isinstance(fp, str) and fp.lower().endswith(DOC_EXTS):
                            files[fp] = last_ts
                    elif bname == "Bash":
                        cmd = binp.get("command", "")
                        if isinstance(cmd, str):
                            found.collect_candidates(cmd, found.command_cwd(cmd, rec_cwd, home), home, last_ts, candidates)

    if not prompts or not times or not tokens:
        return None

    times.sort()
    start_ts, end_ts = times[0].timestamp(), times[-1].timestamp()
    for norm, at in candidates.items():
        if found.is_session_file(norm, start_ts, end_ts) and at >= files.get(norm, ""):
            files[norm] = at
    projects = (home or Path.home()) / ".claude" / "projects"
    for fp in list(files):
        try:
            parts = Path(os.path.abspath(fp)).relative_to(projects.absolute()).parts
            if len(parts) >= 4 and parts[2] == "tool-results":
                del files[fp]
        except ValueError:
            pass
    work = sum(sec for a, b in zip(times, times[1:]) if 0 <= (sec := (b - a).total_seconds()) < 300)
    name = custom_title or ai_title or prompts[0][:70]
    head = (name + " " + " ".join(prompts[:3])).strip()
    brief_chars = len(name) + sum(len(p[:300]) for p in prompts[:6]) + sum(len(p) for p in list(files)[:10])

    return {
        "id": path.stem,
        "tool": "Claude",
        "sub": False,
        "parent": "",
        "title": name,
        "start": times[0].isoformat(),
        "end": times[-1].isoformat(),
        "minutes": round(work / 60),
        "tokens": tokens,
        "turns": len(prompts),
        "model": model.replace("claude-", ""),
        "last": " ".join(prompts[-1].split())[:160],
        "brief_tokens": brief_chars // 3,
        "full_tokens": chars // 3,
        "files": [{"path": p, "at": a} for p, a in files.items()],
        "urls": [{"url": u, "at": a} for u, a in list(urls.items())[-25:]],
        "cwd": cwd,
        "head": head,
    }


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
