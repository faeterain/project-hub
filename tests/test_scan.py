import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.assertEqual(
            s["usage"],
            {"claude-sonnet-4-6": {"input": 100, "output": 50, "cache_read": 0, "cache_write": 0}},
        )

    def test_cache_version_is_7(self):
        self.assertEqual(scan.CACHE_VERSION, 7)


    def test_cut_off_last_line_is_skipped(self):
        log = self.home / ".claude/projects/p/aaa.jsonl"
        log.write_text(log.read_text(encoding="utf-8") + '{"type":"user","mess', encoding="utf-8")
        self.assertEqual(next(s for s in scan.scan_claude(self.home, {}) if s["id"] == "aaa")["turns"], 2)

    def test_api_request_lines_are_not_json_decoded(self):
        log = self.home / ".claude/projects/p/aaa.jsonl"
        with log.open("a", encoding="utf-8") as f:
            f.write('{"type":"api-request","sessionId":"aaa","id":"r1","timestamp":"2026-12-11T04:30:00Z","params":{"x":"y"}}\n')
            f.write('{"type":"api-request-blob","sessionId":"aaa"}\n')
        decoded, real = [], scan.json.loads

        def record(text, *args, **kwargs):
            decoded.append(text)
            return real(text, *args, **kwargs)

        with mock.patch.object(scan.json, "loads", record):
            s = next(s for s in scan.scan_claude(self.home, {}) if s["id"] == "aaa")
        self.assertEqual([t for t in decoded if t.startswith('{"type":"api-request"')], [])
        self.assertTrue(any(t.startswith('{"type":"api-request-blob"') for t in decoded))
        self.assertEqual(s["end"], "2026-12-11T04:30:00+00:00")

    def test_unusual_api_request_lines_match_full_decoding(self):
        head = '{"type":"api-request","sessionId":"aaa","id":"r1",'
        ts = '"timestamp":"2026-12-11T04:30:00Z"'
        cases = {
            "space after colon": head + '"timestamp": "2026-12-11T04:30:00Z","params":{}}',
            "escaped Z": head + '"timestamp":"2026-12-11T04:30:00' + chr(92) + 'u005a","params":{}}',
            "nested timestamp first": '{"type":"api-request","sessionId":"aaa","params":{"timestamp":"2026-12-11T09:00:00Z"},' + ts + '}',
            "sidechain": head + ts + ',"isSidechain":true}',
            "message": head + ts + ',"message":{"role":"user","content":"https://github.com/obra/ponytail"}}',
        }
        log = self.home / ".claude/projects/p/aaa.jsonl"
        base = log.read_text(encoding="utf-8")

        def parse(line):
            log.write_text(base + line + "\n", encoding="utf-8")
            return scan._parse_claude_main(log, home=self.home)

        for name, line in cases.items():
            with self.subTest(name):
                # "{ " is the same JSON but never takes the shortcut, so it is the fully decoded result
                self.assertEqual(parse(line), parse("{ " + line[1:]))

    def test_all_three_tools(self):
        sessions, warnings = scan.scan_all(self.home)
        self.assertEqual({s["tool"] for s in sessions}, {"Claude", "Codex", "agy"})
        self.assertEqual(warnings, [])
        ids = {s["id"] for s in sessions}
        self.assertNotIn("codex-child", ids)
        self.assertNotIn("agent-sub1", ids)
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


class LiveWal(unittest.TestCase):
    def test_open_ro_sees_uncheckpointed_wal_rows(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "live.sqlite"
            w = sqlite3.connect(db)
            w.execute("pragma journal_mode=wal")
            w.execute("pragma wal_autocheckpoint=0")  # keep new rows only in the -wal, like Codex and agy
            w.execute("create table t(x)")
            w.commit()
            w.execute("insert into t values (1)")
            w.commit()
            try:
                con = scan.open_ro(db)
                self.assertEqual(con.execute("select count(*) from t").fetchone()[0], 1)
                con.close()
                stale = sqlite3.connect(f"file:{db}?immutable=1", uri=True)  # the old behaviour, for contrast
                with self.assertRaises(sqlite3.OperationalError):
                    stale.execute("select count(*) from t").fetchone()
                stale.close()
            finally:
                w.close()
