import contextlib
import io
import json
import os
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import hub
import server
import store
from tests.fake_home import make_home, write_jsonl


class HubUI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = make_home(Path(self.tmp.name))
        self.opened = []
        self.srv = server.make_server(self.home, 0, "t0ken", opener=self.opened.append)
        self.srv.sync.start()
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"
        self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.launch()
        except Exception:
            self.browser = self.pw.chromium.launch(channel="chrome")
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 800})
        self.page = self.context.new_page()
        self.page_errors = []
        self.js_dialogs = []
        self.page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        self.page.on("dialog", lambda d: (self.js_dialogs.append(f"{d.type}: {d.message}"), d.dismiss()))
        self.page.goto(self.url)
        self.page.locator("nav button.proj", has_text="C-CodeX").click()
        self.row = self.page.locator('tr.s[data-id="aaa"]')
        expect(self.row).to_be_visible()

    def tearDown(self):
        try:
            self.context.close()
        finally:
            try:
                self.browser.close()
            finally:
                try:
                    self.pw.stop()
                finally:
                    self.srv.sync.stop()
                    self.srv.shutdown()
                    self.srv.server_close()
                    self.tmp.cleanup()

    def test_names(self):
        page, row = self.page, self.row
        row.press("Enter")
        page.get_by_text("Đổi tên", exact=True).first.click()
        dlg = page.get_by_role("dialog", name="Đổi tên phiên")
        expect(dlg).to_be_visible()
        inp = dlg.get_by_role("textbox")
        expect(inp).to_be_focused()
        expect(inp).to_have_value("Tên tự đặt")
        self.assertEqual(
            inp.evaluate("el => el.value.slice(el.selectionStart, el.selectionEnd)"),
            "Tên tự đặt",
        )
        page.keyboard.press("Escape")
        expect(page.get_by_text("Đổi tên", exact=True).first).to_be_focused()

        # Empty input stays open with alert and sends no POST
        rename_posts = []
        page.on("request", lambda r: rename_posts.append(r) if r.method == "POST" and r.url.endswith("/api/rename") else None)
        page.get_by_text("Đổi tên", exact=True).first.click()
        expect(dlg).to_be_visible()
        inp.fill("   ")
        inp.press("Enter")
        expect(dlg).to_be_visible()
        expect(dlg.get_by_role("alert")).to_be_visible()
        self.assertEqual(len(rename_posts), 0)
        dlg.get_by_role("button", name="Hủy", exact=True).click()
        expect(dlg).to_be_hidden()
        expect(page.get_by_text("Đổi tên", exact=True).first).to_be_focused()

        # 400 keeps form and shows error; fixing and pressing Enter twice sends only one POST
        calls = {"n": 0}
        def handle_rename(route):
            calls["n"] += 1
            if calls["n"] == 1:
                route.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "Tên không hợp lệ"}))
            else:
                page.wait_for_timeout(150)
                route.continue_()

        page.route("**/api/rename", handle_rename)
        page.get_by_text("Đổi tên", exact=True).first.click()
        inp.fill("Tên lỗi")
        inp.press("Enter")
        expect(dlg).to_be_visible()
        expect(dlg.get_by_role("alert")).to_contain_text("Tên không hợp lệ")
        expect(inp).to_have_value("Tên lỗi")

        before = len(rename_posts)
        inp.fill("Tên mới")
        inp.press("Enter")
        inp.press("Enter")
        expect(dlg).to_be_hidden()
        self.assertEqual(len(rename_posts) - before, 1)
        expect(row).to_contain_text("Tên mới")
        expect(page.get_by_text("Đổi tên", exact=True).first).to_be_focused()
        page.unroute("**/api/rename", handle_rename)

        # + Project mới replaces + Nhóm mới, rejects duplicate, keeps current project on 400, switches only after 200
        self.assertEqual(page.get_by_role("button", name="+ Nhóm mới").count(), 0)
        new_btn = page.get_by_role("button", name="+ Project mới", exact=True)
        expect(new_btn).to_be_visible()
        new_btn.click()
        pdlg = page.get_by_role("dialog")
        expect(pdlg).to_be_visible()
        pinp = pdlg.get_by_role("textbox")
        expect(pinp).to_be_focused()

        project_posts = []
        page.on("request", lambda r: project_posts.append(r) if r.method == "POST" and r.url.endswith("/api/project") else None)
        pinp.fill("C-CodeX")
        pinp.press("Enter")
        expect(pdlg).to_be_visible()
        expect(pdlg.get_by_role("alert")).to_be_visible()
        self.assertEqual(len(project_posts), 0)

        pcalls = {"n": 0}
        def handle_project(route):
            pcalls["n"] += 1
            if pcalls["n"] == 1:
                route.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "Không tạo được project"}))
            else:
                route.continue_()

        page.route("**/api/project", handle_project)
        pinp.fill("Dự án lỗi")
        pinp.press("Enter")
        expect(pdlg).to_be_visible()
        expect(pdlg.get_by_role("alert")).to_contain_text("Không tạo được project")
        expect(page.locator("main h1")).to_have_text("C-CodeX")

        pinp.fill("Dự án mới")
        pinp.press("Enter")
        expect(pdlg).to_be_hidden()
        expect(page.locator("main h1")).to_have_text("Dự án mới")
        page.unroute("**/api/project", handle_project)
        self.assertEqual(self.js_dialogs, [])
        self.assertEqual(self.page_errors, [])

    def test_folders(self):
        page, row = self.page, self.row
        folder_posts = []
        page.on(
            "request",
            lambda r: folder_posts.append(r.post_data_json)
            if r.method == "POST" and r.url.endswith("/api/folder")
            else None,
        )

        # + Thư mục opens a modal dialog with maxlength=60, rejects empty and duplicate
        page.get_by_text("+ Thư mục", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(1)
        dlg = page.get_by_role("dialog")
        inp = dlg.get_by_role("textbox")
        expect(inp).to_have_attribute("maxlength", "60")
        expect(inp).to_be_focused()
        inp.fill("   ")
        inp.press("Enter")
        expect(dlg).to_be_visible()
        expect(dlg.get_by_role("alert")).to_be_visible()
        self.assertEqual(len(folder_posts), 0)

        inp.fill("Công việc")
        inp.press("Enter")
        expect(dlg).to_be_hidden()
        expect(page.locator(".folder-toggle", has_text="Công việc")).to_be_visible()

        # Duplicate folder name blocked at input without POST
        before_dup = len(folder_posts)
        page.get_by_text("+ Thư mục", exact=True).click()
        expect(dlg).to_be_visible()
        inp.fill("công việc")
        inp.press("Enter")
        expect(dlg).to_be_visible()
        expect(dlg.get_by_role("alert")).to_be_visible()
        self.assertEqual(len(folder_posts), before_dup)
        dlg.get_by_role("button", name="Hủy", exact=True).click()
        expect(dlg).to_be_hidden()

        # Move project via __new__: create succeeds, assign fails 500 -> retry uses created ID without duplicate create
        move_btn = page.locator('.proj-row:has([data-proj="C-CodeX"]) .move-project')
        move_btn.click()
        fdlg = page.locator("dialog.folder-dialog")
        expect(fdlg).to_be_visible()
        fdlg.locator("select").select_option("__new__")
        expect(page.get_by_role("dialog")).to_have_count(1)
        finp = fdlg.get_by_role("textbox")
        expect(finp).to_have_attribute("maxlength", "60")
        expect(finp).to_be_focused()

        assign_calls = {"n": 0}
        def handle_folder(route):
            body = route.request.post_data_json
            if body.get("op") == "assign":
                assign_calls["n"] += 1
                if assign_calls["n"] == 1:
                    route.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "Lỗi chuyển thư mục"}))
                    return
            route.continue_()

        page.route("**/api/folder", handle_folder)
        before_new = len(folder_posts)
        finp.fill("Thư mục mới")
        finp.press("Enter")
        expect(fdlg).to_be_visible()
        expect(fdlg.get_by_role("alert")).to_contain_text("Lỗi chuyển thư mục")

        # Retry without duplicating create
        fdlg.locator('button[type="submit"]').click()
        expect(fdlg).to_be_hidden()
        page.unroute("**/api/folder", handle_folder)
        new_ops = [p["op"] for p in folder_posts[before_new:]]
        self.assertEqual(new_ops, ["create", "assign", "assign"])
        self.assertEqual(len([f for f in store.load(self.home)["folders"] if f["name"] == "Thư mục mới"]), 1)
        expect(page.locator('.folder:has-text("Thư mục mới") [data-proj="C-CodeX"]')).to_be_visible()

        # Folder menu: rename in-place, cancel delete sends no POST, confirm delete keeps project
        menu_btn = page.locator('.folder:has-text("Thư mục mới") .folder-menu')
        menu_btn.click()
        expect(fdlg).to_be_visible()
        fdlg.get_by_role("button", name="Đổi tên", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(1)
        rinp = fdlg.get_by_role("textbox")
        expect(rinp).to_have_attribute("maxlength", "60")
        expect(rinp).to_have_value("Thư mục mới")
        rinp.fill("Thư mục sửa")
        rinp.press("Enter")
        expect(fdlg).to_be_hidden()
        expect(page.locator(".folder-toggle", has_text="Thư mục sửa")).to_be_visible()

        page.locator('.folder:has-text("Thư mục sửa") .folder-menu').click()
        fdlg.get_by_role("button", name="Xóa thư mục", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(1)
        expect(fdlg).to_contain_text("Không thư mục")
        before_cancel = len(folder_posts)
        fdlg.get_by_role("button", name="Hủy", exact=True).click()
        expect(fdlg).to_be_hidden()
        self.assertEqual(len(folder_posts), before_cancel)
        expect(page.locator(".folder-toggle", has_text="Thư mục sửa")).to_be_visible()

        page.locator('.folder:has-text("Thư mục sửa") .folder-menu').click()
        fdlg.get_by_role("button", name="Xóa thư mục", exact=True).click()
        fdlg.get_by_role("button", name="Xác nhận xóa", exact=True).click()
        expect(fdlg).to_be_hidden()
        expect(page.locator(".folder-toggle", has_text="Thư mục sửa")).to_have_count(0)
        expect(page.locator('.ungrouped [data-proj="C-CodeX"]')).to_be_visible()
        self.assertEqual(self.js_dialogs, [])
        self.assertEqual(self.page_errors, [])

    def test_feedback(self):
        # Disable clipboard before page load on a fresh page
        p2 = self.context.new_page()
        js_dialogs, page_errors = [], []
        p2.on("pageerror", lambda e: page_errors.append(str(e)))
        p2.on("dialog", lambda d: (js_dialogs.append(f"{d.type}: {d.message}"), d.dismiss()))
        p2.add_init_script("Object.defineProperty(navigator, 'clipboard', {value: undefined, configurable: true}); window.HUB_POLL_MS = 300;")
        p2.goto(self.url)
        p2.locator("nav button.proj", has_text="C-CodeX").click()
        row = p2.locator('tr.s[data-id="aaa"]')
        expect(row).to_be_visible()

        # Banner must not have "Chép lệnh mở lại"; expanded session row holds secondary copy button
        expect(p2.locator(".resume").get_by_text("Chép lệnh mở lại", exact=True)).to_have_count(0)
        row.press("Enter")
        # Copy resume command with clipboard missing -> modal dialog with preselected readonly input
        p2.locator("tr.d .foot").get_by_text("Chép lệnh mở lại", exact=True).click()
        ro = p2.locator("dialog [readonly]")
        expect(ro).to_have_value("claude --resume aaa")
        self.assertEqual(
            ro.evaluate("el => el.value.slice(el.selectionStart, el.selectionEnd)"),
            "claude --resume aaa",
        )
        p2.locator("dialog").get_by_role("button", name="Đóng", exact=True).click()
        expect(p2.locator("dialog")).to_have_count(0)

        # Copy document path with clipboard missing -> readonly dialog
        p2.locator('tr.d button[title="Chép đường dẫn"]').first.click()
        expect(p2.locator("dialog [readonly]")).to_have_value(re.compile(r"plan\.md$"))
        p2.locator("dialog").get_by_role("button", name="Đóng", exact=True).click()

        # Copy link with clipboard missing -> readonly dialog
        p2.get_by_role("tab", name=re.compile(r"^Link")).click()
        p2.locator("#results .item button", has_text="Chép").first.click()
        expect(p2.locator("dialog [readonly]")).to_have_value(re.compile(r"^https?://"))
        p2.locator("dialog").get_by_role("button", name="Đóng", exact=True).click()
        p2.get_by_role("tab", name="Tổng quan", exact=True).click()

        # Copy inside an already-open dialog uses inline readonly input (stays 1 dialog)
        p2.get_by_text("Gom nhóm lại bằng agent", exact=True).click()
        expect(p2.get_by_role("dialog")).to_have_count(1)
        p2.get_by_role("dialog").get_by_role("button", name="Chép lệnh", exact=True).click()
        expect(p2.get_by_role("dialog")).to_have_count(1)
        expect(p2.locator("dialog [readonly]")).to_have_value(re.compile(r"^/project-hub gom"))
        p2.get_by_role("dialog").get_by_role("button", name="Đóng", exact=True).click()

        # Open-in-app failure keeps viewer open with document intact and inline alert
        p2.route("**/api/open", lambda r: r.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "Không mở được"})))
        p2.locator("tr.d .doc-name").first.click()
        expect(p2.locator("dialog.viewer iframe")).to_be_visible()
        p2.locator("dialog.viewer").get_by_role("button", name="Mở bằng app", exact=True).click()
        expect(p2.locator("dialog.viewer")).to_be_visible()
        expect(p2.locator("dialog.viewer iframe")).to_be_visible()
        expect(p2.locator("dialog.viewer [role=alert]")).to_contain_text("Không mở được")
        p2.locator("dialog.viewer").get_by_role("button", name="Đóng", exact=True).click()
        p2.unroute("**/api/open")

        # API 500 error notice with close button is independent of sync toast
        p2.route("**/api/pin", lambda r: r.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "Lỗi máy chủ"})))
        store.update(self.home, lambda st: st["renames"].__setitem__("bbb", "Sync đồng thời"))
        self.srv.sync.invalidate()
        expect(p2.locator("#toast")).to_be_visible()
        p2.locator("tr.d button.pin[aria-pressed]").first.click()
        err_toast = p2.locator("#error-toast[role=alert]")
        expect(err_toast).to_be_visible()
        expect(err_toast).to_contain_text("Lỗi máy chủ")
        expect(p2.locator("#toast")).to_be_visible()
        err_toast.get_by_role("button").click()
        expect(err_toast).to_have_count(0)
        expect(p2.locator("#toast")).to_be_visible()
        p2.unroute("**/api/pin")
        p2.close()

        # Rapid copy inside expanded row keeps button width and cancels previous timer
        page, row = self.page, self.row
        page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: {writeText: () => Promise.resolve()}, configurable: true})")
        row.press("Enter")
        btn = page.locator("tr.d .foot button").first
        w0 = btn.bounding_box()["width"]
        btn.click()
        expect(btn).to_have_text("Đã chép")
        self.assertGreaterEqual(btn.bounding_box()["width"], w0)
        page.wait_for_timeout(700)
        btn.click()
        expect(btn).to_have_text("Đã chép")
        page.wait_for_timeout(700)
        self.assertEqual(btn.inner_text(), "Đã chép")
        expect(btn).to_have_text("Chép lệnh mở lại")
        row.press("Enter")

        self.assertEqual(js_dialogs, [])
        self.assertEqual(page_errors, [])
        self.assertEqual(self.js_dialogs, [])
        self.assertEqual(self.page_errors, [])

    def test_regroup(self):
        # Cross-day / UTC+7 midnight session: 2026-12-10T18:00:00Z == 2026-12-11T01:00:00+07:00
        write_jsonl(
            self.home / ".claude/projects/p/midnight.jsonl",
            [
                {
                    "type": "user",
                    "timestamp": "2026-12-10T16:30:00Z",
                    "cwd": "/somewhere/else",
                    "message": {"role": "user", "content": "Phiên qua nửa đêm"},
                },
                {
                    "type": "assistant",
                    "timestamp": "2026-12-10T18:00:00Z",
                    "message": {
                        "id": "mm1",
                        "model": "claude-sonnet-4-6",
                        "usage": {"input_tokens": 20, "output_tokens": 10},
                        "content": [{"type": "text", "text": "xong"}],
                    },
                },
            ],
        )
        # Mark bbb as already assigned in choices so it must be excluded from both digest and preview
        store.update(self.home, lambda st: st["choices"].__setitem__("bbb", "C-CodeX"))
        self.srv.sync.invalidate()

        def run_digest(frm=None, to=None, full=False):
            buf = io.StringIO()
            args = ["--home", str(self.home), "digest"]
            if frm:
                args.extend(["--from", frm])
            if to:
                args.extend(["--to", to])
            if full:
                args.append("--full")
            with contextlib.redirect_stdout(buf):
                hub.main(args)
            return json.loads(buf.getvalue())

        def get_preview(frm="", to="", token="t0ken"):
            req = urllib.request.Request(
                f"{self.url}api/regroup-preview?from={frm}&to={to}",
                headers={"X-Hub-Token": token},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # Auth token is enforced on /api/regroup-preview
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            get_preview(token="wrong")
        self.assertEqual(ctx.exception.code, 403)

        for bounds in [("2026-02-30", ""), ("2026-12-11", "2026-12-10")]:
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                get_preview(*bounds)
            self.assertEqual(invalid.exception.code, 400)

        # Preview must not read prompts from logs
        orig_prompts = hub._claude_prompts
        hub._claude_prompts = lambda *_a, **_kw: self.fail("_claude_prompts called during preview")
        try:
            # Preview matches CLI digest across full range and midnight UTC+7 boundary
            for frm, to in (("", ""), ("2026-12-10", "2026-12-10"), ("2026-12-11", "2026-12-11")):
                prev = get_preview(frm, to)
                if frm == "2026-12-10":
                    self.assertEqual(prev["unknown_count"], 0)
                elif frm == "2026-12-11":
                    self.assertEqual(prev["unknown_count"], 1)  # agy-1 on 2026-12-11 (codex-main is 2025-12-11)
                else:
                    self.assertEqual(prev["unknown_count"], 2)  # codex-main and agy-1 lack estimates
        finally:
            hub._claude_prompts = orig_prompts

        for frm, to in (("", ""), ("2026-12-10", "2026-12-10"), ("2026-12-11", "2026-12-11")):
            d_brief = run_digest(frm or None, to or None, full=False)
            d_full = run_digest(frm or None, to or None, full=True)
            prev = get_preview(frm, to)
            self.assertEqual(prev["count"], len(d_brief["sessions"]))
            self.assertEqual(prev["brief_tokens"], d_brief["estimated_tokens"])
            self.assertEqual(prev["full_tokens"], d_full["estimated_tokens"])
            ids = {s["id"] for s in d_brief["sessions"]}
            self.assertNotIn("bbb", ids)
            self.assertNotIn("agent-sub1", ids)
            self.assertNotIn("codex-child", ids)
            if frm == "2026-12-10":
                self.assertEqual(ids, {"midnight"})
            elif frm == "2026-12-11":
                self.assertNotIn("midnight", ids)
                self.assertIn("agy-1", ids)
            else:
                self.assertIn("midnight", ids)

        # UI: explicit mọi project, UTC, missing estimates, keeps mode across date change, discards stale replies, disables copy on reversed dates/loading
        page, row = self.page, self.row
        page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined, configurable: true})")
        page.get_by_text("Gom nhóm lại bằng agent", exact=True).click()
        dlg = page.get_by_role("dialog")
        expect(dlg).to_be_visible()
        expect(dlg).to_contain_text("mọi project")
        expect(dlg).to_contain_text("UTC")
        expect(dlg).to_contain_text("2 phiên thiếu")

        # Select full mode, then change dates and verify --full is preserved
        dlg.locator('input[name="mode"][value="full"]').check()
        held = []
        def hold_first_preview(route):
            if "from=2026-12-10" in route.request.url and not held:
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/regroup-preview?*", hold_first_preview)
        copy_btn = dlg.get_by_role("button", name="Chép lệnh", exact=True)
        with page.expect_request(lambda r: "from=2026-12-10" in r.url):
            dlg.get_by_label("Đọc từ ngày").fill("2026-12-10")
        expect(copy_btn).to_be_disabled()
        dlg.get_by_label("Đọc đến ngày").fill("2026-12-10")
        expect(dlg).to_contain_text("1 phiên")
        expect(copy_btn).to_be_enabled()
        # Release older in-flight reply and verify newer 1-session count is kept
        held[0].fulfill(status=200, content_type="application/json", body=json.dumps({"count": 99, "brief_tokens": 99000, "full_tokens": 99000, "unknown_count": 0}))
        page.wait_for_timeout(150)
        expect(dlg).to_contain_text("1 phiên")
        expect(dlg).not_to_contain_text("99 phiên")
        page.unroute("**/api/regroup-preview?*", hold_first_preview)

        expect(dlg.locator('input[name="mode"][value="full"]')).to_be_checked()
        copy_btn.click()
        expect(dlg.locator("[readonly]")).to_have_value("/project-hub gom --from 2026-12-10 --to 2026-12-10 --full")

        # Reversed dates disable copy button and show alert
        dlg.get_by_label("Đọc từ ngày").fill("2026-12-12")
        expect(copy_btn).to_be_disabled()
        expect(dlg.get_by_role("alert")).to_be_visible()
        self.assertEqual(self.js_dialogs, [])
        self.assertEqual(self.page_errors, [])

    def test_review(self):
        page = self.page
        page.route("**/api/apply-preview", lambda r: r.fulfill(json={
            "renames": [], "moves": [], "claude_count": 2, "ide_count": 1,
            "local_count": 3, "ide_running": True}))
        page.evaluate("openApply()")
        dlg = page.locator("dialog[open]")
        for label in ("Tên ghi vào Claude Code: 2", "Chuyển nhóm chờ IDE đóng: 1", "Tên chỉ lưu tại Hub: 3"):
            expect(dlg).to_contain_text(label, timeout=1500)
        page.keyboard.press("Escape")
        page.route("**/api/regroup-preview*", lambda r: r.abort(), times=1)
        page.evaluate("openRegroup()")
        retry = dlg.get_by_role("button", name="Thử lại")
        expect(retry).to_be_visible()
        expect(dlg).not_to_contain_text("Đang tính")
        retry.click()
        expect(dlg.get_by_role("button", name="Chép lệnh")).to_be_enabled()
        expect(retry).to_be_hidden()
        page.keyboard.press("Escape")
        hub._cmd_assign(self.home, "codex-main", "A")
        mapping = self.home / "mapping.json"
        mapping.write_text(json.dumps({"agy-1": "B", "aaa": "C"}))
        with contextlib.redirect_stdout(io.StringIO()):
            hub._cmd_regroup(self.home, mapping)
        st = store.load(self.home)
        self.assertEqual(st["moves"], {"aaa": "C"})
        self.assertEqual(st["choices"]["agy-1"], "B")

    def test_navigation(self):
        # Add 55 extra files (exceeding 31 and 50 page boundary) with mixed extensions and a long filename
        extra = [self.home / f"Work/CCodex/doc-{i:03d}.md" for i in range(52)]
        extra.append(self.home / "Work/CCodex/a-report.html")
        extra.append(self.home / "Work/CCodex/z-report.html")
        extra.append(self.home / ("Work/CCodex/" + "longname_" * 10 + ".md"))
        for fp in extra:
            fp.write_text("# Doc\n", encoding="utf-8")
        with (self.home / ".claude/projects/p/aaa.jsonl").open("a", encoding="utf-8") as f:
            for idx, fp in enumerate(extra):
                f.write(json.dumps({
                    "type": "assistant",
                    "timestamp": f"2026-12-11T04:03:{idx % 60:02d}Z",
                    "message": {"id": f"ex{idx}", "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": str(fp)}}]},
                }) + "\n")
        store.update(self.home, lambda st: st["renames"].update(aaa="A" * 120 + "_phiên_dài"))
        self.srv.sync.invalidate()

        page, row = self.page, self.row
        page.reload()
        page.locator("nav button.proj", has_text="C-CodeX").click()
        row = page.locator('tr.s[data-id="aaa"]')
        expect(row).to_be_visible()

        # Table header uses Thời lượng instead of Thời gian, and Enter keeps focus on row by ID
        expect(page.locator("main th", has_text="Thời lượng")).to_be_visible()
        self.assertEqual(page.locator("main th", has_text="Thời gian").count(), 0)
        row.press("Enter")
        expect(row).to_be_focused()
        expect(page.locator("tr.d")).to_be_visible()

        # Tablist keyboard navigation: ArrowRight, Home, End, ArrowLeft, aria-controls
        over_tab = page.get_by_role("tab", name="Tổng quan")
        docs_tab = page.get_by_role("tab", name=re.compile(r"^Tài liệu"))
        links_tab = page.get_by_role("tab", name=re.compile(r"^Link"))
        over_tab.focus()
        over_tab.press("ArrowRight")
        expect(docs_tab).to_be_focused()
        expect(docs_tab).to_have_attribute("aria-selected", "true")
        ctrl_id = docs_tab.get_attribute("aria-controls")
        self.assertTrue(ctrl_id)
        expect(page.locator(f"#{ctrl_id}[role='tabpanel']")).to_be_visible()
        # Resume card is collapsed outside Tổng quan
        expect(page.locator(".resume.compact")).to_be_visible()
        expect(page.locator(".resume .said")).to_have_count(0)

        docs_tab.press("End")
        expect(links_tab).to_be_focused()
        links_tab.press("Home")
        expect(over_tab).to_be_focused()
        over_tab.press("ArrowRight")
        expect(docs_tab).to_be_focused()

        # Pin doc-051.md and search for it: pinned card stays separate AND search matches show doc-051.md
        page.locator('.item:has(.doc-name:text-is("doc-051.md")) button.pin[aria-pressed]').first.click()
        expect(page.locator('.pins .item .doc-name:text-is("doc-051.md")')).to_be_visible()
        page.keyboard.press("Control+k")
        search = page.get_by_role("searchbox")
        expect(search).to_be_focused()
        search.fill("doc-051.md")
        expect(page.locator(".pins .doc-name", has_text="doc-051.md")).to_be_visible()
        res_card = page.locator("#results section").last
        expect(res_card.locator(".doc-name", has_text="doc-051.md")).to_be_visible()
        expect(res_card).to_contain_text("1 khớp")

        # No results state
        search.fill("khong-co-ket-qua-nao-123")
        expect(page.locator("#results .empty")).to_be_visible()

        # Escape clears search only when no dialog is open
        page.get_by_text("Gom nhóm lại bằng agent", exact=True).click()
        expect(page.get_by_role("dialog")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(search).to_have_value("khong-co-ket-qua-nao-123")
        page.keyboard.press("Escape")
        expect(search).to_have_value("")

        # Pagination (>31 and >50 files), extension filter, sort by name, session title visible
        expect(res_card.locator(".item")).to_have_count(50)
        page.get_by_role("button", name="Tải thêm", exact=True).click()
        expect(page.get_by_role("button", name="Tải thêm", exact=True)).to_have_count(0)
        expect(res_card.locator(".item").first).to_contain_text("_phiên_dài")
        self.assertGreater(res_card.locator(".item").count(), 50)

        page.get_by_label("Sắp xếp tài liệu").select_option("name")
        expect(res_card.locator(".doc-name").first).to_have_text("a-report.html")
        page.get_by_label("Lọc đuôi file").select_option(".html")
        expect(res_card.locator(".doc-name")).to_have_count(2)
        page.get_by_label("Lọc đuôi file").select_option("")

        # Switching project clears search
        search.fill("doc-001")
        page.locator("nav button.proj", has_text="Web / Dojo").click()
        expect(search).to_have_value("")

        # Switch back to C-CodeX Tổng quan and check 390, 820, 1100, 1101px have no overflow and sessions come before pins on <=1100
        page.locator("nav button.proj", has_text="C-CodeX").click()
        page.get_by_role("tab", name="Tổng quan").click()
        for w in (390, 820, 1100, 1101):
            page.set_viewport_size({"width": w, "height": 844})
            over = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            self.assertLessEqual(over, 0, f"horizontal overflow at {w}px: {over}")
            if w <= 1100:
                sess_y = page.locator("main .grid > section.card").bounding_box()["y"]
                pins_y = page.locator("main .pins").bounding_box()["y"]
                self.assertLess(sess_y, pins_y, f"pins rendered above sessions at {w}px")

        self.assertEqual(self.js_dialogs, [])
        self.assertEqual(self.page_errors, [])

    def test_motion(self):
        page, row = self.page, self.row
        page.emulate_media(reduced_motion="reduce")
        row.press("Enter")
        expect(row.locator("[data-chevron]")).to_have_css("transition-duration", "0s")
        expect(page.get_by_role("tab", name="Tổng quan")).to_have_css("transition-duration", "0s")

        # Check no-preference motion durations, drawer rapid open-close-open, Esc order, pin flash
        page.emulate_media(reduced_motion="no-preference")
        expect(row.locator("[data-chevron]")).to_have_css("transition-duration", "0.14s")
        expect(page.get_by_role("tab", name="Tổng quan")).to_have_css("transition-duration", "0.18s")

        # Pinning highlights newly pinned item for 600ms without animating unrelated rows
        pin_btn = page.locator('tr.d button.pin[aria-pressed]').first
        pin_btn.click()
        expect(page.locator(".pins .item.pin-flash")).to_be_visible()
        expect(page.locator(".pins .item.pin-flash")).to_have_css("animation-duration", "0.6s")

        # Rapid open-close-open on viewer drawer preserves focus and Esc closes drawer before viewer
        doc_btn = page.locator("tr.d .doc-name").first
        doc_btn.click()
        viewer = page.locator("dialog.viewer")
        expect(viewer).to_be_visible()
        expect(viewer.locator("iframe")).to_be_visible()
        drawer_btn = viewer.get_by_role("button", name="Danh sách file", exact=True)
        drawer_btn.click()
        drawer_btn.click()
        drawer_btn.click()
        expect(viewer.locator(".vdrawer:not([hidden])")).to_be_visible()
        expect(viewer.locator('.vdrawer button[aria-current="true"]')).to_be_focused()
        page.keyboard.press("Escape")
        expect(viewer.locator(".vdrawer[hidden]")).to_be_attached()
        expect(drawer_btn).to_be_focused()
        expect(viewer).to_be_visible()
        page.keyboard.press("Escape")
        expect(viewer).to_have_count(0)

        # Desktop screenshot
        screens = self.home / "screens"
        screens.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screens / "motion_desktop.png"))

        # Touch target size >= 44px on touch devices and mobile screenshot without overflow
        touch_ctx = self.browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
        try:
            tp = touch_ctx.new_page()
            tp.goto(self.url)
            tp.locator("nav button.proj", has_text="C-CodeX").click()
            tp.locator('tr.s[data-id="aaa"]').click()
            for sel in ('tr.d button[title="Chép đường dẫn"]', 'tr.d button.pin[aria-pressed]'):
                box = tp.locator(sel).first.bounding_box()
                self.assertGreaterEqual(box["width"], 44, sel)
                self.assertGreaterEqual(box["height"], 44, sel)
            tp.get_by_role("tab", name=re.compile(r"^Link")).click()
            link_copy = tp.locator("#results .item button", has_text="Chép").first.bounding_box()
            self.assertGreaterEqual(link_copy["width"], 44)
            self.assertGreaterEqual(link_copy["height"], 44)
            self.assertLessEqual(tp.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
            tp.screenshot(path=str(screens / "motion_mobile.png"))
        finally:
            touch_ctx.close()

        self.assertEqual(self.js_dialogs, [])
        self.assertEqual(self.page_errors, [])

    def test_live_dot_and_last_turn_docs(self):
        from datetime import datetime, timezone
        import time

        now = time.time()
        live_iso = datetime.fromtimestamp(now - 20, timezone.utc).isoformat()
        early_md = self.home / "Work/CCodex/earlier-turn.md"
        latest_md = self.home / "Work/CCodex/latest-turn.md"
        early_md.write_text("# Earlier\n", encoding="utf-8")
        latest_md.write_text("# Latest\n", encoding="utf-8")

        live_log = self.home / ".claude/projects/p/live-ui.jsonl"
        write_jsonl(
            live_log,
            [
                {
                    "type": "user",
                    "timestamp": datetime.fromtimestamp(now - 120, timezone.utc).isoformat(),
                    "cwd": str(self.home / "Work/CCodex"),
                    "message": {"content": "Lượt trước"},
                },
                {
                    "type": "assistant",
                    "timestamp": datetime.fromtimestamp(now - 110, timezone.utc).isoformat(),
                    "message": {
                        "id": "m_early",
                        "model": "claude-sonnet-4-6",
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": 20, "output_tokens": 10},
                        "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": str(early_md)}}],
                    },
                },
                {
                    "type": "user",
                    "timestamp": live_iso,
                    "message": {"content": "Lượt mới nhất"},
                },
                {
                    "type": "assistant",
                    "timestamp": live_iso,
                    "message": {
                        "id": "m_last",
                        "model": "claude-sonnet-4-6",
                        "stop_reason": "tool_use",
                        "usage": {"input_tokens": 20, "output_tokens": 10},
                        "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": str(latest_md)}}],
                    },
                },
            ],
        )
        os.utime(live_log, (now, now))
        self.srv.sync.invalidate()

        page = self.page
        page.goto(self.url)
        page.locator("nav button.proj", has_text="C-CodeX").click()

        # Live dot renders in session row and resume banner, respecting reduced-motion
        sess_dot = page.locator('tr.s[data-id="live-ui"] .live-dot')
        expect(sess_dot).to_be_visible()
        expect(page.locator(".resume .live-dot")).to_be_visible()
        expect(page.locator(".resume .live-label")).to_contain_text("Đang làm việc")
        expect(page.locator(".resume").get_by_text("Chép lệnh mở lại", exact=True)).to_have_count(0)

        page.emulate_media(reduced_motion="no-preference")
        anim_name = sess_dot.evaluate("el => getComputedStyle(el, '::before').animationName")
        self.assertEqual(anim_name, "live-pulse")
        page.emulate_media(reduced_motion="reduce")
        anim_reduced = sess_dot.evaluate("el => getComputedStyle(el, '::before').animationName")
        self.assertEqual(anim_reduced, "none")

        # Only the latest-turn document shows inside Làm tiếp từ đây, and clicking it opens the viewer
        expect(page.locator(".resume .resume-doc", has_text="latest-turn.md")).to_be_visible()
        expect(page.locator(".resume .resume-doc", has_text="earlier-turn.md")).to_have_count(0)
        page.locator(".resume .resume-doc", has_text="latest-turn.md").click()
        expect(page.locator("dialog.viewer")).to_be_visible()
        expect(page.locator("dialog.viewer .vhead")).to_contain_text("latest-turn.md")
        page.locator("dialog.viewer").get_by_role("button", name="Đóng", exact=True).click()
        expect(page.locator("dialog.viewer")).to_have_count(0)

        self.assertEqual(self.js_dialogs, [])
        self.assertEqual(self.page_errors, [])


if __name__ == "__main__":
    unittest.main()
