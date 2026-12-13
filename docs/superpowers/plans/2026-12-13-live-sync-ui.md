# Live sync UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The page follows agent sessions by itself without disturbing a reader, the document viewer gets full screen and a file drawer, the sidebar gets collapsible folders, and the page stops loading everything at once.

**Architecture:** `page.html` (one file, inline vanilla JS, no build step) polls `/api/version` every 5 s. Idle: it re-renders in place. Reading: it keeps the DOM and shows one toast. Server additions are small (`/api/file-stamp`, `/api/folder`, `/api/meta`). The last task moves the page from `/api/data` to the paginated endpoints built by the backend plan.

**Tech Stack:** Vanilla JS in `page.html`, Python stdlib server, Playwright (already used by `tests/ui_check.py`).

**Spec:** `docs/superpowers/specs/2026-12-13-live-sync-design.md` (sections 5 to 8, 10). Backend plan: `docs/superpowers/plans/2026-12-13-live-sync-backend.md`, which must be finished first (needs `/api/version`, `/api/changes`, `/api/sessions`, `/api/session/<id>`, `/api/docs`, `/api/links`, `SyncState.invalidate`).

## Global Constraints

- No new dependency, no build step, no external network or font. UI text is Vietnamese.
- Tests: `cd ~/Work/project-hub && python3 -m unittest discover -s tests -t .` and `python3 -m tests.ui_check <screenshot dir>` (prints `UI check passed`). Each UI task adds checks to `tests/ui_check.py`.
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
- `store.py` (modify): `folders` key.
- `build.py` (modify): include `folders` in the data dict.
- `listing.py` (modify, Task 7): `pinned_files`.
- Tests: `tests/test_server.py`, `tests/test_store.py` (create if absent), `tests/ui_check.py`.

### Task 1: Version polling, reading state and toast

**Files:**
- Modify: `page.html`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `GET /api/version` -> `{version, stale}`; `GET /api/data` -> data plus `version` (backend plan Task 5). Existing page functions `load()`, `render()`, `api()`, `state`, `DATA`, `openViewer`.
- Produces (global functions and vars in `page.html`):
  - `var dataVersion = 0`, `var pendingData = null`.
  - `function isReading(): boolean` is true when a `dialog.viewer` is open, or `state.open` is set (a session is expanded), or `hoverList` is true (pointer inside the sessions table or doc lists, tracked with `mouseenter`/`mouseleave` on `main`'s list containers).
  - `function applyData(data)` assigns `DATA`, `projects`, `pins`, `pending`, `warnings`, keeps `state.project` valid, then re-renders preserving: `window.scrollY`, `main.scrollTop`, search input value and focus with caret, `state.open`.
  - `function startSync()` sets a 5 s `setInterval`: skips when `document.hidden`, fetches `/api/version`, when the number differs from the loaded one (`!=`, never `>`) fetches `/api/data`; a `stale: true` reply shows that the data is not being refreshed. If `isReading()` then `pendingData = data` and `showToast("Có cập nhật mới", [{text:"Cập nhật", on: flushPending}])`, else `applyData(data)`.
  - `function flushPending()` applies `pendingData`, hides the toast. It is also called when reading ends (viewer `close` event, `mouseleave` of a list, a session collapsing) and on `visibilitychange` to visible.
  - `function showToast(text: string, actions: {text: string, on: () => void}[])` and `function hideToast()`: one `div#toast[role=status]` fixed bottom-right, replaced if one exists, with a close button labelled "Đóng thông báo". Style with existing CSS variables (`--panel`, `--line`, `--text`).
  - `function getSessionFiles(s): Promise<file[]>` returns `Promise.resolve(s.files)` and `function getSessionUrls(s)` likewise. All code that reads `s.files` or `s.urls` for display goes through them from now on (Task 7 swaps their bodies).

- [ ] **Step 1: Write the failing check** `check_sync(browser, url, home, out)` in `tests/ui_check.py` (the fake home server there): (a) load the page, record the first session title; change the data on the server side (append a record to the fake log or call `store.update` plus the server's `sync.invalidate()`), wait up to 8 s: the title list or counts update with no reload and no toast. (b) Expand a session row, change the data again: after 8 s `#toast` is visible with text "Có cập nhật mới", the expanded row is still expanded and `window.scrollY` is unchanged, search input value unchanged. (c) Click "Cập nhật": toast gone, new data visible, row still expanded. (d) Open a document in the viewer, change the data: toast appears, `dialog.viewer[open]` still present.
- [ ] **Step 2: Run `python3 -m tests.ui_check <dir>`, expect FAIL** at (a).
- [ ] **Step 3: Implement** the interfaces above. `load()` stays for explicit reloads (after `change()`), now setting `dataVersion` from the response and calling `applyData`. Start `startSync()` once after the first `load()`.
- [ ] **Step 4: Run the check, expect `UI check passed`.** Also run the unit tests.
- [ ] **Step 5: Commit** `git add page.html tests/ui_check.py && git commit -m "Poll for new data and show a toast while reading"`.

### Task 2: Viewer detects the open document changing on disk

**Files:**
- Modify: `server.py`, `page.html`, `tests/test_server.py`, `tests/ui_check.py`

**Interfaces:**
- Produces: `GET /api/file-stamp?path=<abs path>` -> `{"mtime_ns": int, "size": int}`; 404 `{"error": "Không tìm thấy file trong danh sách"}` when `_is_allowed_doc` rejects or the file is missing; token required.
- Produces in `page.html`: inside `openViewer(f)` a 5 s timer (cleared in `dlg.onclose`) that compares `/api/file-stamp` with the stamp taken at open. On change: `showToast("Tài liệu đã đổi", [{text:"Tải lại", on: reload}])`, where `reload` re-runs the viewer's `load(false)` and refreshes the stored stamp. Never reloads by itself.

- [ ] **Step 1: Write failing server tests** `test_file_stamp_returns_mtime_and_size`, `test_file_stamp_unlisted_is_404`, `test_file_stamp_requires_token`.
- [ ] **Step 2: Write the failing check** `check_viewer_stale(browser, url, home, out)`: open a listed `.md`, rewrite the file on disk, within 8 s `#toast` shows "Tài liệu đã đổi", the iframe `src` is unchanged until "Tải lại" is clicked, then the viewer shows the new content.
- [ ] **Step 3: Run both, expect FAIL.**
- [ ] **Step 4: Implement** the route (reuse `_is_allowed_doc`, `os.stat`) and the viewer timer.
- [ ] **Step 5: Run unit tests and `ui_check`, expect pass.**
- [ ] **Step 6: Commit** `git add server.py page.html tests/test_server.py tests/ui_check.py && git commit -m "Tell the reader when the open document changed"`.

### Task 3: Viewer full screen

**Files:**
- Modify: `page.html`, `tests/ui_check.py`

**Interfaces:**
- Produces: inside `openViewer(f)`: a header button `Toàn màn hình` (`aria-label` same) that calls `enterFs()`; `enterFs()` adds class `fs` to the dialog and calls `dlg.requestFullscreen()` when `document.fullscreenEnabled` (errors ignored); `exitFs()` removes `fs` and calls `document.exitFullscreen()` if `document.fullscreenElement`. A `fullscreenchange` listener removes `fs` when the browser leaves full screen by itself.
- CSS: `dialog.viewer.fs` fills the viewport (`width:100vw; height:100vh; max-width:none; border:0; border-radius:0`). In `fs` the `.vhead` is hidden above the top edge (`transform: translateY(-100%)`) and slides in while the pointer is in the top 48 px (a fixed transparent `.vtop` strip with `:hover ~ .vhead` or `.vhead:hover`, plus `:focus-within`). The revealed header carries an `X` button (`aria-label="Thoát toàn màn hình"`) that calls `exitFs()`.
- Keyboard: a `keydown` listener on the dialog: when `Escape` and class `fs` is set, call `exitFs()`, `preventDefault()` and `stopPropagation()` so the dialog does not close. Esc without `fs` closes as today.

- [ ] **Step 1: Write the failing check** `check_fullscreen(browser, url, home, out)`: open a document, click `Toàn màn hình`: the dialog has class `fs` and its bounding box equals the viewport. Move the mouse to y=5: the `X` button becomes visible (bounding box inside the viewport). Press Escape: class `fs` gone, dialog still open, `document.fullscreenElement` is null. Press Escape again: dialog closed. Repeat entering full screen and leave it with the `X` button. A slide deck (`.pptx` fixture already in `ui_check.py`) keeps rendering after entering and leaving (no reload: its iframe `src` unchanged).
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `ui_check`, expect pass.** If headless Chromium refuses `requestFullscreen`, the `fs` class path alone must still satisfy the check (that is why the class exists).
- [ ] **Step 5: Commit** `git add page.html tests/ui_check.py && git commit -m "Add full screen to the document viewer"`.

### Task 4: File drawer on the left of the viewer

**Files:**
- Modify: `page.html`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `getSessionFiles(s)` (Task 1), `sessions(p)` (existing, sessions of a project), `state.project`.
- Produces in `openViewer`: `.vedge` (16 px strip on the dialog's left edge) and `.vdrawer` (about 320 px, slides over the document). `mouseenter` on `.vedge` or `.vdrawer` opens it, `mouseleave` closes after 300 ms. A header button `Danh sách file` (`aria-expanded`) toggles it too, which is the keyboard and small-screen path, and `Escape` closes the drawer first when it is open.
- `function buildDrawer(project: string, currentPath: string): HTMLElement` lists the project's sessions newest first as `<details>` blocks (title, time, file count). The session containing `currentPath` is open and its file is marked `aria-current="true"`. Opening a block loads `getSessionFiles(s)` once. Clicking a file calls `switchDoc(f)` which swaps the viewer to that document without closing the dialog (reuse the existing `load(false)`, update the title lines, stamp and timer from Task 2).

- [ ] **Step 1: Write the failing check** `check_drawer(browser, url, home, out)` with a fake home that has two sessions in one project, each listing a different file: open a file, hover the left edge (mouse to x=4): the drawer becomes visible and lists both sessions with the current file marked. Click a file of the other session: the viewer title changes, the dialog stays open, the drawer stays usable. Move the mouse away: drawer hides. The header button opens it without hover. On a 390 px wide viewport the button works and the drawer does not exceed the viewport.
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
  - `{"op":"rename","id":str,"name":str}` -> `{"ok":true}`.
  - `{"op":"delete","id":str}` -> `{"ok":true}`; deletes only the folder, never a project.
  - `{"op":"assign","project":str,"folder_id":str|null}` -> `{"ok":true}`; removes the project from every folder first (a project is in at most one), then appends it to the target when `folder_id` is not null. Unknown `folder_id` gives 404, empty or over 120 char `project` gives 400.
  - Every successful op calls `sync.invalidate()`. Invalid body, unknown `op` gives 400.

- [ ] **Step 1: Write failing tests**: `test_load_old_store_has_empty_folders`, and in `tests/test_server.py` `test_folder_create_rename_delete`, `test_folder_assign_moves_between_folders`, `test_folder_assign_null_removes_membership`, `test_folder_duplicate_name_rejected`, `test_folder_unknown_id_404`, `test_folder_ops_bump_version`, `test_data_contains_folders`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** with `store.update` so each op is atomic under the store lock.
- [ ] **Step 4: Run all unit tests, expect pass.**
- [ ] **Step 5: Commit** `git add store.py build.py server.py tests && git commit -m "Store sidebar folders and add the folder API"`.

### Task 6: Folders in the sidebar

**Files:**
- Modify: `page.html`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `folders` in the data (Task 5), `change("/api/folder", body)` (existing helper that posts then reloads).
- Produces in `page.html`:
  - `var folders = []` filled in `applyData`.
  - `function collapsedFolders(): string[]` reads `localStorage["hub.folders.collapsed"]` (JSON array, any failure returns `[]`), `function setCollapsed(id: string, on: boolean): void` writes it (errors ignored).
  - `render()` builds the nav as: folder groups first, then ungrouped projects. A folder header is a `button` (`aria-expanded`, chevron, name, total sessions of its projects) that toggles the group and calls `setCollapsed`. A folder that contains `state.project` is shown open without changing the stored state. Empty folders show a muted "Trống" line. A button `+ Thư mục` sits beside `+ Nhóm mới` and asks for a name through the existing `prompt` style, then `change("/api/folder", {op:"create", name})`.
  - Drag and drop (HTML5): project buttons are `draggable="true"`. Folder headers and the ungrouped area are drop targets with a visible highlight class while dragging over. Dropping posts `{op:"assign", project, folder_id}` (`null` for the ungrouped area). Dropping a project on its own folder does nothing.
  - Keyboard and touch path: each project row has a `button` labelled `Chuyển vào thư mục` that opens a `dialog` with a `select` of folders plus "Không thư mục" and "Thư mục mới…", then posts the same `assign`. Folder headers get `Đổi tên` and `Xóa thư mục` in a small menu (same dialog style), confirming before delete.
- CSS: nested projects indented 12 px, long names use the existing `.clip`, small screens render folder headers as chips in the horizontal row and expand their projects inline.

- [ ] **Step 1: Write the failing check** `check_folders(browser, url, home, out)`: create a folder `Công việc` through the button, drag the first project onto its header (Playwright `drag_to`): the project appears under the folder and the server data has it in `folders[0].projects`. Collapse the folder, reload the page: still collapsed (`aria-expanded="false"`) and the project hidden, but if that project is the current one the group shows open. Set `localStorage["hub.folders.collapsed"]="{not json"` and reload: page loads, folder expanded. Move the project out by dragging onto the ungrouped area. Use the keyboard path to move it back. Delete the folder: the project is back in the ungrouped list. A 60 character name does not overflow the sidebar (no horizontal scroll) and contrast stays at 4.5:1. At 390 px wide, folder chips render and expand.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `ui_check` and unit tests, expect pass.**
- [ ] **Step 5: Review the UI** with the `ui-ux-pro-max` skill on screenshots of the sidebar (desktop and mobile), viewer full screen and the drawer, and fix findings that are real (target size at least 24 px, focus order, contrast).
- [ ] **Step 6: Commit** `git add page.html tests/ui_check.py && git commit -m "Add collapsible folders to the sidebar"`.

### Task 7: Move the page onto the paginated endpoints

**Files:**
- Modify: `server.py`, `listing.py`, `page.html`, `tests/test_listing.py`, `tests/test_server.py`, `tests/ui_check.py`

**Interfaces:**
- Consumes: `/api/sessions`, `/api/session/<id>`, `/api/docs`, `/api/links`, `/api/changes` (backend plan Task 6 and 5).
- Produces: `listing.pinned_files(data: dict) -> list[dict]` returns, for each pin `{project, path}`, the file item (`path, short, at, project, old, draft`) found in any session's files, skipping pins whose file is not listed. `GET /api/meta` (token) -> `{"version", "projects", "pins", "pinned", "folders", "pending", "warnings"}`.
- Produces in `page.html`: `loadAll()` replaces the `/api/data` call: fetch `/api/meta`, then page through `/api/sessions?limit=200&cursor=` until `next_cursor` is null, assigning `DATA` (summaries with `n_files`, `n_urls`, no `files` or `urls`). The sync loop (Task 1) on a different version calls `/api/changes?since=<dataVersion>` and refetches only `changed` session summaries (merge by id, drop `removed`), plus `/api/meta`, then applies with the same reading rule.
- Paginated walks over `/api/sessions`, `/api/docs` and `/api/links` use offset cursors: if a page returns a different `version` than the first one, restart the walk.
- `getSessionFiles(s)` and `getSessionUrls(s)` now fetch `/api/session/<id>` once per session and per version and cache the result in a `Map`, invalidated when that session id appears in `changed`.
- Docs and Links tabs call `/api/docs` and `/api/links` with the current filters (`project`, `drafts`, `from`, `to`, `tool`, `q`) and render the first 50 with a `Tải thêm` button that fetches `next_cursor`. Header counts use the `total` fields. The pinned card renders `pinned`.
- `/api/data` stays in the server for a release but no page code calls it.

- [ ] **Step 1: Write failing tests**: `test_pinned_files_skips_unlisted` in `tests/test_listing.py`, `test_meta_endpoint_shape` in `tests/test_server.py`.
- [ ] **Step 2: Write the failing check** `check_paginated(browser, url, home, out)`: record network requests, load the page: no request to `/api/data`, the first response size for sessions is far below a full dump. Open the Docs tab of a project with more than 50 files (extend the fake home): 50 rows and a `Tải thêm` button, clicking it adds the rest with no duplicates. Expand a session: its files load once (a second expand makes no request). Change data on the server: after 8 s only `/api/changes` and the changed session are fetched. All earlier checks (sync, viewer, drawer, folders) still pass.
- [ ] **Step 3: Run, expect FAIL.**
- [ ] **Step 4: Implement** the server pieces, then the page migration. Keep every behaviour listed in Global Constraints.
- [ ] **Step 5: Run unit tests and `ui_check`, expect pass.**
- [ ] **Step 6: Measure on the real hub** (restart it first): page ready time and the bytes of the first load. Expected: the first load is a fraction of the 738 KB of `/api/data` and ready time is not slower than 0.47 s. Record the numbers in the commit body.
- [ ] **Step 7: Commit** `git add -A server.py listing.py page.html tests && git commit -m "Load the page from paginated endpoints"`.

---

## Self-review notes

- Spec coverage: section 5 page behaviour and toast = Tasks 1 and 2; section 6 full screen = Task 3; section 7 drawer = Task 4; section 8 folders = Tasks 5 and 6; section 3 and 5 smaller payload = Task 7; section 10 UI checks and measurement = each task's check and Task 7 Step 6. UI/UX review requested by the owner for every design = Task 6 Step 5.
- Open item the owner never answered: which list to paginate. The plan chose the Docs, Links and per-session lists, and keeps session summaries whole (see Global Constraints). Say so when handing over.
- Names used across tasks: `isReading`, `applyData`, `startSync`, `flushPending`, `showToast`, `hideToast`, `getSessionFiles`, `getSessionUrls`, `enterFs`, `exitFs`, `buildDrawer`, `switchDoc`, `collapsedFolders`, `setCollapsed`.
