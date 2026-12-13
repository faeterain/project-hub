import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import apply
import build
import server
import store
from tests.fake_home import make_home


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = make_home(Path(self.tmp.name), with_ide=True)
        self.workspace = str(self.home / "Work/CCodex")
        self.db = build.state_db_path(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def read_state(self) -> dict:
        with sqlite3.connect(self.db) as con:
            raw = con.execute("SELECT value FROM ItemTable WHERE key='Anthropic.claude-code'").fetchone()[0]
        return json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)

    def read_other_row(self):
        with sqlite3.connect(self.db) as con:
            return con.execute("SELECT value FROM ItemTable WHERE key='other.extension'").fetchone()[0]

    def test_title_goes_on_its_own_line(self):
        log = Path(self.tmp.name) / "s.jsonl"
        log.write_text('{"type":"user"}', encoding="utf-8")
        apply.append_title(log, "s", "Tên mới")
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["customTitle"], "Tên mới")

    def test_ide_running_leaves_database_alone(self):
        store.update(self.home, lambda x: (x["renames"].update(aaa="T"), x["moves"].update(aaa="Mới")))
        before = self.db.read_bytes()
        r = apply.apply_pending(self.home, running=True)
        self.assertEqual((r["renamed"], r["grouped"]), (1, 0))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertIn("aaa", store.load(self.home)["moves"])

    def test_group_written_with_backup_and_restore(self):
        store.update(self.home, lambda x: x["moves"].update(aaa="Mới"))
        before = self.read_state()
        other_before = self.read_other_row()
        r = apply.apply_pending(self.home, running=False)
        after = self.read_state()
        groups = after[f"sessionGroups:{self.workspace}"]
        self.assertEqual([g["name"] for g in groups if "aaa" in g["sessionIds"]], ["Mới"])
        self.assertEqual(after["hiddenSessionIds"], before["hiddenSessionIds"])
        self.assertEqual(self.read_other_row(), other_before)
        self.assertTrue(Path(r["backup"]).exists())
        apply.restore(self.home, running=False)
        self.assertEqual(self.read_state(), before)

    def test_log_cwd_in_a_subfolder_uses_the_workspace_key(self):
        store.update(self.home, lambda x: x["moves"].update(bbb="Mới"))
        r = apply.apply_pending(self.home, running=False)
        state = self.read_state()
        self.assertEqual(r["grouped"], 1)
        self.assertEqual([k for k in state if k.startswith("sessionGroups:")], [f"sessionGroups:{self.workspace}"])
        self.assertIn("bbb", next(g for g in state[f"sessionGroups:{self.workspace}"] if g["name"] == "Mới")["sessionIds"])

    def test_unknown_workspace_is_skipped(self):
        store.update(self.home, lambda x: x["moves"].update(ccc="Mới"))
        before = self.read_state()
        r = apply.apply_pending(self.home, running=False)
        self.assertEqual(r["grouped"], 0)
        self.assertEqual(self.read_state(), before)
        self.assertIn("ccc", store.load(self.home)["moves"])

    def test_non_claude_entries_skipped_and_removed_from_pending(self):
        store.update(self.home, lambda x: (x["renames"].update({"codex-main": "X"}), x["moves"].update({"agy-1": "Mới"})))
        r = apply.apply_pending(self.home, running=False)
        self.assertEqual((r["renamed"], r["grouped"]), (0, 0))
        self.assertEqual(len(r["skipped"]), 2)
        st = store.load(self.home)
        self.assertEqual(st["renames"], {})
        self.assertEqual(st["moves"], {})

    def test_restore_guards(self):
        with self.assertRaises(RuntimeError):
            apply.restore(self.home, running=True)
        with self.assertRaises(RuntimeError):
            apply.restore(self.home, running=False)

    def test_local_titles(self):
        # Legacy non-Claude rename in renames migrates to local_titles before clearing renames
        store.update(self.home, lambda s: s["renames"].update({"codex-main": "Tên riêng"}))
        d_legacy = build.build_data(self.home)
        self.assertEqual(d_legacy["pending"], 0)
        apply.apply_pending(self.home, running=False)
        after = store.load(self.home)
        self.assertEqual(after["local_titles"]["codex-main"], "Tên riêng")
        self.assertNotIn("codex-main", after["renames"])

        # Reload keeps local title
        reloaded = build.build_data(self.home)
        codex_sess = next(s for s in reloaded["sessions"] if s["id"] == "codex-main")
        self.assertEqual(codex_sess["title"], "Tên riêng")

        # Concurrent local_titles update is not overwritten by legacy migration
        store.update(self.home, lambda s: s["renames"].update({"agy-1": "Cũ"}))
        orig_scan = apply.scan.scan_all
        def concurrent_scan(*a, **kw):
            store.update(self.home, lambda s: s["local_titles"].update({"agy-1": "Mới hơn"}))
            return orig_scan(*a, **kw)
        with patch.object(apply.scan, "scan_all", side_effect=concurrent_scan):
            apply.apply_pending(self.home, running=False)
        self.assertEqual(store.load(self.home)["local_titles"]["agy-1"], "Mới hơn")
        self.assertNotIn("agy-1", store.load(self.home)["renames"])

        # Server endpoints route Codex/agy to local_titles/choices and keep preview matching pending
        srv = server.make_server(self.home, 0, "t0ken")
        srv.sync.start()
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            def call(path, body=None):
                data = None if body is None else json.dumps(body).encode("utf-8")
                headers = {"X-Hub-Token": "t0ken"}
                if data is not None:
                    headers["Content-Type"] = "application/json"
                req = urllib.request.Request(base_url + path, data=data, headers=headers, method="GET" if data is None else "POST")
                with urllib.request.urlopen(req, timeout=5) as r:
                    return json.loads(r.read().decode("utf-8"))

            call("/api/rename", {"id": "codex-main", "title": "Codex riêng"})
            call("/api/move", {"id": "agy-1", "project": "Presale"})
            st_mid = store.load(self.home)
            self.assertEqual(st_mid["local_titles"]["codex-main"], "Codex riêng")
            self.assertNotIn("codex-main", st_mid["renames"])
            self.assertEqual(st_mid["choices"]["agy-1"], "Presale")
            self.assertNotIn("agy-1", st_mid["moves"])
            self.assertEqual(build.build_data(self.home)["pending"], 0)

            call("/api/rename", {"id": "aaa", "title": "Claude mới"})
            call("/api/move", {"id": "aaa", "project": "Presale"})
            prev = call("/api/apply-preview")
            d_now = build.build_data(self.home)
            self.assertEqual(len(prev["renames"]) + len(prev["moves"]), d_now["pending"])
            self.assertEqual(prev["claude_count"], 1)
            self.assertEqual(prev["ide_count"], 1)
            self.assertEqual(prev["local_count"], 2)
        finally:
            srv.sync.stop()
            srv.shutdown()
            srv.server_close()

        # Apply with IDE open writes Claude rename, keeps Claude move, preserves Codex/agy local_titles, keeps unknown ID
        store.update(self.home, lambda s: s["renames"].update({"unknown-id": "Giữ lại"}))
        res_open = apply.apply_pending(self.home, running=True)
        self.assertEqual((res_open["renamed"], res_open["grouped"]), (1, 0))
        st_open = store.load(self.home)
        self.assertEqual(st_open["local_titles"]["codex-main"], "Codex riêng")
        self.assertIn("aaa", st_open["moves"])
        self.assertEqual(st_open["renames"]["unknown-id"], "Giữ lại")

        # Apply with IDE closed creates backup, groups Claude move, preserves local_titles
        res_closed = apply.apply_pending(self.home, running=False)
        self.assertEqual(res_closed["grouped"], 1)
        self.assertTrue(Path(res_closed["backup"]).exists())
        self.assertEqual(store.load(self.home)["local_titles"]["codex-main"], "Codex riêng")
        self.assertNotIn("aaa", store.load(self.home)["moves"])


if __name__ == "__main__":
    unittest.main()
