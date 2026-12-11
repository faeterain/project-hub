import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock

import apply, scan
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
