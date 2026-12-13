import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock

import apply, build, scan
from tests.fake_home import make_home


class FinalReview(unittest.TestCase):
    def test_title_never_overwrites_a_line_written_meanwhile(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "s.jsonl"
            log.write_bytes(b'{"n":1}\n')
            real_open = os.open

            def other_writer_first(path, flags, *a, **kw):
                if Path(path) == log and flags & os.O_WRONLY:
                    with open(log, "ab") as f:
                        f.write(b'{"n":2}\n')
                return real_open(path, flags, *a, **kw)

            with mock.patch("os.open", other_writer_first):
                apply.append_title(log, "s", "T")
            lines = [json.loads(x) for x in log.read_text().splitlines()]
            self.assertEqual([x.get("n") for x in lines[:2]], [1, 2])
            self.assertEqual(lines[2]["customTitle"], "T")

    def test_one_broken_agy_database_keeps_the_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = make_home(Path(tmp))
            (home / ".gemini/antigravity/conversation_summaries.db").write_bytes(b"not a database")
            sessions, warnings = scan.scan_all(home)
            self.assertIn("agy", {s["tool"] for s in sessions})
            self.assertEqual(len(warnings), 1)
            self.assertIn("agy", warnings[0])

    def test_message_typed_while_claude_was_working_is_the_last_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = make_home(Path(tmp))
            log = home / ".claude/projects/p/aaa.jsonl"
            queued = lambda kind, text: json.dumps({"type": "attachment", "timestamp": "2026-12-11T05:00:00Z", "attachment": {
                "type": "queued_command", "origin": {"kind": kind}, "prompt": [{"type": "text", "text": text}]}}) + "\n"
            with open(log, "a") as f:
                f.write(queued("human", "câu gửi giữa lượt") + queued("task-notification", "tin hệ thống"))
            s = next(s for s in scan.scan_claude(home, {}) if s["id"] == "aaa")
            self.assertEqual((s["last"], s["turns"]), ("câu gửi giữa lượt", 3))

    def test_token_cut_off_or_without_dots_is_masked(self):
        cut = "eyJ" + "hbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" * 2
        for text in (f"dùng {cut}", f"https://x.atlassian.net/p/{cut}", f"{cut}.abc"):
            self.assertNotIn(cut[:20], build._mask_urls_in_text(text), text[:12])
        self.assertEqual(build._mask_urls_in_text("task-list-of-things-to-do-today.md"), "task-list-of-things-to-do-today.md")

    def test_cache_from_an_older_parser_is_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = make_home(Path(tmp))
            cache = Path(tmp) / "cache.json"
            scan.scan_all(home, cache)
            data = json.loads(cache.read_text())
            data.pop("version")
            key = str(home / ".claude/projects/p/aaa.jsonl")
            data[key][-1]["title"] = "cũ"
            cache.write_text(json.dumps(data))
            sessions, _ = scan.scan_all(home, cache)
            self.assertNotEqual(next(s for s in sessions if s["id"] == "aaa")["title"], "cũ")
