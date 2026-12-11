import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import apply
import build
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


if __name__ == "__main__":
    unittest.main()
