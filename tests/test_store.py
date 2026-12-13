import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import store


class StoreLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()

    def test_lock_is_reentrant_and_held_during_load(self):
        store.update(self.home, lambda st: st["projects"].append("Alpha"))
        held_by_caller: list[bool] = []
        real_loads = store.json.loads

        def check_lock(text, *args, **kwargs):
            acquired: list[bool] = []

            def probe():
                got = store._LOCK.acquire(blocking=False)
                acquired.append(got)
                if got:
                    store._LOCK.release()

            t = threading.Thread(target=probe)
            t.start()
            t.join(timeout=2)
            held_by_caller.append(acquired == [False])
            return real_loads(text, *args, **kwargs)

        with mock.patch.object(store.json, "loads", check_lock):
            loaded = store.load(self.home)
        self.assertEqual(loaded["projects"], ["Alpha"])
        self.assertEqual(held_by_caller, [True])

    def test_corrupt_load_and_update_do_not_race(self):
        path = store.data_dir(self.home) / "data.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{corrupt", encoding="utf-8")

        entered_load = threading.Event()
        release_load = threading.Event()
        real_rename = store.os.rename

        def slow_rename(src, dst):
            entered_load.set()
            release_load.wait(timeout=2)
            return real_rename(src, dst)

        errors: list[BaseException] = []

        def run_load():
            try:
                store.load(self.home)
            except BaseException as exc:
                errors.append(exc)

        def run_update():
            try:
                store.update(self.home, lambda st: st["projects"].append("Saved"))
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(store.os, "rename", slow_rename):
            t_load = threading.Thread(target=run_load)
            t_load.start()
            self.assertTrue(entered_load.wait(timeout=2))

            t_upd = threading.Thread(target=run_update)
            t_upd.start()
            release_load.set()

            t_load.join(timeout=2)
            t_upd.join(timeout=2)

        self.assertEqual(errors, [])
        self.assertEqual(store.load(self.home)["projects"], ["Saved"])
        self.assertTrue(any(f.read_text(encoding="utf-8") == "{corrupt" for f in path.parent.glob("data.json.broken*")))

    def test_load_filters_malformed_folders(self):
        valid = {"id": "one", "name": "Work", "projects": ["Alpha"]}
        junk = [None, 1, "bad", [], {}, {"id": 1, "name": "x", "projects": []},
                {"id": "x", "name": None, "projects": []},
                {"id": "x", "name": "x", "projects": "Alpha"},
                {"id": "x", "name": "x", "projects": ["Alpha", 1]}]
        path = store.data_dir(self.home) / "data.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"folders": junk + [valid]}), encoding="utf-8")
        self.assertEqual(store.load(self.home)["folders"], [valid])
        store.update(self.home, lambda st: st["folders"][0].update(name="Office"))
        self.assertEqual(store.load(self.home)["folders"], [{**valid, "name": "Office"}])

    def test_load_old_store_has_empty_folders(self):
        path = store.data_dir(self.home) / "data.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "projects": ["Alpha"],
            "choices": {},
            "renames": {},
            "moves": {},
            "pins": [],
            "doc_state": {},
        }), encoding="utf-8")
        loaded = store.load(self.home)
        self.assertEqual(loaded["folders"], [])


if __name__ == "__main__":
    unittest.main()
