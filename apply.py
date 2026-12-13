from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import uuid

import build
import rules
import scan
import store

_ALIAS_REV = {v: k for k, v in build.ALIAS.items()}


def ide_running() -> bool:
    """Return True if Antigravity IDE is currently running."""
    res = subprocess.run(["pgrep", "-f", "Antigravity IDE.app/Contents/MacOS"], capture_output=True)
    return res.returncode == 0


def append_title(log: Path, session_id: str, title: str) -> None:
    """Append a custom-title JSONL record on its own line to a Claude session log."""
    line = (json.dumps({"type": "custom-title", "sessionId": session_id, "customTitle": title}, ensure_ascii=False) + "\n").encode("utf-8")
    with log.open("rb") as f:
        if f.seek(0, os.SEEK_END) > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                line = b"\n" + line
    # one O_APPEND write: a running session can add lines at the same time without being overwritten
    fd = os.open(log, os.O_WRONLY | os.O_APPEND)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def _find_claude_log(home: Path, sid: str) -> Path | None:
    if not sid or any(c in sid for c in "/*?[]\\") or sid in (".", ".."):
        return None
    projects_dir = home / ".claude" / "projects"
    if not projects_dir.exists():
        return None
    matches = sorted(projects_dir.glob(f"*/{sid}.jsonl"))
    return matches[0] if matches else None


def _first_cwd(log: Path) -> str:
    with log.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                cwd = rec.get("cwd")
                if isinstance(cwd, str) and cwd:
                    return cwd
    return ""


def _pick_workspace_key(state: dict, sid: str, log: Path) -> str | None:
    keys = [k for k, v in state.items() if k.startswith("sessionGroups:") and isinstance(v, list)]
    for k in keys:
        if any(sid in (g.get("sessionIds") or []) for g in state[k]):
            return k
    cwd = _first_cwd(log).rstrip("/")
    if not cwd:
        return None
    best_key = None
    best_len = -1
    for k in keys:
        ws = k[len("sessionGroups:"):].rstrip("/")
        if cwd == ws or (ws and cwd.startswith(ws + "/")) or (ws == "" and cwd.startswith("/")):
            if len(ws) > best_len:
                best_len = len(ws)
                best_key = k
    return best_key


def apply_pending(home: Path, running: bool | None = None) -> dict:
    """Apply pending renames and group moves to Claude logs and state.vscdb."""
    if running is None:
        running = ide_running()

    st = store.load(home)
    renames = dict(st["renames"])
    moves = dict(st["moves"])

    renamed = 0
    grouped = 0
    skipped: list[str] = []
    backup = ""
    done_renames: set[str] = set()
    done_moves: set[str] = set()
    sessions, _ = scan.scan_all(home, cache_path=store.data_dir(home) / "cache.json")
    non_claude = {s["id"] for s in sessions if s["tool"] != "Claude"}

    for sid, title in renames.items():
        log = _find_claude_log(home, sid)
        if log is None:
            skipped.append(f"Bỏ qua đổi tên {sid} (không có log Claude chính)")
            if sid in non_claude:
                done_renames.add(sid)
            continue
        append_title(log, sid, title)
        renamed += 1
        done_renames.add(sid)
        store.update(home, lambda data: data["renames"].pop(sid, None) if data["renames"].get(sid) == title else None)

    claude_moves: list[tuple[str, str, Path]] = []
    for sid, proj in moves.items():
        log = _find_claude_log(home, sid)
        if log is None:
            skipped.append(f"Bỏ qua gom nhóm {sid} (không có log Claude chính)")
            if sid in non_claude:
                done_moves.add(sid)
        else:
            claude_moves.append((sid, proj, log))

    if claude_moves:
        if running:
            skipped.append("Thoát hẳn Antigravity IDE rồi bấm áp dụng lại để gom nhóm")
        else:
            db = build.state_db_path(home)
            if not db.exists():
                skipped.append("Không tìm thấy state.vscdb của Antigravity IDE")
            else:
                backups_dir = store.data_dir(home) / "backups"
                backups_dir.mkdir(parents=True, exist_ok=True)
                backup_path = backups_dir / f"state-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}-{uuid.uuid4().hex}.vscdb"
                with sqlite3.connect(db) as source, sqlite3.connect(backup_path) as destination:
                    source.backup(destination)
                backup = str(backup_path)

                con = sqlite3.connect(db, isolation_level=None)
                try:
                    con.execute("BEGIN IMMEDIATE")
                    row = con.execute("SELECT value FROM ItemTable WHERE key='Anthropic.claude-code'").fetchone()
                    if row is None:
                        con.execute("ROLLBACK")
                        skipped.append("Không tìm thấy dữ liệu Anthropic.claude-code trong state.vscdb")
                    else:
                        raw_val = row[0]
                        is_bytes = isinstance(raw_val, bytes)
                        state = json.loads(raw_val.decode("utf-8") if is_bytes else raw_val)
                        changed = False

                        for sid, proj, log in claude_moves:
                            ws_key = _pick_workspace_key(state, sid, log)
                            if ws_key is None:
                                skipped.append(f"Không tìm thấy workspace của phiên {sid}")
                                continue

                            groups = state[ws_key]
                            for g in groups:
                                sids = g.get("sessionIds")
                                if isinstance(sids, list) and sid in sids:
                                    g["sessionIds"] = [x for x in sids if x != sid]

                            if proj != rules.UNKNOWN:
                                rev = _ALIAS_REV.get(proj)
                                target = next(
                                    (g for g in groups if g.get("name") == proj or (rev and g.get("name") == rev)),
                                    None,
                                )
                                if target is None:
                                    target = {"id": str(uuid.uuid4()), "name": proj, "collapsed": False, "sessionIds": []}
                                    groups.append(target)
                                target.setdefault("sessionIds", []).append(sid)

                            grouped += 1
                            done_moves.add(sid)
                            changed = True

                        if changed:
                            encoded = json.dumps(state, ensure_ascii=False)
                            new_val: bytes | str = encoded.encode("utf-8") if is_bytes else encoded
                            con.execute("UPDATE ItemTable SET value=? WHERE key='Anthropic.claude-code'", (new_val,))
                            check = con.execute("SELECT value FROM ItemTable WHERE key='Anthropic.claude-code'").fetchone()
                            if check is None or check[0] != new_val:
                                con.execute("ROLLBACK")
                                raise RuntimeError("Xác minh ghi state.vscdb thất bại")
                            con.execute("COMMIT")
                        else:
                            con.execute("ROLLBACK")
                except Exception:
                    try:
                        con.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
                finally:
                    con.close()

    if done_renames or done_moves:
        def _clear(data: dict) -> None:
            for sid in done_renames:
                if data["renames"].get(sid) == renames[sid]:
                    if sid in non_claude and sid not in data["local_titles"]:
                        data["local_titles"][sid] = renames[sid]
                    data["renames"].pop(sid, None)
            for sid in done_moves:
                data["moves"].pop(sid, None) if data["moves"].get(sid) == moves[sid] else None
        store.update(home, _clear)

    return {"renamed": renamed, "grouped": grouped, "skipped": skipped, "backup": backup}


def restore(home: Path, running: bool | None = None) -> Path:
    """Restore the newest state.vscdb backup when Antigravity IDE is not running."""
    if running is None:
        running = ide_running()
    if running:
        raise RuntimeError("Thoát hẳn Antigravity IDE trước khi khôi phục")
    backups_dir = store.data_dir(home) / "backups"
    files = sorted(backups_dir.glob("state-*.vscdb"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True) if backups_dir.exists() else []
    if not files:
        raise RuntimeError("Không tìm thấy bản sao lưu state.vscdb")
    newest = files[0]
    db = build.state_db_path(home)
    db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(newest) as source, sqlite3.connect(db) as destination:
        source.backup(destination)
    return newest
