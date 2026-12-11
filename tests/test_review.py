import json
import sqlite3
import io
from types import SimpleNamespace
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import apply
import build
import hub
import server
import scan
import store
from tests.fake_home import make_home


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = make_home(Path(self.tmp.name), with_ide=True)

    def test_secrets_masked_in_title_last_and_urls(self):
        raw, _ = build.scan.scan_all(self.home)
        s = next(s for s in raw if s['id'] == 'aaa')
        s['title'] = 'sk-abcdefghijklmnop ghp_abcdefghijklmnop'
        s['last'] = 'Bearer abcdefghijklmnop AKIA1234567890ABCDEF eyJabcdefgh.abcdefgh.abcdefgh'
        s['urls'] = [{'url': 'https://host.test/sk-abcdefghijklmnop?value=ghp_abcdefghijklmnop', 'at': ''}]
        with patch.object(build.scan, 'scan_all', return_value=([s], [])):
            result = json.dumps(build.build_data(self.home))
        for secret in ('sk-abcdefghijklmnop', 'ghp_abcdefghijklmnop', 'abcdefghijklmnop', 'AKIA1234567890ABCDEF', 'eyJabcdefgh.abcdefgh.abcdefgh'):
            self.assertNotIn(secret, result)

    def test_stop_does_not_signal_stale_pid(self):
        p = store.data_dir(self.home) / 'server.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'pid': 1234, 'port': 8765}))
        with patch.object(hub.os, 'kill') as kill:
            hub._cmd_stop(self.home)
        kill.assert_not_called()

    def test_pending_move_changed_during_apply_is_preserved(self):
        store.update(self.home, lambda s: s['moves'].update(aaa='first'))
        original = apply._pick_workspace_key
        def concurrent(state, sid, log):
            store.update(self.home, lambda s: s['moves'].update(aaa='second'))
            return original(state, sid, log)
        with patch.object(apply, '_pick_workspace_key', side_effect=concurrent):
            apply.apply_pending(self.home, running=False)
        self.assertEqual(store.load(self.home)['moves'].get('aaa'), 'second')

    def test_backups_do_not_overwrite_within_one_second(self):
        store.update(self.home, lambda s: s['moves'].update(aaa='first'))
        first = apply.apply_pending(self.home, running=False)['backup']
        store.update(self.home, lambda s: s['moves'].update(aaa='second'))
        second = apply.apply_pending(self.home, running=False)['backup']
        self.assertNotEqual(first, second)
        self.assertTrue(Path(first).exists())

    def test_log_lookup_does_not_accept_glob(self):
        self.assertIsNone(apply._find_claude_log(self.home, '*'))

    def test_backup_contains_committed_wal_data(self):
        db = build.state_db_path(self.home)
        con = sqlite3.connect(db)
        self.addCleanup(con.close)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("UPDATE ItemTable SET value=? WHERE key='other.extension'", ('wal-value',))
        con.commit()
        store.update(self.home, lambda s: s['moves'].update(aaa='first'))
        backup = apply.apply_pending(self.home, running=False)['backup']
        with sqlite3.connect(backup) as saved:
            value = saved.execute("SELECT value FROM ItemTable WHERE key='other.extension'").fetchone()[0]
        self.assertEqual(value, 'wal-value')

    def test_successful_rename_cleared_when_group_update_fails(self):
        store.update(self.home, lambda s: (s['moves'].update(aaa='first'), s['renames'].update(aaa='new')))
        with patch.object(apply, '_pick_workspace_key', side_effect=RuntimeError('failure')):
            with self.assertRaises(RuntimeError):
                apply.apply_pending(self.home, running=False)
        self.assertNotIn('aaa', store.load(self.home)['renames'])
        self.assertIn('aaa', store.load(self.home)['moves'])

    def test_unterminated_valid_json_record_is_not_scanned(self):
        log = self.home / '.claude/projects/p/aaa.jsonl'
        with log.open('a') as f:
            f.write(json.dumps({'type': 'custom-title', 'customTitle': 'unfinished'}))
        result = next(s for s in scan.scan_claude(self.home, {}) if s['id'] == 'aaa')
        self.assertNotEqual(result['title'], 'unfinished')

    def test_open_rejects_listed_symlink_to_executable(self):
        executable = self.home / 'program'
        executable.write_text('#!/bin/sh\n')
        executable.chmod(0o755)
        link = self.home / 'report.md'
        link.symlink_to(executable)
        handler = server._Handler.__new__(server._Handler)
        handler.path = '/api/open'
        handler.headers = {'Host': '127.0.0.1:1234', 'X-Hub-Token': 'abc'}
        handler.server = SimpleNamespace(server_address=('127.0.0.1', 1234), token='abc', home=self.home,
            last_data={'sessions': [{'files': [{'path': str(link)}]}]}, data_lock=__import__('threading').Lock(), opener=lambda p: self.fail('opened executable'))
        handler._read_json = lambda: {'path': str(link)}
        responses = []
        handler._send_json = lambda code, data: responses.append(code)
        handler.do_POST()
        self.assertEqual(responses, [404])

    def test_non_ascii_token_is_rejected(self):
        handler = server._Handler.__new__(server._Handler)
        handler.headers = {'Host': '127.0.0.1:1234', 'X-Hub-Token': 'é'}
        handler.server = SimpleNamespace(server_address=('127.0.0.1', 1234), token='abc')
        responses = []
        handler._send_json = lambda code, data: responses.append(code)
        self.assertFalse(handler._guard('/api/data'))
        self.assertEqual(responses, [403])

    def test_corrupt_store_does_not_overwrite_previous_broken_copy(self):
        p = store.data_dir(self.home) / 'data.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        broken = p.with_name('data.json.broken')
        broken.write_text('earlier')
        p.write_text('{broken')
        store.load(self.home)
        self.assertEqual(broken.read_text(), 'earlier')
        self.assertTrue(any(f.read_text() == '{broken' for f in p.parent.glob('data.json.broken*')))

    def test_open_reports_failure_if_server_never_starts(self):
        with patch.object(hub, '_ping', return_value=False), patch.object(hub.subprocess, 'Popen'), \
             patch.object(hub.subprocess, 'run') as open_browser, patch.object(hub.time, 'sleep'):
            self.assertNotEqual(hub._cmd_open(self.home, None, None), 0)
            open_browser.assert_not_called()

    def test_assign_digest_regroup_and_current(self):
        import contextlib
        output = io.StringIO()
        hub._cmd_assign(self.home, 'aaa', 'Manual')
        mapping = self.home / 'mapping.json'
        mapping.write_text(json.dumps({'aaa': 'Overwrite', 'bbb': 'Proposed'}))
        with contextlib.redirect_stdout(output):
            hub._cmd_regroup(self.home, mapping)
        self.assertEqual(json.loads(output.getvalue()), {'changed': 1, 'kept': 1})
        self.assertEqual(store.load(self.home)['choices']['aaa'], 'Manual')
        output = io.StringIO()
        with patch.dict(hub.os.environ, {'CLAUDE_CODE_SESSION_ID': 'aaa'}), contextlib.redirect_stdout(output):
            hub._cmd_current(self.home)
        self.assertEqual(json.loads(output.getvalue())['assigned'], 'Manual')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            hub._cmd_digest(self.home, None, None, True)
        self.assertNotIn('aaa', [s['id'] for s in json.loads(output.getvalue())['sessions']])

    def test_missing_log_does_not_discard_unknown_pending_changes(self):
        store.update(self.home, lambda s: (s['renames'].update(missing='name'), s['moves'].update(missing='group')))
        apply.apply_pending(self.home, running=False)
        data = store.load(self.home)
        self.assertEqual(data['renames']['missing'], 'name')
        self.assertEqual(data['moves']['missing'], 'group')
