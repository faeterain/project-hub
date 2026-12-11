from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import unittest

import found
import preview
import scan
from tests.fake_home import write_jsonl


class ViewerRegressions(unittest.TestCase):
    def test_tool_results_are_excluded_from_all_file_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            result = home / '.claude/projects/proj/session/tool-results/download.pdf'
            result.parent.mkdir(parents=True)
            result.write_bytes(b'download')
            now = datetime.now(timezone.utc).isoformat()
            log = home / '.claude/projects/proj/session.jsonl'
            write_jsonl(log, [
                {'type': 'user', 'timestamp': now, 'cwd': str(home), 'message': {'content': 'Make a document'}},
                {'type': 'assistant', 'timestamp': now, 'message': {'id': 'a', 'usage': {'output_tokens': 1}, 'content': [
                    {'type': 'text', 'text': str(result)},
                    {'type': 'tool_use', 'name': 'Write', 'input': {'file_path': str(result)}},
                ]}},
            ])
            self.assertEqual(scan._parse_claude_main(log, home)['files'], [])

    def test_nul_in_candidate_does_not_crash(self):
        self.assertFalse(found.is_session_file('/tmp/a\x00b.pdf', 0, 1))

    def test_conversion_preserves_existing_attachment_with_same_stem(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'Attachment1.pdf').write_bytes(b'pdf')
            (root / 'Attachment1.png').write_bytes(b'original')
            (root / 'Preview.html').write_text('<img src="Attachment1.pdf"><img src="Attachment1.png">')
            def convert(pdf, png):
                Path(png).write_bytes(b'converted')
            preview._convert_pdf_attachments(root, convert)
            self.assertEqual((root / 'Attachment1.png').read_bytes(), b'original')
            html = (root / 'Preview.html').read_text()
            self.assertIn('Attachment1.png', html)
            self.assertNotIn('Attachment1.pdf"', html)
            self.assertTrue(any(p.read_bytes() == b'converted' for p in root.glob('*.png')))
