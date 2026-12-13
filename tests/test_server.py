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
            for path in ("/api/data", "/api/version", "/api/changes?since=0"):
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


if __name__ == "__main__":
    unittest.main()
