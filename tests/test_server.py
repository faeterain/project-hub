import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import build
import hub
import server
import store
from tests.fake_home import make_home


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = make_home(Path(self.tmp.name))
        self.opened: list[str] = []
        self.token = "test-secret-token"
        self.srv = server.make_server(self.home, 0, self.token, opener=self.opened.append)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body=None, token: str | None = "DEFAULT", host: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token == "DEFAULT":
            headers["X-Hub-Token"] = self.token
        elif token is not None:
            headers["X-Hub-Token"] = token
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw) if raw else None

    def get(self, path: str, token: str | None = "DEFAULT", host: str | None = None):
        return self._req("GET", path, token=token, host=host)

    def post(self, path: str, body, token: str | None = "DEFAULT", host: str | None = None):
        return self._req("POST", path, body=body, token=token, host=host)

    def test_meta_endpoint_shape(self):
        self.assertEqual(self.get("/api/meta", token=None)[0], 403)
        self.assertEqual(self.get("/api/meta", token="wrong")[0], 403)
        path = str(self.home / "Work/CCodex/plan.md")
        self.post("/api/pin", {"project": "C-CodeX", "path": path, "on": True})
        status, meta = self.get("/api/meta")
        self.assertEqual(status, 200)
        self.assertEqual(set(meta), {"version", "projects", "pins", "pinned", "folders", "pending", "warnings"})
        self.assertEqual(meta["pinned"][0]["path"], path)
        self.assertEqual(meta["pinned"][0]["session_id"], "aaa")
        self.assertEqual(meta["version"], self.get("/api/version")[1]["version"])

    def test_guard(self):
        self.assertEqual(self.get("/api/data", token=None)[0], 403)
        self.assertEqual(self.get("/api/data", host="evil.test")[0], 403)
        self.assertEqual(self.get("/api/ping", token=None)[0], 200)

    def test_data_and_pin(self):
        path = next(s for s in self.get("/api/data")[1]["sessions"] if s["id"] == "aaa")["files"][0]["path"]
        self.assertEqual(self.post("/api/pin", {"project": "C-CodeX", "path": path, "on": True})[0], 200)
        self.assertEqual(self.get("/api/data")[1]["pins"], [{"project": "C-CodeX", "path": path}])
        self.assertEqual(self.post("/api/pin", {"project": "C-CodeX", "path": path, "on": False})[0], 200)
        self.assertEqual(self.get("/api/data")[1]["pins"], [])

    def test_open_only_listed_documents(self):
        data = self.get("/api/data")[1]
        doc_path = next(s for s in data["sessions"] if s["id"] == "aaa")["files"][0]["path"]
        self.assertEqual(self.post("/api/open", {"path": "/etc/passwd"})[0], 404)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.post("/api/open", {"path": doc_path})[0], 200)
        self.assertEqual(self.opened, [doc_path])

    def test_file_stamp_returns_mtime_and_size(self):
        path = self.home / "Work/CCodex/plan.md"
        stamp = path.stat()
        status, body = self.get("/api/file-stamp?path=" + quote(str(path)))
        self.assertEqual(status, 200)
        self.assertEqual(body, {"mtime_ns": stamp.st_mtime_ns, "size": stamp.st_size})
        self.assertIs(type(body["mtime_ns"]), int)
        self.assertIs(type(body["size"]), int)

    def test_file_stamp_unlisted_is_404(self):
        unlisted = self.home / "unlisted.md"
        unlisted.write_text("secret", encoding="utf-8")
        missing = self.home / "Work/CCodex/plan.md"
        missing.unlink()
        for path in (unlisted, missing):
            self.assertEqual(self.get("/api/file-stamp?path=" + quote(str(path))),
                             (404, {"error": "Không tìm thấy file trong danh sách"}))

    def test_file_stamp_requires_token(self):
        path = "/api/file-stamp?path=" + quote(str(self.home / "Work/CCodex/plan.md"))
        for token in (None, "wrong"):
            self.assertEqual(self.get(path, token=token)[0], 403)
        self.assertEqual(self.get(path, host="evil.test")[0], 403)

    def test_folder_assign_requires_folder_id(self):
        fid = self.post("/api/folder", {"op": "create", "name": "One"})[1]["id"]
        self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": fid})
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX"})[0], 400)
        self.assertEqual(store.load(self.home)["folders"][0]["projects"], ["C-CodeX"])

    def test_folder_assign_strips_project(self):
        f1 = self.post("/api/folder", {"op": "create", "name": "One"})[1]["id"]
        f2 = self.post("/api/folder", {"op": "create", "name": "Two"})[1]["id"]
        for fid in (f1, f2, f2):
            self.assertEqual(self.post("/api/folder", {
                "op": "assign", "project": "  C-CodeX  ", "folder_id": fid})[0], 200)
        self.assertEqual([f["projects"] for f in store.load(self.home)["folders"]], [[], ["C-CodeX"]])
        self.assertEqual(self.post("/api/folder", {
            "op": "assign", "project": " C-CodeX ", "folder_id": None})[0], 200)
        self.assertEqual([f["projects"] for f in store.load(self.home)["folders"]], [[], []])

    def test_bad_body(self):
        self.assertEqual(self.post("/api/rename", {"id": "aaa"})[0], 400)
        self.assertEqual(self.post("/api/doc-state", {"path": "/a.md", "state": "bogus"})[0], 400)

    def test_mutations_and_apply_preview(self):
        self.assertEqual(self.post("/api/rename", {"id": "aaa", "title": "Mới"})[0], 200)
        self.assertEqual(self.post("/api/move", {"id": "aaa", "project": "Presale"})[0], 200)
        self.assertEqual(self.post("/api/project", {"name": "Nhóm mới"})[0], 200)
        status, preview = self.get("/api/apply-preview")
        self.assertEqual(status, 200)
        self.assertEqual(preview["renames"], [{"id": "aaa", "title": "Mới"}])
        self.assertEqual(preview["moves"], [{"id": "aaa", "project": "Presale"}])

    def test_cli_commands(self):
        buf = io.StringIO()
        old_sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "aaa"
        try:
            with redirect_stdout(buf):
                hub.main(["--home", str(self.home), "current"])
        finally:
            if old_sid is None:
                os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
            else:
                os.environ["CLAUDE_CODE_SESSION_ID"] = old_sid
        cur = json.loads(buf.getvalue())
        self.assertEqual(cur["session_id"], "aaa")
        self.assertEqual(cur["guess"], "C-CodeX")

        hub.main(["--home", str(self.home), "assign", "aaa", "Presale"])
        self.assertEqual(store.load(self.home)["choices"]["aaa"], "Presale")

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            hub.main(["--home", str(self.home), "digest", "--full"])
        dig = json.loads(buf2.getvalue())
        ids = {s["id"] for s in dig["sessions"]}
        self.assertNotIn("aaa", ids)
        self.assertIn("bbb", ids)
        bbb = next(s for s in dig["sessions"] if s["id"] == "bbb")
        self.assertIn("log", bbb)

        regroup_file = Path(self.tmp.name) / "regroup.json"
        regroup_file.write_text(json.dumps({"aaa": "Other", "bbb": "Web / Dojo"}), encoding="utf-8")
        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            hub.main(["--home", str(self.home), "regroup", str(regroup_file)])
        res = json.loads(buf3.getvalue())
        self.assertEqual(res, {"changed": 1, "kept": 1})
        self.assertEqual(store.load(self.home)["choices"]["bbb"], "Web / Dojo")

    def test_version_requires_token(self):
        self.assertEqual(self.get("/api/version", token=None)[0], 403)
        self.assertEqual(self.get("/api/changes?since=0", token=None)[0], 403)
        status, body = self.get("/api/version")
        self.assertEqual(status, 200)
        self.assertIsInstance(body["version"], int)
        self.assertGreaterEqual(body["version"], 1)

    def test_data_includes_version(self):
        status, data = self.get("/api/data")
        self.assertEqual(status, 200)
        self.assertIn("version", data)
        self.assertEqual(data["version"], self.get("/api/version")[1]["version"])

    def test_pin_bumps_version(self):
        v1 = self.get("/api/version")[1]["version"]
        doc_path = next(s for s in self.get("/api/data")[1]["sessions"] if s["id"] == "aaa")["files"][0]["path"]
        self.assertEqual(self.post("/api/pin", {"project": "C-CodeX", "path": doc_path, "on": True})[0], 200)
        v2 = self.get("/api/version")[1]["version"]
        self.assertGreater(v2, v1)
        self.assertEqual(self.get("/api/data")[1]["pins"], [{"project": "C-CodeX", "path": doc_path}])

    def test_changes_endpoint_shape(self):
        v1 = self.get("/api/version")[1]["version"]
        status, empty = self.get(f"/api/changes?since={v1}")
        self.assertEqual(status, 200)
        self.assertEqual(set(empty.keys()), {"version", "changed", "removed", "reset"})
        self.assertEqual((empty["version"], empty["changed"], empty["removed"], empty["reset"]), (v1, [], [], False))

        status, reset = self.get(f"/api/changes?since={v1 + 5}")
        self.assertEqual(status, 200)
        self.assertEqual(reset, {"version": v1, "changed": [], "removed": [], "reset": True})

        self.assertEqual(self.post("/api/rename", {"id": "aaa", "title": "Renamed"})[0], 200)
        status, diff = self.get(f"/api/changes?since={v1}")
        self.assertEqual(status, 200)
        self.assertGreater(diff["version"], v1)
        self.assertEqual(diff["changed"], ["aaa"])
        self.assertEqual(diff["removed"], [])
        self.assertFalse(diff["reset"])

    def test_failing_first_build_returns_503(self):
        with mock.patch.object(build, "build_data", side_effect=RuntimeError("db broken")):
            for path in (
                "/api/data",
                "/api/version",
                "/api/changes?since=0",
                "/api/sessions",
                "/api/session/aaa",
                "/api/docs",
                "/api/links",
                "/api/file-stamp?path=/tmp/doc.md",
            ):
                status, body = self.get(path)
                self.assertEqual(status, 503, path)
                self.assertIn("error", body, path)
            for path in ("/api/open", "/api/view"):
                status, body = self.post(path, {"path": "/tmp/doc.md"})
                self.assertEqual(status, 503, path)
                self.assertIn("error", body, path)

    def test_failing_request_path_build_serves_old_data_and_version(self):
        status, old_data = self.get("/api/data")
        self.assertEqual(status, 200)
        old_ver = old_data["version"]
        self.srv.sync.invalidate()

        with mock.patch.object(build, "build_data", side_effect=RuntimeError("temp boom")):
            status, data = self.get("/api/data")
            self.assertEqual(status, 200)
            self.assertEqual(data["version"], old_ver)
            self.assertEqual(data["sessions"], old_data["sessions"])
            v_status, v_body = self.get("/api/version")
            self.assertEqual((v_status, v_body["version"]), (200, old_ver))

    def test_cmd_serve_starts_and_stops_sync(self):
        events: list[str] = []

        class FakeSync:
            def start(self):
                events.append("start")

            def stop(self):
                events.append("stop")

        class FakeServer:
            server_address = ("127.0.0.1", 18765)
            sync = FakeSync()

            def serve_forever(self):
                events.append("serve")

            def server_close(self):
                events.append("close")

        with mock.patch.object(server, "make_server", return_value=FakeServer()):
            rc = hub._cmd_serve(self.home, 18765)
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["start", "serve", "stop", "close"])

    def test_listing_requires_token_and_valid_host(self):
        for path in ("/api/sessions", "/api/session/aaa", "/api/docs", "/api/links"):
            self.assertEqual(self.get(path, token=None)[0], 403, path)
            self.assertEqual(self.get(path, host="evil.test")[0], 403, path)

    def test_sessions_endpoint_pages(self):
        ver = self.get("/api/version")[1]["version"]
        seen = []
        cursor = ""
        while True:
            path = f"/api/sessions?limit=2&cursor={cursor}" if cursor else "/api/sessions?limit=2"
            status, body = self.get(path)
            self.assertEqual(status, 200)
            self.assertEqual(body["version"], ver)
            for item in body["items"]:
                self.assertNotIn("files", item)
                self.assertNotIn("urls", item)
                self.assertIn("n_files", item)
                self.assertIn("n_drafts", item)
                self.assertIn("n_urls", item)
            seen.extend(item["id"] for item in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break

        status, full = self.get("/api/sessions?limit=200")
        self.assertEqual(status, 200)
        self.assertEqual(seen, [s["id"] for s in full["items"]])
        self.assertEqual(len(seen), full["total"])

        status, proj = self.get("/api/sessions?project=C-CodeX")
        self.assertEqual(status, 200)
        self.assertTrue(proj["items"])
        self.assertTrue(all(s["project"] == "C-CodeX" for s in proj["items"]))

    def test_session_detail_and_404(self):
        ver = self.get("/api/version")[1]["version"]
        status, body = self.get("/api/session/aaa")
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"version", "id", "files", "urls", "summaries"})
        self.assertEqual(body["version"], ver)
        self.assertEqual(body["id"], "aaa")
        self.assertEqual(len(body["summaries"]), 1)
        self.assertEqual(body["summaries"][0]["id"], "aaa")
        self.assertTrue(any(f["path"].endswith("plan.md") for f in body["files"]))
        self.assertTrue(any(u["url"] == "https://github.com/obra/superpowers" for u in body["urls"]))

        for bad_path in ("/api/session/unknown-id", "/api/session/", "/api/session/..%2F..%2Fetc%2Fpasswd"):
            st, err = self.get(bad_path)
            self.assertEqual(st, 404, bad_path)
            self.assertEqual(err, {"error": "Not found"}, bad_path)

        dup_data = {
            "projects": ["P1", "P2"],
            "sessions": [
                {
                    "id": "dup-id",
                    "tool": "Claude",
                    "title": "Copy 1",
                    "project": "P1",
                    "files": [
                        {"path": "/a.md", "short": "~/a.md", "at": "2026-12-10T01:00:00+00:00", "project": "P1", "old": "", "draft": False},
                        {"path": "/shared.md", "short": "~/shared.md", "at": "2026-12-10T01:00:00+00:00", "project": "P1", "old": "", "draft": False},
                    ],
                    "urls": [{"url": "https://a.test", "at": "2026-12-10T01:00:00+00:00"}],
                },
                {
                    "id": "dup-id",
                    "tool": "Claude",
                    "title": "Copy 2",
                    "project": "P2",
                    "files": [
                        {"path": "/shared.md", "short": "~/shared.md", "at": "2026-12-10T02:00:00+00:00", "project": "P2", "old": "", "draft": False},
                        {"path": "/b.md", "short": "~/b.md", "at": "2026-12-10T02:00:00+00:00", "project": "P2", "old": "", "draft": False},
                    ],
                    "urls": [
                        {"url": "https://a.test", "at": "2026-12-10T02:00:00+00:00"},
                        {"url": "https://b.test", "at": "2026-12-10T02:00:00+00:00"},
                    ],
                },
            ],
        }
        with mock.patch.object(self.srv.sync, "current", return_value=(7, dup_data)):
            st, merged = self.get("/api/session/dup-id")
        self.assertEqual(st, 200)
        self.assertEqual(merged["version"], 7)
        self.assertEqual(merged["id"], "dup-id")
        self.assertEqual([s["project"] for s in merged["summaries"]], ["P1", "P2"])
        self.assertEqual([f["path"] for f in merged["files"]], ["/a.md", "/shared.md", "/b.md"])
        shared = next(f for f in merged["files"] if f["path"] == "/shared.md")
        self.assertEqual(shared["at"], "2026-12-10T02:00:00+00:00")
        self.assertEqual([u["url"] for u in merged["urls"]], ["https://a.test", "https://b.test"])

    def test_docs_and_links_endpoints(self):
        notes_md = self.home / "Work/CCodex/notes.md"
        notes_md.write_text("# Notes\n", encoding="utf-8")
        draft_md = self.home / ".claude/draft.md"
        draft_md.parent.mkdir(parents=True, exist_ok=True)
        draft_md.write_text("# Draft\n", encoding="utf-8")
        with (self.home / ".claude/projects/p/bbb.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T02:02:00Z",
                "message": {
                    "id": "mb2",
                    "model": "claude-sonnet-4-6",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "content": [
                        {"type": "tool_use", "name": "Write", "input": {"file_path": str(notes_md)}},
                        {"type": "tool_use", "name": "Write", "input": {"file_path": str(draft_md)}},
                    ],
                },
            }) + "\n")
        self.srv.sync.invalidate()

        status, docs = self.get("/api/docs?project=C-CodeX&limit=1")
        self.assertEqual(status, 200)
        self.assertIn("version", docs)
        self.assertEqual(docs["total"], 2)
        self.assertEqual(docs["old_total"], 0)
        self.assertEqual(len(docs["items"]), 1)
        self.assertIsNotNone(docs["next_cursor"])
        self.assertEqual(docs["items"][0]["session_id"], "aaa")

        status2, page2 = self.get(f"/api/docs?project=C-CodeX&limit=1&cursor={docs['next_cursor']}")
        self.assertEqual(status2, 200)
        self.assertIsNone(page2["next_cursor"])
        self.assertNotEqual(page2["items"][0]["path"], docs["items"][0]["path"])

        st_drafts, with_drafts = self.get("/api/docs?project=C-CodeX&drafts=1")
        self.assertEqual(st_drafts, 200)
        self.assertEqual(with_drafts["total"], 3)

        doc_path = docs["items"][0]["path"]
        self.assertEqual(self.post("/api/doc-state", {"path": doc_path, "state": "old"})[0], 200)
        st_cur, docs_cur = self.get("/api/docs?project=C-CodeX&old=0")
        self.assertEqual(st_cur, 200)
        self.assertEqual((docs_cur["total"], docs_cur["old_total"]), (1, 1))
        self.assertNotIn(doc_path, [f["path"] for f in docs_cur["items"]])

        st_old, docs_old = self.get("/api/docs?project=C-CodeX&old=1")
        self.assertEqual(st_old, 200)
        self.assertEqual((docs_old["total"], docs_old["old_total"]), (1, 1))
        self.assertEqual([f["path"] for f in docs_old["items"]], [doc_path])

        st_links, links = self.get("/api/links?project=C-CodeX&q=superpowers")
        self.assertEqual(st_links, 200)
        self.assertIn("version", links)
        self.assertEqual(links["total"], 1)
        self.assertEqual(links["items"][0]["url"], "https://github.com/obra/superpowers")
        self.assertEqual(links["items"][0]["session_id"], "aaa")

    def test_data_contains_folders(self):
        st, data = self.get("/api/data")
        self.assertEqual(st, 200)
        self.assertEqual(data["folders"], [])
        st_c, created = self.post("/api/folder", {"op": "create", "name": "Work"})
        self.assertEqual(st_c, 200)
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": created["id"]})[0], 200)
        st2, data2 = self.get("/api/data")
        self.assertEqual(st2, 200)
        self.assertEqual(data2["folders"], [{"id": created["id"], "name": "Work", "projects": ["C-CodeX"]}])

    def test_folder_create_rename_delete(self):
        st, created = self.post("/api/folder", {"op": "create", "name": "  Work  "})
        self.assertEqual(st, 200)
        fid = created["id"]
        self.assertIsInstance(fid, str)
        self.assertEqual(len(fid), 8)
        self.assertEqual(self.get("/api/data")[1]["folders"], [{"id": fid, "name": "Work", "projects": []}])

        st_ren, ren = self.post("/api/folder", {"op": "rename", "id": fid, "name": "  Office  "})
        self.assertEqual((st_ren, ren), (200, {"ok": True}))
        self.assertEqual(self.get("/api/data")[1]["folders"], [{"id": fid, "name": "Office", "projects": []}])

        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": fid})[0], 200)
        st_del, d = self.post("/api/folder", {"op": "delete", "id": fid})
        self.assertEqual((st_del, d), (200, {"ok": True}))
        data = self.get("/api/data")[1]
        self.assertEqual(data["folders"], [])
        self.assertIn("C-CodeX", data["projects"])

    def test_folder_assign_moves_between_folders(self):
        f1 = self.post("/api/folder", {"op": "create", "name": "One"})[1]["id"]
        f2 = self.post("/api/folder", {"op": "create", "name": "Two"})[1]["id"]
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": f1}), (200, {"ok": True}))
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": f2}), (200, {"ok": True}))
        folders = self.get("/api/data")[1]["folders"]
        self.assertEqual(next(f for f in folders if f["id"] == f1)["projects"], [])
        self.assertEqual(next(f for f in folders if f["id"] == f2)["projects"], ["C-CodeX"])

    def test_folder_assign_null_removes_membership(self):
        f1 = self.post("/api/folder", {"op": "create", "name": "One"})[1]["id"]
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": f1})[0], 200)
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": None}), (200, {"ok": True}))
        folders = self.get("/api/data")[1]["folders"]
        self.assertEqual(next(f for f in folders if f["id"] == f1)["projects"], [])

    def test_folder_duplicate_name_rejected(self):
        self.assertEqual(self.post("/api/folder", {"op": "create", "name": "Alpha"})[0], 200)
        self.assertEqual(self.post("/api/folder", {"op": "create", "name": "alpha"})[0], 400)
        self.assertEqual(self.post("/api/folder", {"op": "create", "name": "  ALPHA  "})[0], 400)
        self.assertEqual(len(self.get("/api/data")[1]["folders"]), 1)

    def test_folder_unknown_id_404(self):
        f1 = self.post("/api/folder", {"op": "create", "name": "Keep"})[1]["id"]
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": f1})[0], 200)
        self.assertEqual(self.post("/api/folder", {"op": "rename", "id": "missing", "name": "New"})[0], 404)
        self.assertEqual(self.post("/api/folder", {"op": "delete", "id": "missing"})[0], 404)
        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": "missing"})[0], 404)
        folders = self.get("/api/data")[1]["folders"]
        self.assertEqual(folders, [{"id": f1, "name": "Keep", "projects": ["C-CodeX"]}])

    def test_folder_rename_validation(self):
        f1 = self.post("/api/folder", {"op": "create", "name": "Alpha"})[1]["id"]
        self.post("/api/folder", {"op": "create", "name": "Beta"})
        for bad in ("", "   ", "a" * 61, "beta", "BETA"):
            with self.subTest(bad=bad):
                self.assertEqual(self.post("/api/folder", {"op": "rename", "id": f1, "name": bad})[0], 400)
        self.assertEqual(self.post("/api/folder", {"op": "rename", "id": f1, "name": "alpha"}), (200, {"ok": True}))
        folders = self.get("/api/data")[1]["folders"]
        self.assertEqual(next(f for f in folders if f["id"] == f1)["name"], "alpha")

    def test_folder_bad_types_400(self):
        f1 = self.post("/api/folder", {"op": "create", "name": "Alpha"})[1]["id"]
        bad_bodies = [
            [],
            "str",
            {},
            {"op": "bogus"},
            {"op": 123},
            {"op": "create"},
            {"op": "create", "name": 123},
            {"op": "create", "name": ""},
            {"op": "create", "name": "   "},
            {"op": "create", "name": "a" * 61},
            {"op": "rename", "id": 123, "name": "Ok"},
            {"op": "rename", "id": f1, "name": 123},
            {"op": "delete", "id": None},
            {"op": "delete", "id": 99},
            {"op": "assign", "project": 123, "folder_id": f1},
            {"op": "assign", "project": "", "folder_id": f1},
            {"op": "assign", "project": "   ", "folder_id": f1},
            {"op": "assign", "project": "x" * 121, "folder_id": f1},
            {"op": "assign", "project": "C-CodeX", "folder_id": 123},
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/folder", body)[0], 400)

    def test_folder_ops_bump_version(self):
        v1 = self.get("/api/version")[1]["version"]
        with mock.patch.object(self.srv.sync, "invalidate", wraps=self.srv.sync.invalidate) as inv:
            self.assertEqual(self.post("/api/folder", {"op": "create", "name": ""})[0], 400)
            self.assertEqual(self.post("/api/folder", {"op": "delete", "id": "nope"})[0], 404)
            self.assertEqual(inv.call_count, 0)
            self.assertEqual(self.get("/api/version")[1]["version"], v1)

            st, created = self.post("/api/folder", {"op": "create", "name": "One"})
            self.assertEqual(st, 200)
            v2 = self.get("/api/version")[1]["version"]
            self.assertGreater(v2, v1)

            self.assertEqual(self.post("/api/folder", {"op": "create", "name": "one"})[0], 400)
            self.assertEqual(inv.call_count, 1)
            self.assertEqual(self.get("/api/version")[1]["version"], v2)

        self.assertEqual(self.post("/api/folder", {"op": "rename", "id": created["id"], "name": "Two"})[0], 200)
        v3 = self.get("/api/version")[1]["version"]
        self.assertGreater(v3, v2)

        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": created["id"]})[0], 200)
        v4 = self.get("/api/version")[1]["version"]
        self.assertGreater(v4, v3)

        self.assertEqual(self.post("/api/folder", {"op": "assign", "project": "C-CodeX", "folder_id": None})[0], 200)
        v5 = self.get("/api/version")[1]["version"]
        self.assertGreater(v5, v4)

        self.assertEqual(self.post("/api/folder", {"op": "delete", "id": created["id"]})[0], 200)
        v6 = self.get("/api/version")[1]["version"]
        self.assertGreater(v6, v5)

    def test_website_icons_served_with_expected_headers(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        host = f"127.0.0.1:{self.port}"
        try:
            conn.request("GET", "/", headers={"Host": host})
            r = conn.getresponse()
            html = r.read().decode("utf-8")
            self.assertEqual(r.status, 200)
            for ref in ('href="/icon.svg"', 'href="/favicon.ico"', 'href="/apple-touch-icon.png"'):
                self.assertIn(ref, html)

            for path, ctype, magic in (
                ("/icon.svg", "image/svg+xml", b"<svg"),
                ("/favicon.ico", "image/x-icon", b"\x00\x00\x01\x00"),
                ("/apple-touch-icon.png", "image/png", b"\x89PNG\r\n\x1a\n"),
            ):
                conn.request("GET", path, headers={"Host": host})
                resp = conn.getresponse()
                body = resp.read()
                self.assertEqual(resp.status, 200, path)
                self.assertEqual(resp.getheader("Content-Type"), ctype, path)
                self.assertEqual(resp.getheader("Content-Length"), str(len(body)), path)
                self.assertTrue(body.startswith(magic), path)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
