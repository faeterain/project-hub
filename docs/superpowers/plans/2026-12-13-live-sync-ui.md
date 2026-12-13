# Live sync UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The page follows agent sessions by itself without disturbing a reader, the document viewer gets full screen and a file drawer, the sidebar gets collapsible folders, and the page stops loading everything at once.

**Architecture:** `page.html` (one file, inline vanilla JS, no build step) polls `/api/version` every 5 s. Idle: it re-renders in place. Reading: it keeps the DOM and shows one toast. Server additions are small (`/api/file-stamp`, `/api/folder`, `/api/meta`). The backend plan is done: `_is_allowed_doc` reads `sync.current()`, `/api/session/<id>` returns `files`, `urls` and `summaries`, `/api/docs` takes `old=0|1` and returns `old_total`, list items carry `session_id`, summaries carry `n_drafts`. The last task moves the page from `/api/data` to the paginated endpoints built by the backend plan.

**Tech Stack:** Vanilla JS in `page.html`, Python stdlib server, Playwright (already used by `tests/ui_check.py`).

**Spec:** `docs/superpowers/specs/2026-12-13-live-sync-design.md` (sections 5 to 8, 10). Backend plan: `docs/superpowers/plans/2026-12-13-live-sync-backend.md`, which must be finished first (needs `/api/version`, `/api/changes`, `/api/sessions`, `/api/session/<id>`, `/api/docs`, `/api/links`, `SyncState.invalidate`).

## Global Constraints

- No new dependency, no build step, no external network or font. UI text is Vietnamese.
- Tests: `cd ~/Work/project-hub && python3 -m unittest discover -s tests -t .` and `python3 -m tests.ui_check <screenshot dir>` (prints `UI check passed`). Each UI task adds checks to `tests/ui_check.py`. Checks change server data with `store.update` plus `srv.sync.invalidate()` (a log append waits for the build throttle and makes a check flaky), and wait with selectors, not fixed sleeps.
- Every `/api/` route except `/api/ping` needs header `X-Hub-Token`. A document may only be touched if `server._Handler._is_allowed_doc(path)` allows it.
- Accessibility: every new control is a real `button` (or `select`) with a text or `aria-label`, reachable and operable by keyboard, `:focus-visible` kept. Toasts use `role="status"`. Text contrast at least 4.5:1 (the existing check in `ui_check.py` enforces this).
- Small screens (`max-width:760px`) keep working: sidebar is a horizontal row, viewer dialog is full width.
- Keep existing user-visible behaviour: pins, rename, move, regroup, apply, filters, resume button, open in app.
- Code comments: short English, no semicolons. Commit messages: short, no `Co-Authored-By`, no "Generated with" footer. Branch `viewer`.
- Decisions made by the plan author, change only with the owner: sessions are NOT paginated in the UI (all summaries, about 101 KB, are loaded and kept fresh through `/api/changes`), the Docs and Links tabs and per-session file lists ARE paginated with a "Tải thêm" button. Full screen = class `fs` on the dialog plus the Fullscreen API when available.

## Review Focus

- A sync arrives while a document is open, a session is expanded, the search box has focus, or the pointer is on the session list: nothing moves or closes.
- Esc inside full screen leaves full screen only. A second Esc closes the viewer.
- Dragging a project onto a folder that was collapsed or deleted meanwhile, and dropping onto itself: no error, no duplicate membership (a project is in at most one folder).
- `localStorage` unavailable or holding junk: page still loads, folders default to expanded.
- A folder or project with a very long name, and zero folders: layout holds, no empty folder chrome.

---

## File Structure

- `page.html` (modify): all UI. Add clearly separated blocks: `// ---- sync`, `// ---- toast`, `// ---- viewer`, `// ---- folders`.
- `server.py` (modify): `/api/file-stamp`, `/api/folder`, `/api/meta`.
- `preview.py`, `slides.html` (modify, Task 3): forward Escape out of the document frame.
- `store.py` (modify): `folders` key.
- `build.py` (modify): include `folders` in the data dict.
- `listing.py` (modify, Task 7): `pinned_files`.
- Tests: `tests/test_server.py`, `tests/test_store.py` (create if absent), `tests/ui_check.py`.

### Task 1: Version polling, reading state and toast

**Files:**
- Modify: `page.html`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `GET /api/version` -> `{version, stale}` (versions start near 1.8e12 and are only compared with `!=`), `GET /api/data` -> data plus `version`. Existing page functions `load()`, `render()`, `api()`, `change()`, `state`, `DATA`, `openViewer`.
- Produces (globals in `page.html`):
  - `var dataVersion` (set from the loaded response), `var pendingData = null`, `var dragging = false`, `var POLL_MS = window.HUB_POLL_MS || 5000` (`HUB_POLL_MS` exists for the checks).
  - `function isReading(): boolean`, computed live with no stored hover flag: a `dialog[open]` exists, or `state.open !== null`, or `dragging`, or `main.querySelector("table:hover, .item:hover")`, or the focused element is an `input` or `select` inside `main` (a redraw would break Vietnamese IME composition and close pickers).
  - `function applyData(data)` assigns `DATA`, `projects`, `pins`, `pending`, `warnings`, keeps `state.project` valid, then re-renders preserving `window.scrollY`, `nav.scrollTop` and `nav.scrollLeft`, search value, focus and caret, `state.open`, and whether the Docs tab "Cũ" `<details>` is open (`state.oldOpen`).
  - `function startSync()`: every `POLL_MS`, skip when `document.hidden` or a tick is already running. A tick fetches `/api/version`; when `version != dataVersion` it fetches `/api/data`, drops the reply if `load()` ran meanwhile (sequence counter), then `isReading()` ? keep it in `pendingData` and `showToast("Có cập nhật mới", [{text:"Cập nhật", on: flushPending}], "hub")` : `applyData`. Every tick ends with `maybeFlush()`. `visibilitychange` to visible runs a tick, it never applies by itself.
  - `function flushPending()` applies `pendingData` and hides the hub toast (the button). `function maybeFlush()` = `pendingData && !isReading()` then `flushPending()`, also called from the viewer `close` event and when a session row collapses.
  - `load()` (first load and after the user's own `change()`) applies at once, clears `pendingData`, hides the hub toast, sets `dataVersion`.
  - `stale: true` adds the line "Hub không làm mới được dữ liệu, đang hiện bản cũ." to the `.note` warnings area without redrawing the rest, `stale: false` removes it.
  - Fetch errors during a tick are silent, except HTTP 403 (the hub restarted and has a new token): stop polling and `showToast("Hub đã khởi động lại", [{text:"Tải lại trang", on: location.reload}], "restart")`.
  - `function showToast(text, actions: {text, on}[], kind: "hub"|"doc"|"restart")` and `function hideToast(kind)`: one `div#toast[role=status]` fixed bottom-right with a close button "Đóng thông báo", styled with `--panel`, `--line`, `--text`. It is mounted inside `document.querySelector("dialog[open]") || document.body`, because a modal dialog makes everything outside it inert and hidden behind it. When a dialog closes, a hub or restart toast moves back to `body` and a doc toast is removed. A "hub" toast never replaces a "doc" or "restart" toast (`pendingData` is still kept).
  - `function getSessionFiles(s): Promise<file[]>` returns `Promise.resolve(s.files)` and `getSessionUrls(s)` likewise. Only the expanded session row (and the drawer, Task 4) use them (Task 7 swaps their bodies). `render()` and `collect()` stay synchronous over `DATA`, Task 7 replaces the project-wide views with `/api/docs` and `/api/links`.

- [ ] **Step 1: Write the failing check** `check_sync(browser, url, home, srv, out)`: in `tests/ui_check.py` call `srv.sync.start()` after `make_server` and `srv.sync.stop()` before `shutdown`, set `page.add_init_script("window.HUB_POLL_MS = 300")`. Cases: (a) idle: new data appears with no reload and no toast; (b) expanded session: toast "Có cập nhật mới", row still expanded, `scrollY` and search value unchanged, "Cập nhật" applies and the row stays expanded; (c) only the search box focused: toast, the same input node, focus kept; (d) pointer over the session table: no redraw, moving the pointer away applies by itself; (e) viewer open: the toast is inside the dialog and clickable, a `visibilitychange` does not apply, closing the viewer while a session is expanded does not apply until the row collapses; (f) `nav.scrollTop` kept across an apply; (g) `build.build_data` patched to raise: the stale line appears, then disappears after recovery; (h) `srv.token` changed: the restart toast appears.
- [ ] **Step 2: Run `python3 -m tests.ui_check <dir>`, expect FAIL** at (a).
- [ ] **Step 3: Implement** the interfaces above and start `startSync()` once after the first `load()`.
- [ ] **Step 4: Run the check, expect `UI check passed`.** Also run the unit tests.
- [ ] **Step 5: Commit** `git add page.html tests/ui_check.py && git commit -m "Poll for new data and show a toast while reading"`.

### Task 2: Viewer detects the open document changing on disk

**Files:**
- Modify: `server.py`, `page.html`, `tests/test_server.py`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `showToast(..., "doc")`, `POLL_MS` (Task 1).
- Produces: `GET /api/file-stamp?path=<abs path>` -> `{"mtime_ns": int, "size": int}`; 404 `{"error": "Không tìm thấy file trong danh sách"}` when `_is_allowed_doc` rejects or the file is missing; token required. While there, remove the dead `sync is None` fallback in `_is_allowed_doc` and the then unused `last_data` / `data_lock`.
- Produces in `page.html`: inside `openViewer(f)` a `POLL_MS` timer (cleared in `dlg.onclose`) comparing `/api/file-stamp` with the stamp taken when the document loaded. On change: `showToast("Tài liệu đã đổi", [{text:"Tải lại", on: reload}], "doc")`, not repeated for a stamp the user dismissed. `reload` calls `stopWaiting()`, removes `.vnote`, re-runs `load(false)` under a load sequence guard (an older `/api/view` reply must not overwrite a newer one) and takes a new stamp. Never reloads by itself. A failed stamp request is silent.

- [ ] **Step 1: Write failing server tests** `test_file_stamp_returns_mtime_and_size`, `test_file_stamp_unlisted_is_404`, `test_file_stamp_requires_token`.
- [ ] **Step 2: Write the failing check** `check_viewer_stale(browser, url, home, srv, out)`: open a listed `.md`, rewrite the file: toast "Tài liệu đã đổi" shows inside the dialog, the iframe `src` is unchanged until "Tải lại" is clicked, then the new content shows. A data version bump at the same time does not replace the toast. Reloading a deck that fell back to Quick Look removes `.vnote`. After closing the viewer no more `/api/file-stamp` requests are made.
- [ ] **Step 3: Run both, expect FAIL.**
- [ ] **Step 4: Implement** the route (reuse `_is_allowed_doc`, `os.stat`) and the viewer timer.
- [ ] **Step 5: Run unit tests and `ui_check`, expect pass.**
- [ ] **Step 6: Commit** `git add server.py page.html tests/test_server.py tests/ui_check.py && git commit -m "Tell the reader when the open document changed"`.

### Task 3: Viewer full screen

**Files:**
- Modify: `page.html`, `preview.py`, `slides.html`, `tests/ui_check.py`, `tests/test_preview.py`

**Interfaces:**
- Produces in `openViewer(f)`: header button `Toàn màn hình` (hidden at `max-width:760px`, where the viewer already fills the screen) calling `enterFs()`. `enterFs()` adds class `fs`, calls `dlg.requestFullscreen()` when `document.fullscreenEnabled` (errors ignored) and moves focus to the dialog (`dlg.tabIndex = -1; dlg.focus({preventScroll:true})`), otherwise the focused button keeps the header revealed. `exitFs()` removes `fs` and leaves browser full screen if active. A `fullscreenchange` listener removes `fs` when the browser leaves by itself.
- CSS: `dialog.viewer.fs { margin:0; inset:0; width:100vw; height:100dvh; max-width:none; border:0; border-radius:0 }`. In `fs` the `.vhead` is `position:absolute` at the top with a panel background, translated out of view, so `.vbody` starts at y=0. It slides in on `.vtop:hover`, `.vhead:hover` or `:focus-within`. `.vtop` is a **16 px** strip (the spec says 48 px, which covers the PDF viewer's toolbar). Under `(hover:none)` the header stays visible. The revealed header has an `X` button (`aria-label="Thoát toàn màn hình"`) calling `exitFs()`.
- `function escapeStep(): boolean` closes the innermost layer and returns true: the file drawer if open (Task 4), else full screen. It is called from the dialog's `keydown` (Escape) and from its `cancel` event, with `preventDefault()` when true. A `cancel` within 150 ms after `fullscreenchange` removed `fs` is prevented too, so one Esc never closes the viewer.
- Keys typed inside the document frame never reach the page. The hub's own renders (markdown and text in `preview.py`, `slides.html`) post `{hubKey: "Escape"}` to the parent. `openViewer` accepts it only when `e.source` is the current frame's window, then runs `escapeStep()`, else closes. The preview cache key gains a renderer version so cached renders are rebuilt. HTML and PDF files are not touched, the `X` button and the header buttons cover them.

- [ ] **Step 1: Write the failing check** `check_fullscreen(browser, url, home, out)`: open a document, click `Toàn màn hình`: class `fs`, dialog box equals the viewport, `.vbody` top is 0, the header is out of view before the mouse moves. Move to y=5: `X` is visible. Escape: not `fs`, dialog open, `document.fullscreenElement` null. Escape again: closed. Enter again and leave with `X`. Click inside a markdown frame, press Escape: leaves `fs`; again: closes. A deck keeps its iframe `src` across enter and leave. Add `test_rendered_markdown_forwards_escape` to `tests/test_preview.py`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run unit tests and `ui_check`, expect pass.** If headless Chromium refuses `requestFullscreen`, the `fs` class path alone must still satisfy the check.
- [ ] **Step 5: Commit** `git add page.html preview.py slides.html tests && git commit -m "Add full screen to the document viewer"`.

### Task 4: File drawer on the left of the viewer

**Files:**
- Modify: `page.html`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `getSessionFiles(s)` (Task 1), `sessions(p)`, `state.project`, `escapeStep()` (Task 3), the load sequence guard (Task 2).
- `collect()` also sets `session_id` on each item (same name as the server). `openViewer(f, sessionId)`: the owning session is `sessionId`, else `f.session_id`, else the newest session listing the path.
- Produces in `openViewer`: `.vedge` (16 px strip on the left edge of `.vbody`, which is `position:relative`) and `.vdrawer` (width `min(320px, 100%)`, over the document). `mouseenter` on `.vedge` or `.vdrawer` opens it and cancels the close timer, `mouseleave` closes after 300 ms. A header button `Danh sách file` (`aria-expanded`) toggles it (keyboard and small-screen path); opening by button moves focus to the current item, closing with Escape returns focus to the button.
- `function buildDrawer(project, currentPath, sessionId): HTMLElement`: the project's sessions newest first as `<details>` (title, time, file count), sessions with no file to show (respecting `state.showDraft`) left out. If the date or tool filter hides the owning session, list the project unfiltered. Only the owning block is open, its file marked `aria-current="true"`. Opening a block loads `getSessionFiles(s)` once.
- `function switchDoc(f, sessionId)`: sets the viewer's current file (used by "Mở bằng app", reload and the stamp), bumps the load sequence, `stopWaiting()`, removes `.vnote` and the doc toast, updates the title, short path, dialog `aria-label`, `aria-current` and the stamp, then loads. The dialog stays open.

- [ ] **Step 1: Write the failing check** `check_drawer(browser, url, home, out)`, two sessions in one project with different files: move the mouse to `(box.x + 4, box middle)` of the dialog box: the drawer lists both with the current file marked. Click the other session's file: title changes, dialog stays, "Mở bằng app" opens the **new** file. Two quick clicks show the last one. Switching from a Quick Look fallback deck to a `.md` leaves no `.vnote`. Moving away hides the drawer, the header button opens it without hover, Escape closes only the drawer. In full screen: Escape closes the drawer, then leaves full screen, then closes. At 390 px the button works and the drawer does not exceed the viewport.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `ui_check`, expect pass.**
- [ ] **Step 5: Commit** `git add page.html tests/ui_check.py && git commit -m "Add a per-session file drawer to the viewer"`.

### Task 5: Folders on the server

**Files:**
- Modify: `store.py`, `build.py`, `server.py`
- Test: `tests/test_store.py` (create if missing), `tests/test_server.py`

**Interfaces:**
- Produces: `store._empty()` gains `"folders": []`; each folder is `{"id": str, "name": str, "projects": [str]}`, `id` is `uuid.uuid4().hex[:8]`. `store.load` already keeps typed keys, so old `data.json` files load with `folders == []`.
- Produces: `build.build_data` returns `"folders": st["folders"]`.
- Produces: `POST /api/folder` with body `{"op": ...}`:
  - `{"op":"create","name":str}` -> `{"id": str}`; name stripped, 1 to 60 chars, case-insensitive duplicate names rejected with 400.
  - `{"op":"rename","id":str,"name":str}` -> `{"ok":true}`; same name rules as `create`, the folder's own name in another case is allowed; unknown `id` gives 404.
  - `{"op":"delete","id":str}` -> `{"ok":true}`; deletes only the folder, never a project; unknown `id` gives 404.
  - `{"op":"assign","project":str,"folder_id":str|null}` -> `{"ok":true}`; removes the project from every folder first (a project is in at most one), then appends it to the target when `folder_id` is not null. Unknown `folder_id` gives 404, empty or over 120 char `project` gives 400.
  - Every successful op calls `sync.invalidate()`, a rejected op changes nothing and does not. Invalid body, unknown `op` or a wrong value type gives 400.

- [ ] **Step 1: Write failing tests**: `test_load_old_store_has_empty_folders`, and in `tests/test_server.py` `test_folder_create_rename_delete`, `test_folder_assign_moves_between_folders`, `test_folder_assign_null_removes_membership`, `test_folder_duplicate_name_rejected`, `test_folder_unknown_id_404` (rename, delete, assign), `test_folder_rename_validation` (empty, over 60, duplicate, own name in another case), `test_folder_bad_types_400`, `test_folder_ops_bump_version` (rejected ops do not), `test_data_contains_folders`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** with `store.update` so each op is atomic under the store lock.
- [ ] **Step 4: Run all unit tests, expect pass.**
- [ ] **Step 5: Commit** `git add store.py build.py server.py tests && git commit -m "Store sidebar folders and add the folder API"`.

### Task 6: Folders in the sidebar

**Files:**
- Modify: `page.html`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `folders` in the data (Task 5), `change("/api/folder", body)`, `dragging` (Task 1).
- Produces in `page.html`:
  - `var folders = []` filled in `applyData`.
  - `function collapsedFolders(): string[]` reads `localStorage["hub.folders.collapsed"]` (JSON array, any failure returns `[]`), `function setCollapsed(id, on)` writes it (errors ignored).
  - `render()` builds the nav as folder groups, then ungrouped projects. Project names in a folder that are not in `projects` are not drawn. Markup never nests buttons: `div.proj-row` holds `button.proj` (`draggable="true"`) and a sibling move button (`⋯`, `aria-label="Chuyển vào thư mục"`); `div.folder-head` holds the toggle `button` (`aria-expanded`, chevron, name, total sessions) and a sibling menu button. `nav button:has-text('C-CodeX')` keeps working.
  - The folder that holds `state.project` is shown open through an in-memory override set on first load and on project change, cleared when the user toggles that folder, so the toggle always reacts. The stored state is not changed by the override.
  - Empty folders show a muted "Trống". `+ Thư mục` sits beside `+ Nhóm mới`, asks a name through `prompt`, then `change("/api/folder", {op:"create", name})`.
  - Drag and drop (HTML5): the whole folder container and the ungrouped area are drop targets with a highlight class. The ungrouped area keeps `min-height:36px` even when empty. `dragleave` removes the highlight only when `!target.contains(e.relatedTarget)`; `dragend` and `drop` clear all. `dragging` is true from `dragstart` to `dragend`. Dropping posts `{op:"assign", project, folder_id}` (`null` for ungrouped); dropping on its own folder posts nothing. A 404 (folder deleted elsewhere) reloads the data without an `alert`.
  - Keyboard and touch path: the move button opens a `dialog` with a `select` of folders plus "Không thư mục" and "Thư mục mới…", then posts the same `assign`. The folder menu button offers `Đổi tên` and `Xóa thư mục` in the same dialog style, delete asks to confirm.
- CSS: nested projects indented 12 px, long names use `.clip`. At `max-width:760px` folder heads are chips in the horizontal row and their projects expand inline (`.folder { display:flex; flex:none }`), `.newgroup { width:auto; flex:none }`.

- [ ] **Step 1: Write the failing check** `check_folders(browser, url, home, out)`: create `Công việc`, `drag_to` the first project onto it: shown under the folder and in `folders[0].projects`. Collapse, reload: still collapsed; the folder of the current project shows open yet its toggle still collapses it. Junk in `localStorage`: page loads, expanded. Put every project into folders, then drag one out onto the empty ungrouped area. Drop onto its own folder: no request. Delete the folder server-side mid-drag: no `alert`. Move by keyboard, rename, cancel a delete, confirm a delete: the project returns to the ungrouped list. A 60 character name causes no horizontal overflow, contrast stays 4.5:1, at 390 px chips render and expand.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `ui_check` and unit tests, expect pass.**
- [ ] **Step 5: Review the UI** with the `ui-ux-pro-max` skill on screenshots of the sidebar (desktop and mobile), full screen and the drawer, and fix findings that are real (target size at least 24 px, focus order, contrast).
- [ ] **Step 6: Commit** `git add page.html tests/ui_check.py && git commit -m "Add collapsible folders to the sidebar"`.

### Task 7: Move the page onto the paginated endpoints

**Files:**
- Modify: `server.py`, `listing.py`, `page.html`, `tests/test_listing.py`, `tests/test_server.py`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `/api/sessions`, `/api/session/<id>` (`files`, `urls`, `summaries`), `/api/docs` (`old`, `old_total`), `/api/links`, `/api/changes` (`reset`).
- Produces: `listing.pinned_files(data: dict) -> list[dict]`: for each pin `{project, path}` the newest (`at`) copy of the file across sessions, with `project` set to the **pin's** project, plus `session` and `session_id`; pins whose file is not listed are skipped. `GET /api/meta` (token) -> `{"version", "projects", "pins", "pinned", "folders", "pending", "warnings"}`.
- Produces in `page.html`:
  - `loadAll()` replaces the `/api/data` call (also after `change()`): `/api/meta`, then pages of `/api/sessions?limit=200` until `next_cursor` is null; `DATA` sorted by `end`, newest first; clears the per-session cache.
  - Sync (Task 1) on a different version: `/api/changes?since=<dataVersion>`. `reset: true` or more than 20 changed ids: `loadAll()`. Otherwise fetch `/api/session/<id>` per changed id, replace **all** `DATA` entries of that id with its `summaries`, drop `removed`, re-sort by `end`, refetch `/api/meta`, then apply under the same reading rule.
  - Any paginated walk whose pages return a different `version` restarts.
  - `getSessionFiles(s)` / `getSessionUrls(s)` fetch `/api/session/<id>`, cached in a `Map`, dropped when the id is in `changed` or `removed`. A cached value renders at once.
  - Session table "File" column: `showDraft ? n_files : n_files - n_drafts`.
  - Overview "Tài liệu mới nhất": `/api/docs?old=0&limit=20` with the current filters, "Xem tất cả N" uses `total`. Header and tab counts come from `total` of `/api/docs` and `/api/links` **without** `q`. Both are refetched when filters, project or version change.
  - Docs tab: "Mới nhất" pages `old=0` with `Tải thêm`; "Cũ (`old_total` file)" loads `old=1` when opened, with its own `Tải thêm`. Links tab pages `/api/links`. Pinned card renders `pinned`.
  - Search is debounced 150 ms with a sequence counter so a late reply never overwrites a newer query.
- `/api/data` stays in the server for a release but no page code calls it.

- [ ] **Step 1: Write failing tests**: `test_pinned_files_skips_unlisted`, `test_pinned_files_uses_pin_project_and_newest_copy` in `tests/test_listing.py`, `test_meta_endpoint_shape` in `tests/test_server.py`.
- [ ] **Step 2: Write the failing check** `check_paginated(browser, url, home, srv, out)`: no request to `/api/data`; Overview shows "Tài liệu mới nhất" and non-zero counts on first load; a project with over 50 files shows 50 and `Tải thêm` adds the rest without duplicates, "Cũ" count and the draft toggle stay right; expanding a session loads once (wait for `.doc-name`); a data change fetches only `/api/changes`, the changed session and `/api/meta`; a newly logged document opens (200); "Đánh dấu cũ" refreshes the expanded session; opening the drawer from a Docs-tab file opens the right session with one `/api/session/<id>` request; fast typing leaves only the last query's results. All earlier checks still pass.
- [ ] **Step 3: Run, expect FAIL.**
- [ ] **Step 4: Implement** the server pieces, then the page migration. Keep every behaviour listed in Global Constraints.
- [ ] **Step 5: Run unit tests and `ui_check`, expect pass.**
- [ ] **Step 6: Measure on the real hub** (restart it first): page ready time and the bytes of the first load. Expected: a fraction of the 738 KB of `/api/data` and ready time not slower than 0.47 s. Record the numbers in the commit body.
- [ ] **Step 7: Commit** `git add -A server.py listing.py page.html tests && git commit -m "Load the page from paginated endpoints"`.

---

## Self-review notes

- Spec coverage: section 5 page behaviour and toast = Tasks 1 and 2; section 6 full screen = Task 3; section 7 drawer = Task 4; section 8 folders = Tasks 5 and 6; section 3 and 5 smaller payload = Task 7; section 10 UI checks and measurement = each task's check and Task 7 Step 6. UI/UX review requested by the owner for every design = Task 6 Step 5.
- Open item the owner never answered: which list to paginate. The plan chose the Docs, Links and per-session lists, and keeps session summaries whole (see Global Constraints). Say so when handing over.
- Neon review (13/12) folded into the tasks. Deliberate departures: a 16 px reveal strip instead of the spec's 48 px, Escape forwarding only from the hub's own renders.
- Names used across tasks: `isReading`, `applyData`, `startSync`, `flushPending`, `maybeFlush`, `escapeStep`, `showToast`, `hideToast`, `getSessionFiles`, `getSessionUrls`, `enterFs`, `exitFs`, `buildDrawer`, `switchDoc`, `collapsedFolders`, `setCollapsed`.
