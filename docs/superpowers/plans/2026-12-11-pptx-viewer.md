# PowerPoint Viewer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** `.pptx` opens as scrolling slides in the web viewer, with Quick Look as fallback, and "Mở bằng app" closes the viewer.

**Architecture:** The server builds a cache dir holding `slides.html`, `pptx-renderer.js` and `deck.pptx`. The page runs in the existing sandboxed iframe and reports `ok` or `failed` to the main page with `postMessage`; on `failed` or after 20 s the main page asks `/api/view` again with `fallback: true`.

**Tech Stack:** Python 3 stdlib, vendored `@aiden0z/pptx-renderer` 1.4.0 browser ES build, Playwright for `tests/ui_check.py`.

**Spec:** `docs/superpowers/specs/2026-12-11-pptx-viewer-design.md`

**Routing:** Claude implements, Codex reviews read-only, Claude fixes and signs off.

## Global Constraints

- No third-party Python packages at runtime. No network at view time. Library code is not modified.
- Only `slides.html` gets `connect-src <view prefix>deck.pptx` and `blob:` in `img-src`/`font-src`. Every other kind keeps `connect-src 'none'`.
- `Access-Control-Allow-Origin: null` only for `pptx-renderer.js` and `deck.pptx` of a slides cache dir.
- 50 MB limit unchanged. UI text is Vietnamese. Commit messages short, no co-author line.

## Review Focus

1. A deck the library cannot parse: Quick Look version appears with the note, never a blank frame.
2. Both renderers fail: "Không xem được", and "Mở bằng app" still works.
3. Viewer closed while a deck is still loading: no fallback request fires afterwards.
4. "Mở bằng app" fails (file deleted): the viewer stays open and the error shows.
5. A message from any other window must not trigger the fallback.

---

### Task 1: Server builds and serves the slides view

**Files:**
- Create: `vendor/pptx-renderer/{pptx-renderer.js,LICENSE,THIRD_PARTY_NOTICES.md,licenses/}`, `slides.html`
- Modify: `preview.py`, `server.py`
- Test: `tests/test_preview.py`

**Interfaces:**
- `preview.build_preview(home, fp, quicklook=None, to_png=None, fallback=False) -> (cache_dir, kind, name)`; `.pptx` gives `("slides", "slides.html")`, or `("office", "Preview.html")` when `fallback`. Cache key is `path|mtime_ns|size|kind`.
- `preview.cors_for(cache_dir: Path, rel_name: str) -> str | None`
- `POST /api/view {"path": str, "fallback": true?}`
- `slides.html` posts `{pptx: "ok"}` or `{pptx: "failed"}` to `parent`.

- [ ] Write failing tests: pptx gives `slides`; its CSP has `connect-src {prefix}deck.pptx;` and `data: blob:`; `deck.pptx` and `pptx-renderer.js` carry the CORS header and `slides.html` does not; other kinds carry neither; slides then fallback for the same file both return 200 with different tickets. Move the attachment-rewrite test to `fallback: true`.
- [ ] Run `python3 -m unittest tests.test_preview` and see them fail.
- [ ] Implement. Re-run: all pass.
- [ ] Commit `Serve PowerPoint as slides with Quick Look fallback`.

### Task 2: Main page handles the slides view and closes on "Mở bằng app"

**Files:**
- Modify: `page.html` (`openViewer`, `changeOpen`)
- Create: `tests/fixtures/two_slides.pptx`
- Test: `tests/ui_check.py`

**Interfaces:** consumes Task 1's `kind === "slides"` and the two messages.

- [ ] Add failing browser checks: fixture shows its slide text; the frame cannot read `parent.TOKEN`; a broken deck shows "Đang xem bản dự phòng" (fake Quick Look); a message from the main window does nothing; closing during load causes no later `/api/view`; "Mở bằng app" calls the opener and removes the dialog; when open fails the dialog stays.
- [ ] Run `python3 -m tests.ui_check <dir>` and see them fail.
- [ ] Implement. Fallback only when `event.source` is this dialog's frame; timer 20000 ms; both removed in `dlg.onclose`. "Mở bằng app" closes the dialog only after `/api/open` succeeds.
- [ ] Re-run: passes. Commit `Show slides in viewer; close it when opening in app`.

### Task 3: Verify on real files, review, run

- [ ] Open every real deck under 50 MB through a hub server; record which show slides, which fall back, which fail.
- [ ] On the heaviest deck measure tab memory while open and after "Đóng".
- [ ] List typefaces that are neither embedded nor installed; extend the `@font-face` map only if text breaks.
- [ ] Codex review of the diff; fix real findings; full test run.
- [ ] Restart the server on 8765.
