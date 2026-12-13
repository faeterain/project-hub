import os
import tempfile
import unittest
from pathlib import Path

import rules


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.dir = Path(self.tmp.name) / "docs"
        self.home.mkdir()
        self.dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, name: str, mtime: float) -> str:
        p = self.dir / name
        p.write_text("x", encoding="utf-8")
        os.utime(p, (mtime, mtime))
        return str(p)

    def test_project_order(self):
        s = {"id": "x", "files": [{"path": str(self.home / "Work/CCodex/a.md")}], "cwd": "", "head": "workato"}
        self.assertEqual(rules.project_for(s, self.home, {"x": "Mine"}, {"x": "Tree"}), "Mine")
        self.assertEqual(rules.project_for(s, self.home, {}, {"x": "Tree"}), "Tree")
        self.assertEqual(rules.project_for(s, self.home, {}, {}), "C-CodeX")
        self.assertEqual(rules.project_for({**s, "files": []}, self.home, {}, {}), "ZP TH EDI")
        self.assertEqual(rules.project_for({**s, "files": [], "head": "zzz"}, self.home, {}, {}), rules.UNKNOWN)

    def test_versions(self):
        old, new = self.make("plan.md", mtime=1000), self.make("plan_v2.md", mtime=2000)
        marked = rules.mark_old({old: "", new: ""}, {})
        self.assertEqual(marked, {old: "đã có plan_v2.md"})

    def test_date_versions(self):
        old, new = self.make("spec_20261201.md", mtime=1000), self.make("spec-2026-12-11.md", mtime=2000)
        marked = rules.mark_old({old: "", new: ""}, {})
        self.assertEqual(marked, {old: "đã có spec-2026-12-11.md"})

    def test_lower_version_edited_later_is_kept(self):
        old, new = self.make("t.html", mtime=3000), self.make("t_v2.html", mtime=2000)
        self.assertEqual(rules.mark_old({old: "", new: ""}, {}), {})

    def test_deleted_and_override(self):
        a = self.make("a.md", mtime=1000)
        gone = str(self.dir / "gone.md")
        self.assertEqual(rules.mark_old({a: "", gone: ""}, {}), {gone: "đã xoá"})
        self.assertEqual(rules.mark_old({a: "", gone: ""}, {a: "old", gone: "current"}), {a: "bạn đánh dấu cũ"})

    def test_draft(self):
        self.assertTrue(rules.is_draft("/h/p/.agy-brief.md"))
        self.assertTrue(rules.is_draft("/h/p/.agents/t.md"))
        self.assertFalse(rules.is_draft("/h/p/lg_proposal_draft_v1.md"))

    def test_mask_url(self):
        self.assertEqual(
            rules.mask_url("https://u:pw@x.com/f?id=7&access_token=abc&X-Amz-Signature=zz"),
            "https://***@x.com/f?id=7&access_token=***&X-Amz-Signature=***",
        )
        self.assertEqual(
            rules.mask_url("https://x.com/cb#jwt=secret123&view=ok"),
            "https://x.com/cb#jwt=***&view=ok",
        )

    def test_folder_project_is_cached(self):
        rules.folder_project.cache_clear()
        p = str(self.home / "Work/CCodex/a.md")
        self.assertEqual(rules.folder_project(p, self.home), "C-CodeX")
        self.assertEqual(rules.folder_project(p, self.home), "C-CodeX")
        self.assertGreaterEqual(rules.folder_project.cache_info().hits, 1)


if __name__ == "__main__":
    unittest.main()
