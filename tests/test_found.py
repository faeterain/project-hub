from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import time
import unittest

import found
import scan
from tests.fake_home import write_jsonl


class FoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.work = self.home / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        self.t0 = datetime(2026, 12, 11, 4, 0, 0, tzinfo=timezone.utc).timestamp()
        self.t1 = datetime(2026, 12, 11, 4, 5, 0, tzinfo=timezone.utc).timestamp()

    def _touch(self, rel: str, mtime: float | None = None) -> Path:
        p = self.work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"ok")
        ts = self.t1 if mtime is None else mtime
        os.utime(p, (ts, ts))
        return p

    def test_three_path_forms_and_exclusions(self):
        f_quoted = self._touch("out/My Report.xlsx")
        f_unquoted = self._touch("report.docx")
        f_eq = self._touch("eq.PDF")
        f_md = self._touch("docs/a b.pptx")
        f_tilde = self._touch("tilde.docx")
        f_old = self._touch("old.pdf", mtime=self.t0 - 120)
        f_new = self._touch("future.docx", mtime=self.t1 + 900)
        f_lock = self._touch("~$x.docx")
        f_nm = self._touch("node_modules/pkg/dep.pdf")
        f_same_url_name = self._touch("web.pdf")

        # Put f_same_url_name inside window so only the URL rule prevents picking it up
        # if it was only mentioned as an https:// URL.
        sub_cwd = self.work / "sub"
        sub_cwd.mkdir(exist_ok=True)
        f_rel_cwd = self._touch("sub/rel.docx")

        records = [
            {
                "type": "user",
                "timestamp": "2026-12-11T04:00:00Z",
                "cwd": str(self.work),
                "message": {"role": "user", "content": "Build reports"},
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-11T04:02:00Z",
                "message": {
                    "id": "m1",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Bash",
                            "input": {
                                "command": (
                                    f'python3 make.py --out "{f_quoted}" -o={f_eq.name} '
                                    f'report.docx missing.pdf {f_old.name} {f_new.name} '
                                    f'{f_lock.name} node_modules/pkg/dep.pdf'
                                )
                            },
                        },
                        {
                            "type": "text",
                            "text": (
                                f"Done: [deck](docs/a%20b.pptx), ~/work/{f_tilde.name}, "
                                f"https://example.com/{f_same_url_name.name}, "
                                f"[remote](https://example.com/remote.pdf)"
                            ),
                        },
                    ],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-11T04:05:00Z",
                "cwd": str(sub_cwd),
                "message": {
                    "id": "m2",
                    "usage": {"input_tokens": 5, "output_tokens": 5},
                    "content": [{"type": "text", "text": "Also rel.docx and ../report.docx"}],
                },
            },
        ]
        write_jsonl(self.home / ".claude/projects/p/s1.jsonl", records)

        sessions = scan.scan_claude(self.home, {})
        sess = next(s for s in sessions if s["id"] == "s1")
        got = {f["path"]: f["at"] for f in sess["files"]}

        self.assertEqual(
            set(got),
            {
                str(f_quoted),
                str(f_unquoted),
                str(f_eq),
                str(f_md),
                str(f_tilde),
                str(f_rel_cwd),
            },
        )
        # report.docx was last mentioned at 04:05:00Z
        self.assertEqual(got[str(f_unquoted)], "2026-12-11T04:05:00+00:00")
        self.assertEqual(got[str(f_quoted)], "2026-12-11T04:02:00+00:00")

    def test_malformed_and_huge_strings_do_not_hang_or_raise(self):
        huge = ('"' + "a/" * 50_000 + 'report.docx') + (" x" * 200_000) + " end.pdf"
        t0 = time.monotonic()
        res = found.extract_candidates(huge)
        elapsed = time.monotonic() - t0
        self.assertIsInstance(res, list)
        self.assertLess(elapsed, 1.0)
        self.assertEqual(found.extract_candidates(""), [])

    def test_html_paths_found_but_not_html_urls(self):
        text = 'node render.js flow.json "out/flow diagram.html" > /dev/null; see https://site.test/docs/page.html'
        self.assertEqual(found.extract_candidates(text), ["out/flow diagram.html"])

    def test_bash_written_md_and_cd_prefix(self):
        self.assertEqual(found.extract_candidates("cat > out/a.md <<'EOF'"), ["out/a.md"])
        self.assertEqual(found.command_cwd("cd /x/y; python3 f.py", "/z"), "/x/y")
        self.assertEqual(found.command_cwd("cd sub && ls", "/z"), "/z/sub")
        self.assertEqual(found.command_cwd("ls a.md", "/z"), "/z")

    def test_cache_version_bumped(self):
        self.assertEqual(scan.CACHE_VERSION, 7)


if __name__ == "__main__":
    unittest.main()
