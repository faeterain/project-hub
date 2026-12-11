"""Browser check of page.html against a real server on a fake home. Run: python3 -m tests.ui_check <screenshot dir>"""
import json, shutil, sys, tempfile, threading
from pathlib import Path

from playwright.sync_api import sync_playwright

import server, store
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
    assert alerts and page.locator("dialog.viewer").count() == 1, "a failed open must keep the viewer and say why"
    assert not errors, errors
    page.close()
    print("slides ok")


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
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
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
            check_slides(browser, url, decks, opened, out)
            browser.close()
        srv.shutdown()
    print("UI check passed")


if __name__ == "__main__":
    main(sys.argv[1])
