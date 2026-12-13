import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import build
import listing
import scan
import server
import watch
from claude_log import ClaudeLog
from tests.fake_home import make_home
from tests.test_watch import FakeClock, _append_user_turn


class FinalFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = make_home(Path(self.tmp.name))
        self.log = self.home / ".claude/projects/p/aaa.jsonl"

    def test_cache_version_bump_replays_every_line_without_restoring(self):
        expected = scan.parse_claude_incremental(self.log, self.home)
        lines = self.log.read_text().splitlines(keepends=True)
        fed = []
        real_feed = ClaudeLog.feed

        def feed(log, line):
            fed.append(line)
            return real_feed(log, line)

        with mock.patch.object(scan, "CACHE_VERSION", scan.CACHE_VERSION + 1), \
                mock.patch.object(ClaudeLog, "from_state", wraps=ClaudeLog.from_state) as restore, \
                mock.patch.object(ClaudeLog, "feed", feed):
            self.assertEqual(scan.parse_claude_incremental(self.log, self.home), expected)
        restore.assert_not_called()
        self.assertEqual(fed, lines)

    def test_huge_cursor_returns_first_page(self):
        data = {"sessions": [{"id": "aaa"}]}
        self.assertEqual(listing._parse_offset("9" * 5000), 0)
        self.assertEqual(listing.list_sessions(data, cursor="9" * 5000),
                         listing.list_sessions(data))

    def test_unchanged_cache_is_untouched_but_changed_log_updates_it(self):
        cache = Path(self.tmp.name) / "cache.json"
        scan.scan_all(self.home, cache)
        os.utime(cache, ns=(1_000_000_000, 1_000_000_000))
        before = cache.stat()
        content = cache.read_bytes()
        scan.scan_all(self.home, cache)
        self.assertEqual((cache.stat().st_mtime_ns, cache.stat().st_ino),
                         (before.st_mtime_ns, before.st_ino))
        self.assertEqual(cache.read_bytes(), content)
        _append_user_turn(self.log, "2026-12-11T06:00:00Z", "cache changed")
        scan.scan_all(self.home, cache)
        self.assertNotEqual(cache.read_bytes(), content)
        self.assertEqual(json.loads(cache.read_text())[str(self.log)][-1]["last"], "cache changed")

    def test_versions_start_at_wall_clock_and_reset_outside_lifetime(self):
        start = 1_800_000_000_000
        clock = FakeClock(100)
        with mock.patch.object(watch.time, "time_ns", return_value=start * 1_000_000):
            first = watch.SyncState(self.home, clock=clock)
        self.assertEqual(first.current_version(), start + 1)
        for since in (start - 1, start + 2):
            with self.subTest(since=since):
                self.assertEqual(first.changed_since(since), {
                    "version": start + 1, "changed": [], "removed": [], "reset": True})
        self.assertFalse(first.changed_since(start)["reset"])
        self.assertIn("aaa", first.changed_since(start)["changed"])
        with mock.patch.object(watch.time, "time_ns", return_value=(start + 10) * 1_000_000):
            second = watch.SyncState(self.home, clock=clock)
        self.assertGreater(second.current_version(), first.current_version())
        self.assertTrue(second.changed_since(first.current_version())["reset"])

    def test_version_endpoint_reports_failure_and_recovery(self):
        clock = FakeClock(100)
        sync = watch.SyncState(self.home, clock=clock)
        state = SimpleNamespace(sync=sync, token="test-token", server_address=("127.0.0.1", 1234))

        def get_version():
            handler = server._Handler.__new__(server._Handler)
            handler.server = state
            handler.path = "/api/version"
            handler.headers = {"Host": "127.0.0.1:1234", "X-Hub-Token": "test-token"}
            handler.request_version = "HTTP/1.1"
            handler.requestline = "GET /api/version HTTP/1.1"
            handler.wfile = io.BytesIO()
            handler.do_GET()
            head, body = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
            self.assertIn(b"200 OK", head)
            return json.loads(body)

        healthy = get_version()
        self.assertEqual(healthy, {"version": sync.current_version(), "stale": False})
        sync.invalidate()
        with mock.patch.object(build, "build_data", side_effect=RuntimeError("broken build")):
            self.assertEqual(get_version(), {**healthy, "stale": True})
            self.assertEqual(get_version(), {**healthy, "stale": True})
        clock.advance(5)
        recovered = get_version()
        self.assertFalse(recovered["stale"])
        self.assertGreater(recovered["version"], healthy["version"])

    def test_unreadable_log_warns_and_keeps_healthy_and_previous_sessions(self):
        previous = build.build_data(self.home)
        real_open = Path.open

        def denied(path, *args, **kwargs):
            if path == self.log:
                raise PermissionError("unreadable log")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", denied):
            sessions, warnings = scan.scan_all(self.home)
            self.assertEqual({s["id"] for s in sessions if s["tool"] == "Claude"}, {"bbb", "ccc"})
            self.assertTrue(any(w.startswith("Claude: ") and str(self.log) in w for w in warnings))
            current = build.build_data(self.home)
        carried = watch._carry_over_failed(current, previous)
        self.assertIn("aaa", {s["id"] for s in carried["sessions"]})
        self.assertIn("bbb", {s["id"] for s in carried["sessions"]})

    def test_directory_log_keeps_two_argument_scan_claude_working(self):
        bad = self.log.with_name("x.jsonl")
        bad.mkdir()
        self.assertEqual({s["id"] for s in scan.scan_claude(self.home, {})}, {"aaa", "bbb", "ccc"})
        sessions, warnings = scan.scan_all(self.home)
        self.assertIn("aaa", {s["id"] for s in sessions})
        self.assertTrue(any(w.startswith("Claude: ") and str(bad) in w for w in warnings))
