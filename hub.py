import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import apply
import build
import regrouping
import rules
import scan
import server
import store

DEFAULT_PORT = 8765


def _ping(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("app") == "project-hub"
    except (URLError, OSError, ValueError):
        return False


def _claude_prompts(home: Path, sid: str) -> tuple[list[str], str]:
    projects_dir = home / ".claude" / "projects"
    if not projects_dir.exists():
        return [], ""
    matches = sorted(projects_dir.glob(f"*/{sid}.jsonl"))
    if not matches:
        return [], ""
    log = matches[0]
    prompts: list[str] = []
    with log.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if not isinstance(o, dict) or o.get("isSidechain") or o.get("isMeta") or o.get("type") != "user":
                continue
            m = o.get("message")
            if not isinstance(m, dict):
                continue
            t = scan._text_of(m.get("content")).strip()
            if t and not t.startswith(scan.PROMPT_SKIP):
                prompts.append(t[:300])
                if len(prompts) >= 6:
                    break
    return prompts, str(log)


def _cmd_serve(home: Path, port: int) -> int:
    token = secrets.token_urlsafe(24)
    srv = server.make_server(home, port, token)
    d = store.data_dir(home)
    d.mkdir(parents=True, exist_ok=True)
    srv_file = d / "server.json"
    fd = os.open(srv_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "port": srv.server_address[1], "token": token}, f)
    try:
        srv.sync.start()
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.sync.stop()
        srv.server_close()
        if srv_file.exists():
            try:
                info = json.loads(srv_file.read_text(encoding="utf-8"))
                if info.get("pid") == os.getpid():
                    srv_file.unlink()
            except (OSError, ValueError):
                pass
    return 0


def _cmd_open(home: Path, from_date: str | None, to_date: str | None) -> int:
    if not _ping(DEFAULT_PORT):
        d = store.data_dir(home)
        d.mkdir(parents=True, exist_ok=True)
        log_f = (d / "server.log").open("a", encoding="utf-8")
        try:
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--home", str(home), "serve", "--port", str(DEFAULT_PORT)],
                start_new_session=True,
                stdout=log_f,
                stderr=subprocess.STDOUT,
            )
        finally:
            log_f.close()
        for _ in range(30):
            if _ping(DEFAULT_PORT):
                break
            time.sleep(0.1)
        else:
            print("Không thể khởi động project-hub", file=sys.stderr)
            return 1

    params = {}
    if from_date:
        params["from"] = from_date
    if to_date:
        params["to"] = to_date
    qs = f"?{urlencode(params)}" if params else ""
    url = f"http://127.0.0.1:{DEFAULT_PORT}/{qs}"
    subprocess.run(["open", url], check=False)
    print(url)
    return 0


def _cmd_stop(home: Path) -> int:
    srv_file = store.data_dir(home) / "server.json"
    if srv_file.exists():
        try:
            info = json.loads(srv_file.read_text(encoding="utf-8"))
            port, token = info.get("port"), info.get("token")
            if isinstance(port, int) and 0 < port < 65536 and isinstance(token, str) and token:
                req = Request(f"http://127.0.0.1:{port}/api/stop", data=b"{}",
                              headers={"X-Hub-Token": token, "Content-Type": "application/json"}, method="POST")
                with urlopen(req, timeout=1):
                    pass
        except (OSError, ValueError, URLError):
            pass
        srv_file.unlink(missing_ok=True)
    return 0


def _cmd_current(home: Path) -> int:
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    st = store.load(home)
    try:
        tree = build.tree_groups(home)
    except Exception:
        tree = {}
    data = build.build_data(home)

    assigned = st["choices"].get(sid) or tree.get(sid) or None
    guess = None
    if sid:
        match = next((s for s in data["sessions"] if s["id"] == sid), None)
        if match and match["project"] != rules.UNKNOWN:
            guess = match["project"]

    out = {
        "session_id": sid,
        "assigned": assigned,
        "guess": guess,
        "projects": data["projects"],
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


def _local_ids(home: Path) -> set[str]:
    sessions, _ = scan.scan_all(home, cache_path=store.data_dir(home) / "cache.json")
    return {s["id"] for s in sessions if s["tool"] in ("Codex", "agy")}


def _cmd_assign(home: Path, sid: str, project: str) -> int:
    local = _local_ids(home)
    def _set(st: dict) -> None:
        st["choices"][sid] = project
        if sid in local:
            st["moves"].pop(sid, None)
        else:
            st["moves"][sid] = project
    store.update(home, _set)
    return 0


def _cmd_digest(home: Path, from_date: str | None, to_date: str | None, full: bool) -> int:
    st = store.load(home)
    data = build.build_data(home)
    choices = st["choices"]

    items: list[dict] = []
    est = 0
    for s in regrouping.eligible(data["sessions"], choices, from_date or "", to_date or ""):
        prompts, log_path = _claude_prompts(home, s["id"]) if s["tool"] == "Claude" else ([], "")
        entry = {
            "id": s["id"],
            "tool": s["tool"],
            "title": s["title"],
            "project": s["project"],
            "prompts": prompts,
            "files": [f["short"] for f in s["files"]],
        }
        if full:
            entry["log"] = log_path
        items.append(entry)
        est += s["full_tokens"] if full else s["brief_tokens"]

    print(json.dumps({"sessions": items, "estimated_tokens": est}, ensure_ascii=False))
    return 0


def _cmd_regroup(home: Path, json_file: Path) -> int:
    mapping = json.loads(json_file.read_text(encoding="utf-8"))
    local = _local_ids(home)
    counts = {"changed": 0, "kept": 0}

    def _apply(st: dict) -> None:
        for sid, proj in mapping.items():
            if sid in st["choices"]:
                counts["kept"] += 1
            else:
                st["choices"][sid] = proj
                if sid in local:
                    st["moves"].pop(sid, None)
                else:
                    st["moves"][sid] = proj
                counts["changed"] += 1

    store.update(home, _apply)
    print(json.dumps(counts, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hub.py")
    parser.add_argument("--home", type=Path, default=Path.home())
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_open = sub.add_parser("open")
    p_open.add_argument("--from", dest="from_date")
    p_open.add_argument("--to", dest="to_date")

    p_serve = sub.add_parser("serve")
    p_serve.add_argument("--port", type=int, default=DEFAULT_PORT)

    sub.add_parser("stop")
    sub.add_parser("current")

    p_assign = sub.add_parser("assign")
    p_assign.add_argument("session_id")
    p_assign.add_argument("project")

    p_digest = sub.add_parser("digest")
    p_digest.add_argument("--from", dest="from_date")
    p_digest.add_argument("--to", dest="to_date")
    p_digest.add_argument("--full", action="store_true")

    p_regroup = sub.add_parser("regroup")
    p_regroup.add_argument("file", type=Path)

    sub.add_parser("restore")

    args = parser.parse_args(argv)
    if args.cmd == "open":
        return _cmd_open(args.home, args.from_date, args.to_date)
    if args.cmd == "serve":
        return _cmd_serve(args.home, args.port)
    if args.cmd == "stop":
        return _cmd_stop(args.home)
    if args.cmd == "current":
        return _cmd_current(args.home)
    if args.cmd == "assign":
        return _cmd_assign(args.home, args.session_id, args.project)
    if args.cmd == "digest":
        return _cmd_digest(args.home, args.from_date, args.to_date, args.full)
    if args.cmd == "regroup":
        return _cmd_regroup(args.home, args.file)
    if args.cmd == "restore":
        restored = apply.restore(args.home)
        print(str(restored))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
