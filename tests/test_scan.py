import tempfile
import unittest
from pathlib import Path

import scan
from tests.fake_home import make_home


class ClaudeScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = make_home(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_main_session(self):
        s = next(s for s in scan.scan_claude(self.home, {}) if s["id"] == "aaa")
        self.assertEqual((s["tool"], s["sub"], s["title"], s["turns"], s["tokens"]), ("Claude", False, "Tên tự đặt", 2, 150))
        self.assertEqual([Path(f["path"]).name for f in s["files"]], ["plan.md"])
        self.assertEqual(s["urls"][0]["url"], "https://github.com/obra/superpowers")
        self.assertTrue(s["files"][0]["at"])

    def test_sub_agent_has_parent(self):
        s = next(s for s in scan.scan_claude(self.home, {}) if s["sub"])
        self.assertEqual((s["parent"], s["title"]), ("aaa", "Tra cứu repo"))

    def test_cut_off_last_line_is_skipped(self):
        log = self.home / ".claude/projects/p/aaa.jsonl"
        log.write_text(log.read_text(encoding="utf-8") + '{"type":"user","mess', encoding="utf-8")
        self.assertEqual(next(s for s in scan.scan_claude(self.home, {}) if s["id"] == "aaa")["turns"], 2)

    def test_all_three_tools(self):
        sessions, warnings = scan.scan_all(self.home)
        self.assertEqual({s["tool"] for s in sessions}, {"Claude", "Codex", "agy"})
        self.assertEqual(warnings, [])
        child = next(s for s in sessions if s["id"] == "codex-child")
        self.assertEqual((child["sub"], child["parent"]), (True, "codex-main"))
        self.assertEqual(sum(s["id"] == "agy-1" for s in sessions), 1)

    def test_broken_source_does_not_hide_the_others(self):
        (self.home / ".codex/state_5.sqlite").write_bytes(b"not a database")
        sessions, warnings = scan.scan_all(self.home)
        self.assertIn("Claude", {s["tool"] for s in sessions})
        self.assertEqual(len(warnings), 1)
        self.assertIn("Codex", warnings[0])

    def test_cache_reused_until_file_changes(self):
        cache = {}
        scan.scan_claude(self.home, cache)
        key = str(self.home / ".claude/projects/p/aaa.jsonl")
        cache[key][2]["title"] = "từ cache"
        self.assertEqual(next(s for s in scan.scan_claude(self.home, cache) if s["id"] == "aaa")["title"], "từ cache")
        with open(key, "a", encoding="utf-8") as f:
            f.write("\n")
        self.assertEqual(next(s for s in scan.scan_claude(self.home, cache) if s["id"] == "aaa")["title"], "Tên tự đặt")


if __name__ == "__main__":
    unittest.main()
