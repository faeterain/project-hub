import hashlib
import json
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import scan
import store
from claude_log import ClaudeLog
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
        cache[key][4]["title"] = "từ cache"
        self.assertEqual(next(s for s in scan.scan_claude(self.home, cache) if s["id"] == "aaa")["title"], "từ cache")
        with open(key, "a", encoding="utf-8") as f:
            f.write("\n")
        self.assertEqual(next(s for s in scan.scan_claude(self.home, cache) if s["id"] == "aaa")["title"], "Tên tự đặt")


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


class IncrementalScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = make_home(Path(self.tmp.name))
        self.path = self.home / ".claude/projects/p/aaa.jsonl"
        digest = hashlib.sha1(str(self.path).encode()).hexdigest()[:8]
        self.state_path = store.data_dir(self.home) / "logstate" / f"aaa-{digest}.json"
        self.cache = {}

    def row(self):
        return next(s for s in scan.scan_claude(self.home, self.cache) if s["id"] == "aaa")

    def state(self):
        return json.loads(self.state_path.read_text())

    def append(self, data=None):
        if data is None:
            data = json.dumps({"type": "user", "message": {"content": "one more"}}).encode() + b"\n"
        with self.path.open("ab") as f:
            f.write(data)

    def assert_full(self):
        self.assertEqual(self.row(), scan._parse_claude_main(self.path, self.home))

    def test_append_reads_only_new_lines(self):
        self.row()
        calls = []
        feed = ClaudeLog.feed

        def count(log, line):
            calls.append(line)
            return feed(log, line)

        self.append()
        with mock.patch.object(ClaudeLog, "feed", count):
            result = self.row()
        self.assertEqual(len(calls), 1)
        self.assertEqual(result, scan._parse_claude_main(self.path, self.home))

    def test_incremental_reads_stream_with_snapshot_bounds(self):
        self.row()
        self.append((b'{"type":"user","message":{"content":"more"}}\n' * 400) + b'partial')
        remaining = self.path.stat().st_size - self.state()["offset"]
        real_open = Path.open
        reads, lines = [], []

        class Stream:
            def __init__(self, file):
                self.file = file

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return self.file.__exit__(*args)

            def __getattr__(self, name):
                return getattr(self.file, name)

            def read(self, size=-1):
                reads.append(size)
                return self.file.read(size)

            def readline(self, size=-1):
                lines.append(size)
                return self.file.readline(size)

        def tracked_open(path, *args, **kwargs):
            file = real_open(path, *args, **kwargs)
            return Stream(file) if path == self.path and args == ("rb",) else file

        with mock.patch.object(Path, "open", tracked_open):
            result = self.row()
        self.assertTrue(all(0 <= size <= 4096 for size in reads), reads)
        self.assertEqual(len(lines), 401)
        self.assertEqual(lines[0], remaining)
        self.assertTrue(all(0 < size <= remaining for size in lines))
        self.assertEqual(self.state()["offset"], self.path.stat().st_size - len(b'partial'))
        self.assertEqual(result, scan._parse_claude_main(self.path, self.home))

    def test_partial_last_line_waits(self):
        before = self.row()
        offset = self.path.stat().st_size
        self.append(b'{"type":"user","mess')
        self.assertEqual(self.row()["turns"], before["turns"])
        self.assertEqual(self.state()["offset"], offset)
        self.append(b'age":{"content":"finished"}}\n')
        self.assertEqual(self.row()["turns"], before["turns"] + 1)
        self.assert_full()

    def test_truncated_log_is_reparsed(self):
        self.row()
        lines = self.path.read_bytes().splitlines(keepends=True)
        self.path.write_bytes(b"".join(lines[:2]))
        self.assert_full()

    def test_replaced_inode_is_reparsed(self):
        self.path.write_bytes(b" " * 5000 + b"\n" + self.path.read_bytes() + b" " * 5000 + b"\n")
        self.row()
        old = self.path.stat()
        replacement = self.path.with_suffix(".tmp")
        replacement.write_bytes(self.path.read_bytes().replace(b'"input_tokens": 100', b'"input_tokens": 200'))
        self.assertEqual(replacement.stat().st_size, old.st_size)
        os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(replacement, self.path)
        self.assertNotEqual(self.path.stat().st_ino, old.st_ino)
        self.assert_full()

    def test_saved_path_mismatch_is_reparsed(self):
        self.path.write_bytes(b" " * 5000 + b"\n" + self.path.read_bytes() + b" " * 5000 + b"\n")
        self.row()
        old = self.path.stat()
        saved = self.state()
        other = self.path.with_name("other.jsonl")
        other.write_bytes(self.path.read_bytes())
        saved["path"] = str(other)
        self.state_path.write_text(json.dumps(saved))
        self.path.write_bytes(self.path.read_bytes().replace(b'"input_tokens": 100', b'"input_tokens": 200'))
        os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(self.path.stat().st_size, old.st_size)
        self.assertEqual(self.path.stat().st_ino, old.st_ino)
        self.assert_full()

    def test_same_inode_rewrite_is_reparsed(self):
        self.row()
        old = self.path.stat()
        data = self.path.read_bytes()
        with self.path.open("r+b") as f:
            f.write(data[:100].replace(b'"user"', b'"meta"'))
        self.assertEqual(self.path.stat().st_ino, old.st_ino)
        self.assertEqual(self.path.stat().st_size, old.st_size)
        self.assert_full()

    def test_rewrite_past_4096_is_reparsed(self):
        self.append(b" " * 9000 + b"\n")
        self.append()
        self.row()
        data = self.path.read_bytes()
        at = data.rindex(b"one more")
        self.assertGreater(at, 4096)
        with self.path.open("r+b") as f:
            f.seek(at)
            f.write(b"two more")
        self.append()
        self.assert_full()

    def test_bad_state_files_are_ignored(self):
        self.row()
        saved = self.state()
        bad = ["not json", "[]"]
        for key, value in [("v", -1), ("path", "wrong"), ("offset", -1),
                           ("offset", "x"), ("state", []), ("state", {}),
                           ("state", {**saved["state"], "tokens": []})]:
            bad.append(json.dumps({**saved, key: value}))
        for text in bad:
            with self.subTest(text=text[:80]):
                self.state_path.write_text(text)
                self.cache.clear()
                self.assert_full()

    def test_failed_state_write_loses_nothing(self):
        real_replace = os.replace
        failed = []

        def fail_once(src, dst):
            if not failed:
                failed.append(True)
                raise OSError("write failed")
            return real_replace(src, dst)

        with mock.patch.object(scan.os, "replace", side_effect=fail_once):
            self.assert_full()
        self.cache.clear()
        self.assert_full()
        self.assertEqual(self.row()["turns"], 2)
        self.assertEqual(list(self.state_path.parent.glob("*.tmp")), [])

    def test_state_removed_when_log_deleted(self):
        self.row()
        self.assertTrue(self.state_path.exists())
        self.path.unlink()
        scan.scan_claude(self.home, self.cache)
        self.assertFalse(self.state_path.exists())

    def test_empty_scan_keeps_existing_log_state(self):
        self.row()
        real_glob = Path.glob
        projects = self.home / ".claude/projects"

        def empty_projects(path, pattern):
            return iter(()) if path == projects else real_glob(path, pattern)

        with mock.patch.object(Path, "glob", empty_projects):
            self.assertEqual(scan.scan_claude(self.home, {}), [])
        self.assertTrue(self.state_path.exists())

    def test_unreadable_projects_keeps_log_state(self):
        self.row()
        projects = self.home / ".claude/projects"
        mode = projects.stat().st_mode
        projects.chmod(0)
        try:
            self.assertEqual(scan.scan_claude(self.home, {}), [])
            self.assertTrue(self.state_path.exists())
        finally:
            projects.chmod(mode)

    def test_state_stat_permission_error_keeps_state(self):
        self.row()
        real_stat = Path.stat

        def denied(path, *args, **kwargs):
            if path == self.path:
                raise PermissionError("unreadable log")
            return real_stat(path, *args, **kwargs)

        real_glob = Path.glob
        projects = self.home / ".claude/projects"
        with mock.patch.object(Path, "stat", denied), mock.patch.object(
            Path, "glob", lambda path, pattern: iter(()) if path == projects else real_glob(path, pattern)
        ):
            self.assertEqual(scan.scan_claude(self.home, {}), [])
        self.assertTrue(self.state_path.exists())

    def test_projects_glob_permission_error_keeps_state(self):
        self.row()
        real_glob = Path.glob
        projects = self.home / ".claude/projects"

        def denied(path, pattern):
            if path == projects:
                raise PermissionError("unreadable projects")
            return real_glob(path, pattern)

        with mock.patch.object(Path, "glob", denied):
            self.assertEqual(scan.scan_claude(self.home, {}), [])
        self.assertTrue(self.state_path.exists())

    def test_stale_temp_states_are_removed(self):
        self.row()
        stale = self.state_path.parent / ".logstate-old.tmp"
        recent = self.state_path.parent / ".logstate-new.tmp"
        unrelated = self.state_path.parent / "other.tmp"
        for path in (stale, recent, unrelated):
            path.touch()
        old = time.time() - 3601
        for path in (stale, unrelated):
            os.utime(path, (old, old))
        scan.scan_claude(self.home, {})
        self.assertFalse(stale.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(unrelated.exists())

    def test_vanished_log_does_not_hide_other_sessions(self):
        for operation in ("stat", "open"):
            with self.subTest(operation=operation):
                real = getattr(Path, operation)

                def vanished(path, *args, **kwargs):
                    if path == self.path:
                        raise FileNotFoundError(str(path))
                    return real(path, *args, **kwargs)

                with mock.patch.object(Path, operation, vanished):
                    sessions = scan.scan_claude(self.home, {})
                self.assertEqual({s["id"] for s in sessions}, {"bbb", "ccc"})

    def test_saved_state_version_and_fingerprints(self):
        self.row()
        saved = self.state()
        st = self.path.stat()
        self.assertEqual(scan.LOG_STATE_VERSION, 1)
        self.assertEqual(saved["v"], scan.LOG_STATE_VERSION)
        self.assertEqual((saved["size"], saved["mtime_ns"]), (st.st_size, st.st_mtime_ns))
        data = self.path.read_bytes()[:saved["offset"]]
        self.assertEqual(saved["head"], hashlib.sha1(data[:4096]).hexdigest())
        self.assertEqual(saved["tail"], hashlib.sha1(data[-4096:]).hexdigest())
        saved["v"] += 1
        self.state_path.write_text(json.dumps(saved))
        with mock.patch.object(ClaudeLog, "from_state", wraps=ClaudeLog.from_state) as restore:
            self.assertEqual(scan.parse_claude_incremental(self.path, self.home), scan._parse_claude_main(self.path, self.home))
        restore.assert_not_called()

    def test_same_size_middle_rewrite_uses_mtime(self):
        self.append(b" " * 9000 + b"\n")
        self.row()
        self.append(b"\n")
        with mock.patch.object(ClaudeLog, "from_state", wraps=ClaudeLog.from_state) as restore:
            self.row()
        restore.assert_called_once()
        old = self.path.stat()
        with self.path.open("r+b") as f:
            f.seek(4500)
            f.write(b"x")
        os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns + 1_000_000_000))
        with mock.patch.object(ClaudeLog, "from_state", wraps=ClaudeLog.from_state) as restore:
            self.assert_full()
        restore.assert_not_called()

    def test_duplicate_stems_have_separate_states(self):
        other = self.path.parent.parent / "q" / self.path.name
        other.parent.mkdir()
        other.write_bytes(self.path.read_bytes())
        scan.scan_claude(self.home, {})
        self.assertEqual(len(list(self.state_path.parent.glob("aaa-*.json"))), 2)

    def test_memo_uses_nanosecond_stat_fields(self):
        self.row()
        st = self.path.stat()
        self.assertEqual(self.cache[str(self.path)][:4], [st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino])
        with mock.patch.object(scan, "parse_claude_incremental", side_effect=AssertionError("cache missed")):
            self.row()

    def test_failed_append_state_write_replays_once(self):
        before = self.row()
        old_state = self.state()
        self.append()
        with mock.patch.object(scan.os, "replace", side_effect=OSError("write failed")):
            self.assertEqual(self.row()["turns"], before["turns"] + 1)
        self.assertEqual(self.state(), old_state)
        self.cache.clear()
        self.assert_full()
        self.assertEqual(self.row()["turns"], before["turns"] + 1)


class SnapshotIncremental(unittest.TestCase):
    def test_dump_incremental_uses_explicit_state_directory(self):
        from tests import snapshot_real
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = make_home(root)
            projects = home / ".claude/projects"
            state_dir = root / "isolated-state"
            full, first, second = (root / name for name in ("full.json", "first.json", "second.json"))
            with mock.patch.object(Path, "home", return_value=home), mock.patch("builtins.print"):
                snapshot_real.dump(full, projects)
                for out in (first, second):
                    argv = ["snapshot_real", "dump", str(out), "--projects", str(projects),
                            "--incremental", "--state-dir", str(state_dir)]
                    with mock.patch("sys.argv", argv):
                        self.assertEqual(snapshot_real.main(), 0)
            self.assertEqual(first.read_text(), full.read_text())
            self.assertEqual(second.read_text(), full.read_text())
            self.assertEqual(len(list((state_dir / "logstate").glob("*.json"))), 3)
            self.assertFalse(store.data_dir(home).exists())


class RunningDetection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = make_home(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_claude_running_requires_recent_in_turn(self):
        now = time.time()
        live_iso = datetime.fromtimestamp(now - 30, timezone.utc).isoformat()
        live = self.home / ".claude/projects/p/live.jsonl"
        live.write_text(
            "\n".join([
                json.dumps({"type": "user", "timestamp": live_iso, "cwd": str(self.home / "Work/CCodex"), "message": {"content": "Đang chạy"}}),
                json.dumps({"type": "assistant", "timestamp": live_iso, "message": {"id": "m_live", "model": "claude-sonnet-4-6", "stop_reason": "tool_use", "usage": {"input_tokens": 5, "output_tokens": 2}, "content": []}}),
            ]) + "\n",
            encoding="utf-8",
        )
        os.utime(live, (now, now))
        cache = {}
        rows = {s["id"]: s for s in scan.scan_claude(self.home, cache)}
        self.assertTrue(rows["live"]["running"])
        # Fixture aaa ends in 2026-12-11 (past TTL), so running is False
        self.assertFalse(rows["aaa"]["running"])

        # After end_turn + stop_hook_summary, running flips to False
        with live.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": live_iso, "message": {"id": "m_done", "stop_reason": "end_turn", "content": [{"type": "text", "text": "xong"}]}}) + "\n")
            f.write(json.dumps({"type": "system", "subtype": "stop_hook_summary", "timestamp": live_iso}) + "\n")
        rows_after = {s["id"]: s for s in scan.scan_claude(self.home, cache)}
        self.assertFalse(rows_after["live"]["running"])

    def test_codex_rollout_running_and_large_task_complete(self):
        now = int(time.time())
        rollout_live = self.home / ".codex/sessions/2026/12/14/rollout-live.jsonl"
        rollout_done = self.home / ".codex/sessions/2026/12/14/rollout-done.jsonl"
        rollout_live.parent.mkdir(parents=True, exist_ok=True)
        rollout_live.write_text(
            "\n".join([
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "response_item", "payload": {"type": "message"}}),
            ]) + "\n",
            encoding="utf-8",
        )
        # > 20KB task_complete line must still be detected as complete
        rollout_done.write_text(
            "\n".join([
                json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "x" * 24_000}}),
            ]) + "\n",
            encoding="utf-8",
        )
        db = self.home / ".codex/state_5.sqlite"
        with sqlite3.connect(db) as con:
            con.execute("ALTER TABLE threads ADD COLUMN rollout_path TEXT")
            con.execute(
                "INSERT INTO threads (id, name, title, first_user_message, cwd, updated_at, tokens_used, source, originator, model, rollout_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("codex-live", "", "Codex live", "go", str(self.home / "Work/CCodex"), now, 100, "cli", "codex_cli", "gpt-5", str(rollout_live)),
            )
            con.execute(
                "INSERT INTO threads (id, name, title, first_user_message, cwd, updated_at, tokens_used, source, originator, model, rollout_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("codex-done", "", "Codex done", "done", str(self.home / "Work/CCodex"), now, 100, "cli", "codex_cli", "gpt-5", str(rollout_done)),
            )
        rows = {s["id"]: s for s in scan.scan_codex(self.home)}
        self.assertTrue(rows["codex-live"]["running"])
        self.assertFalse(rows["codex-done"]["running"])
        self.assertFalse(rows["codex-main"]["running"])

    def test_agy_status_columns(self):
        db = self.home / ".gemini/antigravity/conversation_summaries.db"
        with sqlite3.connect(db) as con:
            con.execute("ALTER TABLE conversation_summaries ADD COLUMN status TEXT")
            con.execute("ALTER TABLE conversation_summaries ADD COLUMN not_fully_idle INTEGER DEFAULT 0")
            con.execute("ALTER TABLE conversation_summaries ADD COLUMN killed INTEGER DEFAULT 0")
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("agy-live", "Running task", "Working", json.dumps([f"file://{self.home / 'Work/CCodex'}"]), "2026-12-14T06:00:00Z", 0, "", "CASCADE_RUN_STATUS_RUNNING", 1, 0),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("agy-killed", "Killed task", "Stopped", json.dumps([f"file://{self.home / 'Work/CCodex'}"]), "2026-12-14T06:00:00Z", 0, "", "CASCADE_RUN_STATUS_RUNNING", 1, 1),
            )
        rows = {s["id"]: s for s in scan.scan_agy(self.home)}
        self.assertTrue(rows["agy-live"]["running"])
        self.assertFalse(rows["agy-killed"]["running"])
        self.assertFalse(rows["agy-1"]["running"])


if __name__ == "__main__":
    unittest.main()
