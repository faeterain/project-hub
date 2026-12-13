import tempfile
import unittest
from pathlib import Path

import build
import store
from tests.fake_home import make_home


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = make_home(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_data_shape(self):
        d = build.build_data(self.home)
        s = next(s for s in d["sessions"] if s["id"] == "aaa")
        self.assertEqual(s["project"], "C-CodeX")
        self.assertEqual(set(s["files"][0]), {"path", "short", "at", "project", "old", "draft"})
        self.assertEqual(d["pending"], 0)
        self.assertEqual(s["files"][0]["short"], "~/Work/CCodex/plan.md")
        self.assertNotIn("cwd", s)
        self.assertNotIn("head", s)

    def test_moved_folder_is_followed(self):
        (self.home / "Work/CCodex/01_docs").mkdir()
        (self.home / "Work/CCodex/plan.md").rename(self.home / "Work/CCodex/01_docs/plan.md")
        d = build.build_data(self.home)
        s = next(s for s in d["sessions"] if s["id"] == "aaa")
        self.assertEqual(next(f for f in s["files"] if f["path"].endswith("plan.md"))["old"], "đã xoá")
        pm = store.data_dir(self.home) / "path_map.json"
        pm.parent.mkdir(parents=True, exist_ok=True)
        pm.write_text('[{"from": "%s/Work/CCodex/plan.md", "to": "%s/Work/CCodex/01_docs/plan.md"}]' % (self.home, self.home))
        s = next(s for s in build.build_data(self.home)["sessions"] if s["id"] == "aaa")
        f = next(f for f in s["files"] if f["path"].endswith("plan.md"))
        self.assertEqual((f["path"], f["old"]), (str(self.home / "Work/CCodex/01_docs/plan.md"), ""))

    def test_choices_and_rename_win(self):
        store.update(
            self.home,
            lambda x: (x["choices"].update(aaa="Mới"), x["moves"].update(aaa="Mới"), x["renames"].update(aaa="Đổi")),
        )
        d = build.build_data(self.home)
        s = next(s for s in d["sessions"] if s["id"] == "aaa")
        self.assertEqual((s["project"], s["title"], d["pending"]), ("Mới", "Đổi", 2))
        self.assertIn("Mới", d["projects"])

    def test_corrupt_store_is_kept(self):
        p = store.data_dir(self.home) / "data.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{oops", encoding="utf-8")
        self.assertEqual(store.load(self.home)["pins"], [])
        self.assertEqual((p.parent / "data.json.broken").read_text(encoding="utf-8"), "{oops")

    def test_empty_user_project_is_included(self):
        store.update(self.home, lambda x: x["projects"].append("Dự án rỗng"))
        d = build.build_data(self.home)
        self.assertIn("Dự án rỗng", d["projects"])


if __name__ == "__main__":
    unittest.main()
