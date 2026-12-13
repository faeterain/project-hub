import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import server
import store
from tests.fake_home import make_home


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


if __name__ == "__main__":
    unittest.main()
