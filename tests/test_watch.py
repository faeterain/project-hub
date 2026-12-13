import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build
import claude_log
import store
import watch
from tests.fake_home import make_home, write_jsonl


class FakeClock:
    def __init__(self, start: float = 0.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, sec: float) -> None:
        self.now += sec


def _append_user_turn(log: Path, ts: str, text: str) -> None:
    rec = {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


class SignatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = make_home(Path(self.tmp.name), with_ide=True)

    def test_signature_stable_without_changes(self):
        self.assertEqual(watch.signature(self.home), watch.signature(self.home))

    def test_signature_changes_when_log_appended(self):
        before = watch.signature(self.home)
        _append_user_turn(self.home / ".claude/projects/p/aaa.jsonl", "2026-12-11T04:05:00Z", "More")
        self.assertNotEqual(before, watch.signature(self.home))

    def test_signature_changes_for_new_log_file(self):
        before = watch.signature(self.home)
        write_jsonl(
            self.home / ".claude/projects/p/ddd.jsonl",
            [{"type": "user", "timestamp": "2026-12-11T05:00:00Z", "message": {"content": "New"}}],
        )
        self.assertNotEqual(before, watch.signature(self.home))

    def test_signature_changes_when_only_wal_changes(self):
        codex_wal = self.home / ".codex/state_5.sqlite-wal"
        before = watch.signature(self.home)
        codex_wal.write_bytes(b"wal-1")
        after_create = watch.signature(self.home)
        self.assertNotEqual(before, after_create)
        codex_wal.write_bytes(b"wal-1-grown")
        self.assertNotEqual(after_create, watch.signature(self.home))

        agy_wal = self.home / ".gemini/antigravity/conversation_summaries.db-wal"
        before_agy = watch.signature(self.home)
        agy_wal.write_bytes(b"agy-wal-1")
        after_agy = watch.signature(self.home)
        self.assertNotEqual(before_agy, after_agy)
        agy_wal.write_bytes(b"agy-wal-1-grown")
        self.assertNotEqual(after_agy, watch.signature(self.home))

    def test_signature_detects_inode_change_with_same_size_and_mtime(self):
        log = self.home / ".claude/projects/p/aaa.jsonl"
        st = log.stat()
        before = watch.signature(self.home)
        raw = log.read_bytes()
        tmp_log = log.with_name("aaa.jsonl.new")
        tmp_log.write_bytes(raw)
        os.utime(tmp_log, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(tmp_log, log)
        new_st = log.stat()
        self.assertEqual((new_st.st_size, new_st.st_mtime_ns), (st.st_size, st.st_mtime_ns))
        self.assertNotEqual(new_st.st_ino, st.st_ino)
        self.assertNotEqual(before, watch.signature(self.home))

    def test_signature_handles_vanishing_file(self):
        target = self.home / ".claude/projects/p/aaa.jsonl"
        before = watch.signature(self.home)
        real_stat = Path.stat

        def flaky_stat(path_self, *args, **kwargs):
            if path_self == target:
                raise FileNotFoundError(str(path_self))
            return real_stat(path_self, *args, **kwargs)

        with mock.patch.object(Path, "stat", flaky_stat):
            sig = watch.signature(self.home)
        self.assertNotEqual(before, sig)
        self.assertIn((str(target), None, None, None), sig)


class SyncStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = make_home(Path(self.tmp.name))
        self.clock = FakeClock(100.0)

    def test_rebuild_is_throttled(self):
        calls = 0
        real_build = build.build_data

        def counted(home):
            nonlocal calls
            calls += 1
            return real_build(home)

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        log = self.home / ".claude/projects/p/aaa.jsonl"
        with mock.patch.object(build, "build_data", counted):
            _append_user_turn(log, "2026-12-11T04:05:00Z", "Turn 3")
            sync._tick()
            self.assertEqual(calls, 1)
            self.assertEqual(sync.current_version(), sync._start_version + 1)

            _append_user_turn(log, "2026-12-11T04:06:00Z", "Turn 4")
            self.clock.advance(1.0)
            sync._tick()
            self.assertEqual(calls, 1)
            self.assertEqual(sync.current_version(), sync._start_version + 1)

            self.clock.advance(4.5)
            sync._tick()
            self.assertEqual(calls, 2)
            self.assertEqual(sync.current_version(), sync._start_version + 2)

    def test_throttle_scales_with_build_time(self):
        calls = 0
        real_build = build.build_data

        def slow_build(home):
            nonlocal calls
            calls += 1
            self.clock.advance(4.0)
            return real_build(home)

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        log = self.home / ".claude/projects/p/aaa.jsonl"
        with mock.patch.object(build, "build_data", slow_build):
            sync._tick()
            self.assertEqual(calls, 1)
            _append_user_turn(log, "2026-12-11T04:05:00Z", "Turn 3")

            self.clock.advance(11.9)
            sync._tick()
            self.assertEqual(calls, 1)

            self.clock.advance(0.1)
            sync._tick()
            self.assertEqual(calls, 2)

    def test_invalidate_bypasses_throttle(self):
        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        sync._tick()
        v1 = sync.current_version()
        store.update(self.home, lambda st: st["projects"].append("Extra"))
        sync.invalidate()
        sync._tick()
        self.assertEqual(sync.current_version(), v1 + 1)

    def test_invalidate_marks_dirty_and_reads_rebuild_synchronously(self):
        calls = 0
        real_build = build.build_data

        def counted(home):
            nonlocal calls
            calls += 1
            return real_build(home)

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        with mock.patch.object(build, "build_data", counted):
            v1, _ = sync.current()
            self.assertEqual((calls, v1), (1, sync._start_version + 1))

            store.update(self.home, lambda st: st["projects"].append("SyncProj"))
            sync.invalidate()
            # invalidate only marks dirty, no build yet
            self.assertEqual(calls, 1)

            v2 = sync.current_version()
            self.assertEqual((calls, v2), (2, sync._start_version + 2))
            v2_again, data = sync.current()
            self.assertEqual((calls, v2_again), (2, sync._start_version + 2))
            self.assertIn("SyncProj", data["projects"])

            store.update(self.home, lambda st: st["choices"].__setitem__("aaa", "SyncProj"))
            sync.invalidate()
            ch = sync.changed_since(v2)
            self.assertEqual((calls, ch["version"], ch["changed"]), (3, sync._start_version + 3, ["aaa"]))

    def test_version_does_not_bump_when_data_unchanged(self):
        calls = 0
        real_build = build.build_data

        def counted(home):
            nonlocal calls
            calls += 1
            return real_build(home)

        sync = watch.SyncState(self.home, min_interval=5.0, refresh_every=30.0, clock=self.clock)
        with mock.patch.object(build, "build_data", counted):
            sync._tick()
            v1 = sync.current_version()
            sync.invalidate()
            sync._tick()
            self.assertEqual(calls, 2)
            self.assertEqual(sync.current_version(), v1)

    def test_forced_refresh_every_picks_up_deleted_document(self):
        sync = watch.SyncState(self.home, min_interval=5.0, refresh_every=30.0, clock=self.clock)
        sync._tick()
        v1 = sync.current_version()

        # deleting a document does not touch any watched signature file
        sig_before = watch.signature(self.home)
        (self.home / "Work/CCodex/plan.md").unlink()
        self.assertEqual(watch.signature(self.home), sig_before)

        self.clock.advance(29.0)
        sync._tick()
        self.assertEqual(sync.current_version(), v1)

        self.clock.advance(1.0)
        sync._tick()
        self.assertEqual(sync.current_version(), v1 + 1)
        ch = sync.changed_since(v1)
        self.assertEqual(ch["changed"], ["aaa"])
        s = next(x for x in sync.current()[1]["sessions"] if x["id"] == "aaa")
        self.assertEqual(s["files"][0]["old"], "đã xoá")

    def test_changed_since_lists_only_changed_sessions(self):
        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        sync._tick()
        v1 = sync.current_version()

        _append_user_turn(self.home / ".claude/projects/p/aaa.jsonl", "2026-12-11T04:05:00Z", "Updated")
        self.clock.advance(10.0)
        sync._tick()
        ch = sync.changed_since(v1)
        self.assertEqual(ch["changed"], ["aaa"])
        self.assertEqual(ch["removed"], [])

        v2 = ch["version"]
        (self.home / ".claude/projects/p/bbb.jsonl").unlink()
        self.clock.advance(10.0)
        sync._tick()
        ch2 = sync.changed_since(v2)
        self.assertEqual(ch2["changed"], [])
        self.assertEqual(ch2["removed"], ["bbb"])

    def test_duplicate_session_ids_and_disjoint_events(self):
        src = self.home / ".claude/projects/p/aaa.jsonl"
        dup = self.home / ".claude/projects/q/aaa.jsonl"
        dup.parent.mkdir(parents=True, exist_ok=True)
        dup.write_bytes(src.read_bytes())

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        sync._tick()
        v1 = sync.current_version()

        # modifying one copy marks aaa changed
        _append_user_turn(dup, "2026-12-11T04:05:00Z", "Copy edit")
        self.clock.advance(10.0)
        sync._tick()
        ch1 = sync.changed_since(v1)
        self.assertEqual(ch1["changed"], ["aaa"])
        self.assertEqual(ch1["removed"], [])

        # removing one of two copies is a change, not a removal
        dup.unlink()
        self.clock.advance(10.0)
        sync._tick()
        ch2 = sync.changed_since(ch1["version"])
        self.assertEqual(ch2["changed"], ["aaa"])
        self.assertEqual(ch2["removed"], [])

        # removing the last copy moves aaa to removed only, disjoint from changed
        saved_bytes = src.read_bytes()
        src.unlink()
        self.clock.advance(10.0)
        sync._tick()
        ch3 = sync.changed_since(v1)
        self.assertIn("aaa", ch3["removed"])
        self.assertNotIn("aaa", ch3["changed"])

        # recreating aaa moves it back to changed only, disjoint from removed
        src.write_bytes(saved_bytes)
        self.clock.advance(10.0)
        sync._tick()
        ch4 = sync.changed_since(v1)
        self.assertIn("aaa", ch4["changed"])
        self.assertNotIn("aaa", ch4["removed"])

    def test_failed_source_carries_over_missing_sessions(self):
        # add a second agy session unique to antigravity so partial agy failure can be tested
        agy_ide_db = self.home / ".gemini/antigravity/conversation_summaries.db"
        with sqlite3.connect(agy_ide_db) as con:
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("agy-ide-only", "IDE task", "IDE preview", "[]", "2026-12-11T03:30:00Z", 0, ""),
            )

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        sync._tick()
        v1 = sync.current_version()

        # break Codex and one agy database
        (self.home / ".codex/state_5.sqlite").write_bytes(b"corrupt")
        agy_ide_db.write_bytes(b"corrupt")
        self.clock.advance(10.0)
        sync._tick()

        _, data = sync.current()
        ids = [s["id"] for s in data["sessions"]]
        self.assertIn("codex-main", ids)
        self.assertIn("agy-ide-only", ids)
        self.assertEqual(ids.count("agy-1"), 1)
        self.assertTrue(any(w.startswith("Codex:") for w in data["warnings"]))
        self.assertTrue(any(w.startswith("agy (") for w in data["warnings"]))
        ch = sync.changed_since(v1)
        self.assertEqual(ch["removed"], [])

    def test_tick_survives_build_error(self):
        real_build = build.build_data
        attempts = 0

        def fail_once(home):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("boom")
            return real_build(home)

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        with mock.patch.object(build, "build_data", fail_once):
            sync._tick()
            _append_user_turn(self.home / ".claude/projects/p/aaa.jsonl", "2026-12-11T04:05:00Z", "After err")
            self.clock.advance(5.0)
            sync._tick()

        v, data = sync.current()
        self.assertEqual(v, sync._start_version + 1)
        self.assertTrue(any("boom" in w for w in data["warnings"]))

    def test_tick_survives_signature_error(self):
        real_sig = watch.signature
        attempts = 0

        def fail_once(home):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OSError("sig failed")
            return real_sig(home)

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        with mock.patch.object(watch, "signature", fail_once):
            sync._tick()
            sync._tick()

        v, data = sync.current()
        self.assertEqual(v, sync._start_version + 1)
        self.assertTrue(any("sig failed" in w for w in data["warnings"]))

    def test_choice_change_applies_without_log_read(self):
        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        sync._tick()
        store.update(self.home, lambda st: st["choices"].__setitem__("aaa", "Presale"))
        sync.invalidate()

        feed_calls = 0
        real_feed = claude_log.ClaudeLog.feed

        def counted_feed(log_self, line):
            nonlocal feed_calls
            feed_calls += 1
            return real_feed(log_self, line)

        with mock.patch.object(claude_log.ClaudeLog, "feed", counted_feed):
            sync._tick()

        self.assertEqual(feed_calls, 0)
        s = next(x for x in sync.current()[1]["sessions"] if x["id"] == "aaa")
        self.assertEqual(s["project"], "Presale")

    def test_edit_during_build_triggers_next_tick(self):
        real_build = build.build_data
        log = self.home / ".claude/projects/p/aaa.jsonl"
        calls = 0

        def build_with_concurrent_edit(home):
            nonlocal calls
            calls += 1
            res = real_build(home)
            if calls == 1:
                _append_user_turn(log, "2026-12-11T04:08:00Z", "Mid-build edit")
            return res

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        with mock.patch.object(build, "build_data", build_with_concurrent_edit):
            sync._tick()
            self.assertEqual(calls, 1)
            self.clock.advance(6.0)
            sync._tick()
            self.assertEqual(calls, 2)
        s = next(x for x in sync.current()[1]["sessions"] if x["id"] == "aaa")
        self.assertEqual(s["last"], "Mid-build edit")

    def test_permanently_failing_build_is_throttled_across_ticks(self):
        calls = 0

        def always_fail(home):
            nonlocal calls
            calls += 1
            raise RuntimeError("always broken")

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        with mock.patch.object(build, "build_data", always_fail):
            for _ in range(5):
                sync._tick()
                self.clock.advance(2.0)

        self.assertLessEqual(calls, 2)

    def test_failing_build_throttles_dirty_and_scales_with_duration(self):
        calls = 0

        def slow_fail(home):
            nonlocal calls
            calls += 1
            self.clock.advance(4.0)
            raise RuntimeError("slow fail")

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        sync._tick()
        v1, d1 = sync.current()
        sync.invalidate()

        with mock.patch.object(build, "build_data", slow_fail):
            # Request path catches error and returns last good data
            v_err, d_err = sync.current()
            self.assertEqual((calls, v_err, d_err), (1, v1, d1))
            self.assertEqual(sync.current_version(), v1)

            # Still dirty, but 3x duration (12s) backoff blocks immediate retries
            sync.invalidate()
            self.clock.advance(11.9)
            sync._tick()
            self.assertEqual(calls, 1)

            self.clock.advance(0.1)
            sync._tick()
            self.assertEqual(calls, 2)

        # Next successful build after backoff includes the saved failure warning
        self.clock.advance(12.0)
        v2, d2 = sync.current()
        self.assertEqual(v2, v1 + 1)
        self.assertTrue(any("slow fail" in w for w in d2["warnings"]))

    def test_invalidate_during_build_triggers_rebuild_on_current(self):
        real_build = build.build_data
        calls = 0

        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)

        def build_with_mid_invalidate(home):
            nonlocal calls
            calls += 1
            res = real_build(home)
            if calls == 1:
                store.update(home, lambda st: st["projects"].append("MidBuildProj"))
                sync.invalidate()
            return res

        with mock.patch.object(build, "build_data", build_with_mid_invalidate):
            v1, d1 = sync.current()
            self.assertEqual(calls, 1)
            self.assertNotIn("MidBuildProj", d1["projects"])

            v2, d2 = sync.current()
            self.assertEqual((calls, v2), (2, v1 + 1))
            self.assertIn("MidBuildProj", d2["projects"])

    def test_changed_since_reset_flag(self):
        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)
        sync._tick()
        v1 = sync.current_version()

        same = sync.changed_since(v1)
        self.assertFalse(same["reset"])
        older = sync.changed_since(sync._start_version)
        self.assertFalse(older["reset"])

        future = sync.changed_since(v1 + 1)
        self.assertEqual(future, {"version": v1, "changed": [], "removed": [], "reset": True})

    def test_stop_clears_thread_only_when_ended(self):
        sync = watch.SyncState(self.home, min_interval=5.0, clock=self.clock)

        class StubThread:
            def __init__(self, alive: bool):
                self.alive = alive
                self.joined = False

            def join(self, timeout=None):
                self.joined = True

            def is_alive(self):
                return self.alive

        stuck = StubThread(alive=True)
        sync._thread = stuck
        sync.stop()
        self.assertTrue(stuck.joined)
        self.assertIs(sync._thread, stuck)

        stuck.alive = False
        sync.stop()
        self.assertIsNone(sync._thread)


if __name__ == "__main__":
    unittest.main()
