import http.client
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import preview
import server
import store
from tests.fake_home import make_home, write_jsonl


class OpenerTests(unittest.TestCase):
    def test_md_quicklook_csv_app_then_falls_back(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("server.subprocess.run") as run, mock.patch("server.subprocess.Popen") as popen:
            server._make_opener(Path(d))("/x/a.md")
            self.assertEqual(popen.call_args[0][0], ["qlmanage", "-p", "/x/a.md"])
            run.assert_not_called()
            run.return_value.returncode = 0
            server._make_opener(Path(d))("/x/a.csv")
            self.assertEqual(run.call_args[0][0], ["open", "-a", "Antigravity IDE", "/x/a.csv"])
            run.reset_mock()
            run.return_value.returncode = 1
            server._make_opener(Path(d))("/x/a.csv")
            self.assertEqual(run.call_args[0][0], ["open", "/x/a.csv"])
            run.reset_mock()
            server._make_opener(Path(d))("/x/a.pdf")
            self.assertEqual(run.call_args[0][0], ["open", "/x/a.pdf"])


class MarkdownImageTests(unittest.TestCase):
    def test_local_images_copied_and_rewritten(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "sub").mkdir()
            (d / "sub/a b.png").write_bytes(b"PNG")
            md = d / "x.md"
            md.write_text("![ok](sub/a%20b.png)\n![miss](nope.png)\n![web](https://h/i.png)\n", encoding="utf-8")
            stage = d / "stage"
            stage.mkdir()
            out = preview._stage_markdown_images(md.read_text(encoding="utf-8"), md, stage)
            self.assertIn("![ok](img/0.png)", out)
            self.assertIn("![miss](nope.png)", out)
            self.assertIn("![web](https://h/i.png)", out)
            self.assertEqual((stage / "img/0.png").read_bytes(), b"PNG")


class RenderedPreviewTests(unittest.TestCase):
    def test_rendered_markdown_forwards_escape(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "doc.md"
            src.write_text("# Tài liệu", encoding="utf-8")
            rendered = preview._render_markdown_html(src)
            self.assertIn('document.addEventListener("keydown"', rendered)
            self.assertIn('e.key === "Escape"', rendered)
            self.assertIn('e.preventDefault()', rendered)
            self.assertIn('parent.postMessage({hubKey: "Escape"}, "*")', rendered)

    def test_rendered_text_forwards_escape(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "doc.csv"
            src.write_text("<script>Escape</script>", encoding="utf-8")
            rendered = preview._render_text_html(src)
            self.assertIn('&lt;script&gt;Escape&lt;/script&gt;', rendered)
            self.assertIn('parent.postMessage({hubKey: "Escape"}, "*")', rendered)

    def test_renderer_version_changes_cache_key(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            src = home / "doc.md"
            src.write_text("# Tài liệu", encoding="utf-8")
            first, _, _ = preview.build_preview(home, str(src))
            with mock.patch.object(preview, "RENDERER_VERSION", "next"):
                second, _, _ = preview.build_preview(home, str(src))
            self.assertNotEqual(first, second)


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = make_home(Path(self.tmp.name))
        self.work = self.home / "Work/CCodex"
        self.token = "preview-secret-token"

        self.ql_calls: list[str] = []
        self.png_calls: list[tuple[str, str]] = []
        self.ql_mode = "ok"
        self.png_fail_name = ""

        # Seed one file of every supported extension + .drawio + oversize
        self.files = {
            "md": self.work / "doc.md",
            "html": self.work / "page.html",
            "csv": self.work / "data.csv",
            "pdf": self.work / "manual.pdf",
            "png": self.work / "shot.png",
            "docx": self.work / "spec.docx",
            "xlsx": self.work / "sheet.xlsx",
            "pptx": self.work / "deck.pptx",
            "drawio": self.work / "arch.drawio",
            "big": self.work / "huge.pdf",
        }
        self.files["md"].write_text("# Title\n\n</script><script>alert(1)</script>\n\n[x](https://a.test)\n", encoding="utf-8")
        self.files["html"].write_text("<h1>Hi</h1>", encoding="utf-8")
        self.files["csv"].write_text("a,b\n1,<tag>\n", encoding="utf-8")
        self.files["pdf"].write_bytes(b"%PDF-1.4\n")
        self.files["png"].write_bytes(b"\x89PNG\r\n\x1a\n")
        self.files["docx"].write_bytes(b"docx-bytes")
        self.files["xlsx"].write_bytes(b"xlsx-bytes")
        self.files["pptx"].write_bytes(b"pptx-bytes")
        self.files["drawio"].write_text("<mxfile/>", encoding="utf-8")
        self.files["big"].write_bytes(b"0")
        os.truncate(self.files["big"], preview.MAX_FILE_BYTES + 1)

        write_jsonl(
            self.home / ".claude/projects/p/viewer-sess.jsonl",
            [
                {
                    "type": "user",
                    "timestamp": "2026-12-11T04:00:00Z",
                    "cwd": str(self.work),
                    "message": {"role": "user", "content": "Xem tài liệu"},
                },
                {
                    "type": "assistant",
                    "timestamp": "2026-12-11T04:01:00Z",
                    "message": {
                        "id": "mv1",
                        "usage": {"input_tokens": 20, "output_tokens": 10},
                        "content": [
                            {"type": "tool_use", "name": "Write", "input": {"file_path": str(p)}}
                            for p in self.files.values()
                        ],
                    },
                },
            ],
        )

        # Stale cache entry that make_server must delete on start
        stale = store.data_dir(self.home) / "preview/stale-entry"
        stale.mkdir(parents=True, exist_ok=True)
        (stale / "Preview.html").write_text("stale", encoding="utf-8")

        def fake_ql(src: str, outdir: str) -> None:
            self.ql_calls.append(src)
            if self.ql_mode == "fail":
                raise RuntimeError("ql failed")
            if self.ql_mode == "empty":
                return
            ql_dir = Path(outdir) / f"{Path(src).name}.qlpreview"
            ql_dir.mkdir(parents=True, exist_ok=True)
            if src.endswith(".pptx"):
                (ql_dir / "Preview.html").write_text(
                    '<link rel="stylesheet" href="Preview.css">'
                    '<img src="Attachment1.pdf"><img src="Attachment2.pdf">',
                    encoding="utf-8",
                )
                (ql_dir / "Preview.css").write_text(
                    "body{background:url(Attachment1.pdf)}", encoding="utf-8"
                )
                (ql_dir / "Attachment1.pdf").write_bytes(b"%PDF-att1")
                (ql_dir / "Attachment2.pdf").write_bytes(b"%PDF-att2")
            else:
                (ql_dir / "Preview.html").write_text("<p>office</p>", encoding="utf-8")

        def fake_png(pdf: str, png: str) -> None:
            self.png_calls.append((pdf, png))
            if self.png_fail_name and Path(pdf).name == self.png_fail_name:
                raise RuntimeError("sips failed")
            Path(png).write_bytes(b"\x89PNG\r\n\x1a\n")

        self.srv = server.make_server(
            self.home, 0, self.token, opener=lambda p: None, quicklook=fake_ql, to_png=fake_png
        )
        self.assertFalse(stale.exists())
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=2)

    def _raw_req(self, method: str, path: str, body=None, token: str | None = "DEFAULT", host: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token == "DEFAULT":
            headers["X-Hub-Token"] = self.token
        elif token is not None:
            headers["X-Hub-Token"] = token
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, hdrs, raw

    def _view(self, path: Path, **extra):
        status, _, raw = self._raw_req("POST", "/api/view", {"path": str(path), **extra})
        return status, json.loads(raw.decode("utf-8"))

    def test_each_kind_and_headers(self):
        expected = [
            ("md", "markdown", "markdown.html", True, True),
            ("html", "html", "page.html", True, False),
            ("csv", "text", "text.html", True, False),
            ("pdf", "pdf", "document.pdf", False, False),
            ("png", "image", "image.png", False, False),
            ("docx", "office", "Preview.html", True, False),
            ("xlsx", "office", "Preview.html", True, False),
        ]
        for key, kind, name, has_csp, is_md in expected:
            st, body = self._view(self.files[key])
            self.assertEqual(st, 200, key)
            self.assertEqual(body["kind"], kind)
            self.assertTrue(body["url"].endswith(f"/{name}"), body)
            self.assertNotIn(self.token, body["url"])

            # /view requires no token
            vst, hdrs, vraw = self._raw_req("GET", body["url"], token=None)
            self.assertEqual(vst, 200)
            self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
            self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
            self.assertEqual(hdrs.get("cache-control"), "no-store")
            if has_csp:
                csp = hdrs.get("content-security-policy", "")
                self.assertIn("connect-src 'none'", csp)
                self.assertIn("form-action 'none'", csp)
                self.assertIn("base-uri 'none'", csp)
                if is_md:
                    self.assertIn("allow-popups allow-popups-to-escape-sandbox", csp)
                else:
                    self.assertTrue(csp.startswith("sandbox allow-scripts;"))
                    self.assertNotIn("allow-popups", csp)
            else:
                self.assertNotIn("content-security-policy", hdrs)

            if key == "csv":
                self.assertIn(b"&lt;tag&gt;", vraw)
                self.assertIn(b"<pre>", vraw)
            if key == "md":
                text = vraw.decode("utf-8")
                # Only the closing tags of our two inline <script> blocks exist
                self.assertEqual(text.lower().count("</script>"), 2)
                self.assertIn("\\u003c/script>", text)
                self.assertIn("markdownit", text)

    def test_errors_404_415_413_and_500_no_leftover_cache(self):
        unlisted = self.work / "unlisted.md"
        unlisted.write_text("# secret", encoding="utf-8")
        self.assertEqual(self._view(unlisted)[0], 404)

        st415, body415 = self._view(self.files["drawio"])
        self.assertEqual(st415, 415)
        self.assertEqual(body415, {"error": "Chưa xem được loại file này"})

        st413, body413 = self._view(self.files["big"])
        self.assertEqual(st413, 413)
        self.assertEqual(body413, {"error": "File lớn hơn 50 MB"})

        self.ql_mode = "fail"
        st500, body500 = self._view(self.files["docx"])
        self.assertEqual(st500, 500)
        self.assertEqual(body500, {"error": "Không chuyển được file này"})
        preview_root = store.data_dir(self.home) / "preview"
        leftovers = list(preview_root.iterdir()) if preview_root.exists() else []
        self.assertEqual(leftovers, [])

    def test_cache_reused_across_views(self):
        st1, _ = self._view(self.files["docx"])
        st2, _ = self._view(self.files["docx"])
        self.assertEqual((st1, st2), (200, 200))
        self.assertEqual(len(self.ql_calls), 1)

    def test_pptx_rewrites_attachments_and_tolerates_single_failure(self):
        self.png_fail_name = "Attachment2.pdf"
        st, body = self._view(self.files["pptx"], fallback=True)
        self.assertEqual(st, 200)
        _, _, html_raw = self._raw_req("GET", body["url"], token=None)
        html_txt = html_raw.decode("utf-8")
        self.assertRegex(html_txt, r"\.preview-[^\"]+\.png")
        self.assertIn("Attachment2.pdf", html_txt)

        css_url = body["url"].rsplit("/", 1)[0] + "/Preview.css"
        cst, chdrs, css_raw = self._raw_req("GET", css_url, token=None)
        self.assertEqual(cst, 200)
        self.assertIn("text/css", chdrs["content-type"])
        self.assertRegex(css_raw.decode("utf-8"), r"\.preview-[^)]+\.png")

    def test_pptx_opens_as_slides_with_narrow_permissions(self):
        st, body = self._view(self.files["pptx"])
        self.assertEqual(st, 200)
        self.assertEqual(body["kind"], "slides")
        self.assertTrue(body["url"].endswith("/slides.html"), body)
        self.assertEqual(self.ql_calls, [])

        base = body["url"].rsplit("/", 1)[0]
        prefix = f"http://127.0.0.1:{self.port}{base}/"
        _, page_headers, _ = self._raw_req("GET", body["url"], token=None)
        csp = page_headers["content-security-policy"]
        self.assertTrue(csp.startswith("sandbox allow-scripts;"), csp)
        self.assertIn(f"connect-src {prefix}deck.pptx;", csp)
        self.assertIn(f"img-src {prefix} data: blob:;", csp)
        self.assertIn(f"font-src {prefix} data: blob:;", csp)
        self.assertNotIn("access-control-allow-origin", page_headers)

        _, deck_headers, deck = self._raw_req("GET", f"{base}/deck.pptx", token=None)
        self.assertEqual(deck, b"pptx-bytes")
        self.assertEqual(deck_headers.get("access-control-allow-origin"), "null")
        lib_status, lib_headers, _ = self._raw_req("GET", f"{base}/pptx-renderer.js", token=None)
        self.assertEqual(lib_status, 200)
        self.assertEqual(lib_headers.get("access-control-allow-origin"), "null")
        self.assertIn("javascript", lib_headers["content-type"])

    def test_other_kinds_get_no_cors_and_no_blob(self):
        for key in ("md", "html", "csv", "pdf", "png", "docx"):
            _, body = self._view(self.files[key])
            _, headers, _ = self._raw_req("GET", body["url"], token=None)
            self.assertNotIn("access-control-allow-origin", headers, key)
            self.assertNotIn("blob:", headers.get("content-security-policy", ""), key)

    def test_slides_and_fallback_for_one_file_both_work(self):
        st1, slides = self._view(self.files["pptx"])
        st2, quick = self._view(self.files["pptx"], fallback=True)
        st3, again = self._view(self.files["pptx"])
        self.assertEqual((st1, st2, st3), (200, 200, 200))
        self.assertEqual((slides["kind"], quick["kind"], again["kind"]), ("slides", "office", "slides"))
        self.assertTrue(quick["url"].endswith("/Preview.html"), quick)

    def test_fallback_failure_reports_500(self):
        self.ql_mode = "empty"
        self.assertEqual(self._view(self.files["pptx"], fallback=True)[0], 500)

    def test_view_security_traversal_unknown_symlink_and_host(self):
        st, body = self._view(self.files["html"])
        self.assertEqual(st, 200)
        ticket = body["url"].split("/")[2]

        self.assertEqual(self._raw_req("GET", f"/view/{ticket}/../x", token=None)[0], 404)
        self.assertEqual(self._raw_req("GET", f"/view/{ticket}/%2e%2e/x", token=None)[0], 404)
        self.assertEqual(self._raw_req("GET", "/view/no-such-ticket/page.html", token=None)[0], 404)
        self.assertEqual(self._raw_req("GET", body["url"], token=None, host="evil.test")[0], 403)
        self.assertEqual(self._raw_req("POST", "/api/view", {"path": str(self.files["html"])}, token=None)[0], 403)

        # Symlink inside ticket directory must 404
        with self.srv.tickets_lock:
            cache_dir = self.srv.tickets[ticket]
        (cache_dir / "leak.html").symlink_to("/etc/passwd")
        self.assertEqual(self._raw_req("GET", f"/view/{ticket}/leak.html", token=None)[0], 404)

    def test_open_reports_error_when_no_app_can_open_the_file(self):
        def failing(path):
            raise subprocess.CalledProcessError(1, ["open", path])

        self.srv.opener = failing
        status, _, raw = self._raw_req("POST", "/api/open", {"path": str(self.files["pptx"])})
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(raw), {"error": "macOS không mở được file này"})

    def test_default_opener_notices_a_failed_open(self):
        srv = server.make_server(self.home, 0, self.token)
        self.addCleanup(srv.server_close)
        with mock.patch("server.subprocess.run") as run_mock:
            srv.opener("/a/b.pptx")
        self.assertEqual(run_mock.call_args.args[0], ["open", "/a/b.pptx"])
        self.assertTrue(run_mock.call_args.kwargs["check"])

    def test_default_subprocesses_use_no_shell_and_timeout(self):
        with mock.patch("preview.subprocess.run") as run_mock:
            preview.default_quicklook("/a/b c.docx", "/tmp/out")
            preview.default_to_png("/tmp/a.pdf", "/tmp/a.png")
        self.assertEqual(run_mock.call_count, 2)
        c1, c2 = run_mock.call_args_list
        self.assertEqual(c1.args[0], ["qlmanage", "-p", "-o", "/tmp/out", "/a/b c.docx"])
        self.assertEqual(c1.kwargs["timeout"], 40)
        self.assertFalse(c1.kwargs.get("shell", False))
        self.assertEqual(c2.args[0], ["sips", "-s", "format", "png", "/tmp/a.pdf", "--out", "/tmp/a.png"])
        self.assertEqual(c2.kwargs["timeout"], 40)


    def test_markdown_expands_content_width_when_fullscreen_wide(self):
        _, body = self._view(self.files["md"])
        status, _, html = self._raw_req("GET", body["url"], token=None)
        self.assertEqual(status, 200)
        self.assertIn(b"@media (min-width:1060px){.doc{max-width:min(1600px,100%)", html)

    def test_markdown_and_text_support_clear_look_and_live_message(self):
        for key in ("md", "csv"):
            _, body = self._view(self.files[key])
            status, _, html = self._raw_req("GET", body["url"], token=None)
            self.assertEqual(status, 200, key)
            self.assertIn(b':root[data-look="clear"]', html, key)
            self.assertIn(b'--doc-size', html, key)
            self.assertIn(b'URLSearchParams(location.hash.slice(1))', html, key)
            self.assertIn(b'hubLook', html, key)
            self.assertIn(b'hubFontSize', html, key)


if __name__ == "__main__":
    unittest.main()
