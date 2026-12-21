from datetime import date
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import threading
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

import apply
import build
import listing
import preview
import regrouping
import scan
import store
import watch

_ROOT = Path(__file__).resolve().parent
_PAGE_PATH = _ROOT / "page.html"
_UI_DIR = _ROOT / "ui"
_STYLE_PATH = _UI_DIR / "style.css"
_SCRIPT_PATHS = (
    _UI_DIR / "sync.js",
    _UI_DIR / "sidebar.js",
    _UI_DIR / "dialogs.js",
    _UI_DIR / "viewer.js",
    _UI_DIR / "sessions.js",
)
_ICONS = {
    "/icon.svg": (_UI_DIR / "icon.svg", "image/svg+xml"),
    "/favicon.ico": (_UI_DIR / "favicon.ico", "image/x-icon"),
    "/apple-touch-icon.png": (_UI_DIR / "apple-touch-icon.png", "image/png"),
}


def render_page(token: str) -> str | None:
    if not _PAGE_PATH.exists() or not _STYLE_PATH.exists() or any(not p.exists() for p in _SCRIPT_PATHS):
        return None
    style = _STYLE_PATH.read_text(encoding="utf-8")
    script = "\n".join(p.read_text(encoding="utf-8") for p in _SCRIPT_PATHS).replace("__TOKEN__", token)
    return _PAGE_PATH.read_text(encoding="utf-8").replace("__STYLE__", style, 1).replace("__SCRIPT__", script, 1)


def _qs_first(qs: dict[str, list[str]], key: str, default: str = "") -> str:
    vals = qs.get(key)
    return vals[0] if vals else default


class _FolderError(Exception):
    def __init__(self, code: int, error: str):
        self.code = code
        self.error = error


def _valid_folder_name(raw) -> str:
    if not isinstance(raw, str):
        raise _FolderError(400, "Tên thư mục phải là chuỗi")
    clean = raw.strip()
    if not 1 <= len(clean) <= 60:
        raise _FolderError(400, "Tên thư mục cần từ 1 đến 60 ký tự")
    return clean


def _folder_op(home: Path, body: dict) -> dict:
    op = body.get("op")
    if op == "create":
        clean = _valid_folder_name(body.get("name"))
        result: dict = {}

        def _create(st: dict) -> None:
            key = clean.lower()
            if any(f["name"].lower() == key for f in st["folders"]):
                raise _FolderError(400, "Tên thư mục đã tồn tại")
            fid = uuid.uuid4().hex[:8]
            st["folders"].append({"id": fid, "name": clean, "projects": []})
            result["id"] = fid

        store.update(home, _create)
        return result

    if op == "rename":
        fid = body.get("id")
        if not isinstance(fid, str):
            raise _FolderError(400, "Mã thư mục phải là chuỗi")
        clean = _valid_folder_name(body.get("name"))

        def _rename(st: dict) -> None:
            target = next((f for f in st["folders"] if f["id"] == fid), None)
            if target is None:
                raise _FolderError(404, "Không tìm thấy thư mục")
            key = clean.lower()
            if any(f["id"] != fid and f["name"].lower() == key for f in st["folders"]):
                raise _FolderError(400, "Tên thư mục đã tồn tại")
            target["name"] = clean

        store.update(home, _rename)
        return {"ok": True}

    if op == "delete":
        fid = body.get("id")
        if not isinstance(fid, str):
            raise _FolderError(400, "Mã thư mục phải là chuỗi")

        def _delete(st: dict) -> None:
            kept = [f for f in st["folders"] if f["id"] != fid]
            if len(kept) == len(st["folders"]):
                raise _FolderError(404, "Không tìm thấy thư mục")
            st["folders"] = kept

        store.update(home, _delete)
        return {"ok": True}

    if op == "assign":
        proj = body.get("project")
        fid = body.get("folder_id")
        if not isinstance(proj, str) or not proj.strip() or len(proj) > 120:
            raise _FolderError(400, "Tên dự án cần từ 1 đến 120 ký tự")
        proj = proj.strip()
        if "folder_id" not in body or (fid is not None and not isinstance(fid, str)):
            raise _FolderError(400, "Mã thư mục phải là chuỗi hoặc null")

        def _assign(st: dict) -> None:
            target = None
            if fid is not None:
                target = next((f for f in st["folders"] if f["id"] == fid), None)
                if target is None:
                    raise _FolderError(404, "Không tìm thấy thư mục")
            for f in st["folders"]:
                if proj in f["projects"]:
                    f["projects"] = [p for p in f["projects"] if p != proj]
            if target is not None:
                target["projects"].append(proj)

        store.update(home, _assign)
        return {"ok": True}

    raise _FolderError(400, "Thao tác thư mục không hợp lệ")


def _session_detail(data: dict, sid: str, version: int) -> dict | None:
    if not sid:
        return None
    matches = [s for s in data.get("sessions", []) if s.get("id") == sid]
    if not matches:
        return None
    files_by_path: dict[str, dict] = {}
    urls_by_url: dict[str, dict] = {}
    for s in matches:
        for f in s.get("files") or ():
            p = f.get("path", "")
            if p not in files_by_path or (f.get("at") or "") > (files_by_path[p].get("at") or ""):
                files_by_path[p] = f
        for u in s.get("urls") or ():
            url = u.get("url", "")
            if url not in urls_by_url or (u.get("at") or "") > (urls_by_url[url].get("at") or ""):
                urls_by_url[url] = u
    return {
        "version": version,
        "id": sid,
        "files": list(files_by_path.values()),
        "urls": list(urls_by_url.values()),
        "summaries": [listing.session_summary(s) for s in matches],
    }


class _HubServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address, RequestHandlerClass, home: Path, token: str, opener, quicklook, to_png):
        self.home = home
        self.token = token
        self.opener = opener
        self.quicklook = quicklook
        self.to_png = to_png
        self.sync = watch.SyncState(home)
        self.tickets: dict[str, Path] = {}
        self.tickets_lock = threading.Lock()
        super().__init__(server_address, RequestHandlerClass)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, code: int, html: str) -> None:
        raw = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        # without this a document in the viewer frame can navigate that frame to the internet
        self.send_header("Content-Security-Policy", "frame-src 'self'")
        self.end_headers()
        self.wfile.write(raw)

    def _guard(self, path: str) -> bool:
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self._send_json(403, {"error": "Forbidden host"})
            return False
        if path.startswith("/api/") and path != "/api/ping":
            tok = self.headers.get("X-Hub-Token", "")
            if not tok.isascii() or not hmac.compare_digest(tok, self.server.token):
                self._send_json(403, {"error": "Forbidden token"})
                return False
        return True

    def _read_json(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length"})
            return None
        if length < 0 or length > 1_048_576:
            self._send_json(400, {"error": "Body size out of range"})
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(400, {"error": "Invalid JSON"})
            return None
        if not isinstance(data, dict):
            self._send_json(400, {"error": "Body must be a JSON object"})
            return None
        return data

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if not self._guard(path):
            return
        if path == "/":
            html = render_page(self.server.token)
            if html is None:
                self._send_json(404, {"error": "page.html not found"})
                return
            self._send_html(200, html)
            return
        if path in _ICONS:
            asset_path, ctype = _ICONS[path]
            if not asset_path.is_file():
                self._send_json(404, {"error": "Icon not found"})
                return
            raw = asset_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(raw)
            return
        if path == "/api/ping":
            self._send_json(200, {"app": "project-hub"})
            return
        try:
            if path == "/api/file-stamp":
                fp = _qs_first(parse_qs(urlsplit(self.path).query), "path")
                if self._is_allowed_doc(fp):
                    try:
                        stamp = os.stat(fp)
                    except (OSError, ValueError):
                        pass
                    else:
                        self._send_json(200, {"mtime_ns": stamp.st_mtime_ns, "size": stamp.st_size})
                        return
                self._send_json(404, {"error": "Không tìm thấy file trong danh sách"})
                return
            if path == "/api/version":
                self._send_json(200, self.server.sync.version_status())
                return
            if path == "/api/changes":
                qs = parse_qs(urlsplit(self.path).query)
                try:
                    since = int(qs.get("since", ["0"])[0])
                except ValueError:
                    since = 0
                self._send_json(200, self.server.sync.changed_since(since))
                return
            if path == "/api/meta":
                version, data = self.server.sync.current()
                meta = {key: data.get(key, default) for key, default in (
                    ("projects", []), ("pins", []), ("folders", []), ("pending", 0), ("warnings", []))}
                self._send_json(200, {**meta, "version": version, "pinned": listing.pinned_files(data)})
                return
            if path == "/api/data":
                version, data = self.server.sync.current()
                payload = {**data, "version": version}
                self._send_json(200, payload)
                return
            if path == "/api/sessions":
                qs = parse_qs(urlsplit(self.path).query)
                version, data = self.server.sync.current()
                res = listing.list_sessions(
                    data,
                    _qs_first(qs, "project") or None,
                    limit=_qs_first(qs, "limit", "50"),
                    cursor=_qs_first(qs, "cursor"),
                )
                self._send_json(200, {**res, "version": version})
                return
            if path.startswith("/api/session/"):
                sid = unquote(path[len("/api/session/"):])
                version, data = self.server.sync.current()
                detail = _session_detail(data, sid, version)
                if detail is None:
                    self._send_json(404, {"error": "Not found"})
                    return
                self._send_json(200, detail)
                return
            if path == "/api/docs":
                qs = parse_qs(urlsplit(self.path).query)
                version, data = self.server.sync.current()
                res = listing.list_files(
                    data,
                    _qs_first(qs, "project") or None,
                    drafts=_qs_first(qs, "drafts").lower() in ("1", "true", "yes"),
                    frm=_qs_first(qs, "from"),
                    to=_qs_first(qs, "to"),
                    tool=_qs_first(qs, "tool"),
                    q=_qs_first(qs, "q"),
                    old=_qs_first(qs, "old"),
                    ext=_qs_first(qs, "ext"),
                    sort=_qs_first(qs, "sort"),
                    limit=_qs_first(qs, "limit", "50"),
                    cursor=_qs_first(qs, "cursor"),
                )
                self._send_json(200, {**res, "version": version})
                return
            if path == "/api/links":
                qs = parse_qs(urlsplit(self.path).query)
                version, data = self.server.sync.current()
                res = listing.list_urls(
                    data,
                    _qs_first(qs, "project") or None,
                    frm=_qs_first(qs, "from"),
                    to=_qs_first(qs, "to"),
                    tool=_qs_first(qs, "tool"),
                    q=_qs_first(qs, "q"),
                    limit=_qs_first(qs, "limit", "50"),
                    cursor=_qs_first(qs, "cursor"),
                )
                self._send_json(200, {**res, "version": version})
                return
            if path == "/api/regroup-preview":
                qs = parse_qs(urlsplit(self.path).query)
                start, end = _qs_first(qs, "from"), _qs_first(qs, "to")
                try:
                    for bound in (start, end):
                        if bound and date.fromisoformat(bound).isoformat() != bound:
                            raise ValueError
                    if end and start > end:
                        raise ValueError
                except ValueError:
                    self._send_json(400, {"error": "Khoảng ngày UTC không hợp lệ"})
                    return
                _, data = self.server.sync.current()
                st = store.load(self.server.home)
                res = regrouping.preview(
                    data.get("sessions", []),
                    st["choices"],
                    start, end,
                )
                self._send_json(200, res)
                return
        except watch.SyncUnavailableError as e:
            self._send_json(503, {"error": str(e)})
            return
        if path == "/api/apply-preview":
            try:
                _, data = self.server.sync.current()
                sessions = data.get("sessions", [])
            except watch.SyncUnavailableError:
                sessions, _ = scan.scan_all(self.server.home, cache_path=store.data_dir(self.server.home) / "cache.json")
            st = store.load(self.server.home)
            queue = build.classify_pending(sessions, st)
            self._send_json(200, {
                "renames": queue["renames"],
                "moves": queue["moves"],
                "claude_count": len(queue["renames"]),
                "ide_count": len(queue["moves"]),
                "local_count": queue["local_count"],
                "ide_running": apply.ide_running(),
            })
            return
        if path.startswith("/view/"):
            self._serve_view(path)
            return
        self._send_json(404, {"error": "Not found"})

    def _session_tool(self, sid: str) -> str:
        try:
            _, data = self.server.sync.current()
            sessions = data.get("sessions", [])
        except watch.SyncUnavailableError:
            sessions, _ = scan.scan_all(self.server.home, cache_path=store.data_dir(self.server.home) / "cache.json")
        return next((s.get("tool", "") for s in sessions if s.get("id") == sid), "")

    def _is_allowed_doc(self, fp: str) -> bool:
        _, data = self.server.sync.current()
        allowed = {
            f["path"]
            for s in data.get("sessions", [])
            for f in s.get("files", [])
            if f["path"].lower().endswith(scan.DOC_EXTS)
        }
        try:
            path_obj = Path(fp)
            mode = path_obj.stat().st_mode
            safe_file = not path_obj.is_symlink() and stat.S_ISREG(mode) and not (mode & 0o111)
        except (OSError, ValueError):
            safe_file = False
        return fp in allowed and safe_file

    def _serve_view(self, path: str) -> None:
        rest = path[len("/view/"):]
        ticket, sep, raw_name = rest.partition("/")
        if not ticket or not sep or not raw_name:
            self._send_json(404, {"error": "Not found"})
            return
        with self.server.tickets_lock:
            cache_dir = self.server.tickets.get(ticket)
        if cache_dir is None:
            self._send_json(404, {"error": "Not found"})
            return
        resolved = preview.resolve_view_file(cache_dir, raw_name)
        if resolved is None:
            self._send_json(404, {"error": "Not found"})
            return
        file_path, rel_name = resolved
        try:
            size = file_path.stat().st_size
            f = file_path.open("rb")
        except OSError:
            self._send_json(404, {"error": "Not found"})
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", preview.content_type_for(rel_name))
            self.send_header("Content-Length", str(size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            cors = preview.cors_for(cache_dir, rel_name)
            if cors is not None:
                self.send_header("Access-Control-Allow-Origin", cors)
            csp = preview.csp_for(self.headers.get("Host", ""), ticket, rel_name)
            if csp is not None:
                self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            shutil.copyfileobj(f, self.wfile)
        finally:
            f.close()

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if not self._guard(path):
            return
        body = self._read_json()
        if body is None:
            return
        home = self.server.home

        if path == "/api/pin":
            proj, fp, on = body.get("project"), body.get("path"), body.get("on")
            if not isinstance(proj, str) or not isinstance(fp, str) or not isinstance(on, bool):
                self._send_json(400, {"error": "Expected project (str), path (str), on (bool)"})
                return
            def _pin(st: dict) -> None:
                entry = {"project": proj, "path": fp}
                pins = [p for p in st["pins"] if not (p.get("project") == proj and p.get("path") == fp)]
                if on:
                    pins.append(entry)
                st["pins"] = pins
            store.update(home, _pin)
            self.server.sync.invalidate()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/rename":
            sid, title = body.get("id"), body.get("title")
            if not isinstance(sid, str) or not sid or not isinstance(title, str):
                self._send_json(400, {"error": "Mã phiên và tiêu đề phải là chuỗi, mã phiên không được để trống"})
                return
            tool = self._session_tool(sid)
            def _rename(st: dict) -> None:
                if tool in ("Codex", "agy"):
                    st["local_titles"][sid] = title
                    st["renames"].pop(sid, None)
                else:
                    st["renames"][sid] = title
            store.update(home, _rename)
            self.server.sync.invalidate()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/move":
            sid, proj = body.get("id"), body.get("project")
            if not isinstance(sid, str) or not sid or not isinstance(proj, str) or not proj:
                self._send_json(400, {"error": "Mã phiên và tên dự án phải là chuỗi không rỗng"})
                return
            tool = self._session_tool(sid)
            def _move(st: dict) -> None:
                st["choices"][sid] = proj
                if tool in ("Codex", "agy"):
                    st["moves"].pop(sid, None)
                else:
                    st["moves"][sid] = proj
            store.update(home, _move)
            self.server.sync.invalidate()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/project":
            name = body.get("name")
            if not isinstance(name, str) or not name.strip():
                self._send_json(400, {"error": "Expected non-empty name (str)"})
                return
            clean = name.strip()
            store.update(home, lambda st: st["projects"].append(clean) if clean not in st["projects"] else None)
            self.server.sync.invalidate()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/folder":
            try:
                res = _folder_op(home, body)
            except _FolderError as e:
                self._send_json(e.code, {"error": e.error})
                return
            self.server.sync.invalidate()
            self._send_json(200, res)
            return

        if path == "/api/doc-state":
            fp, state = body.get("path"), body.get("state")
            if not isinstance(fp, str) or not fp or state not in ("old", "current", None):
                self._send_json(400, {"error": "Expected path (str) and state ('old'|'current'|null)"})
                return
            def _doc(st: dict) -> None:
                if state is None:
                    st["doc_state"].pop(fp, None)
                else:
                    st["doc_state"][fp] = state
            store.update(home, _doc)
            self.server.sync.invalidate()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/open":
            fp = body.get("path")
            if not isinstance(fp, str) or not fp:
                self._send_json(400, {"error": "Expected path (str)"})
                return
            try:
                allowed = self._is_allowed_doc(fp)
            except watch.SyncUnavailableError as e:
                self._send_json(503, {"error": str(e)})
                return
            if not allowed:
                self._send_json(404, {"error": "Document not in listed sessions"})
                return
            try:
                self.server.opener(fp)
            except (OSError, subprocess.SubprocessError):
                self._send_json(500, {"error": "macOS không mở được file này"})
                return
            self._send_json(200, {"ok": True})
            return

        if path == "/api/view":
            fp = body.get("path")
            if not isinstance(fp, str) or not fp:
                self._send_json(400, {"error": "Expected path (str)"})
                return
            try:
                allowed = self._is_allowed_doc(fp)
            except watch.SyncUnavailableError as e:
                self._send_json(503, {"error": str(e)})
                return
            if not allowed:
                self._send_json(404, {"error": "Không tìm thấy file trong danh sách"})
                return
            try:
                cache_dir, kind, name = preview.build_preview(
                    home, fp, quicklook=self.server.quicklook, to_png=self.server.to_png,
                    fallback=body.get("fallback") is True,
                )
            except preview.UnsupportedTypeError:
                self._send_json(415, {"error": "Chưa xem được loại file này"})
                return
            except preview.FileTooLargeError:
                self._send_json(413, {"error": "File lớn hơn 50 MB"})
                return
            except preview.PreviewBuildError:
                self._send_json(500, {"error": "Không chuyển được file này"})
                return
            ticket = secrets.token_urlsafe(24)
            with self.server.tickets_lock:
                self.server.tickets[ticket] = cache_dir
            self._send_json(200, {"url": f"/view/{ticket}/{name}", "kind": kind})
            return

        if path == "/api/stop":
            self._send_json(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        if path == "/api/apply":
            try:
                result = apply.apply_pending(home)
            finally:
                self.server.sync.invalidate()
            self._send_json(200, result)
            return

        self._send_json(404, {"error": "Not found"})


# Types whose macOS default app is missing or ignores files outside its own library (FSNotes for .md)
# "quicklook" is a special value (qlmanage -p)
OPEN_WITH = {".md": "quicklook", ".csv": "Antigravity IDE", ".drawio": "Antigravity IDE"}


def _make_opener(home: Path):
    """open(1) with a per-extension app; ~/.claude/project-hub/open_with.json ({".md": "App"}) overrides it."""
    def opener(fp: str) -> None:
        apps = dict(OPEN_WITH)
        try:
            apps.update(json.loads((store.data_dir(home) / "open_with.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        app = apps.get(Path(fp).suffix.lower())
        if app == "quicklook":  # same as the shell `ql`: qlmanage -p, detached
            subprocess.Popen(["qlmanage", "-p", fp], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return
        if app and subprocess.run(["open", "-a", app, fp], capture_output=True).returncode == 0:
            return
        subprocess.run(["open", fp], check=True)
    return opener


def make_server(home: Path, port: int, token: str, opener=None, quicklook=None, to_png=None) -> ThreadingHTTPServer:
    """Create the localhost-only ThreadingHTTPServer for project-hub."""
    preview.clear_cache(home)
    if opener is None:
        opener = _make_opener(home)
    return _HubServer(
        ("127.0.0.1", port),
        _Handler,
        home,
        token,
        opener,
        quicklook or preview.default_quicklook,
        to_png or preview.default_to_png,
    )
