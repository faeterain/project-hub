# Live sync backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hub reads only the new bytes of a growing log, rebuilds on a background thread only when a source changed, and serves versioned, paginated JSON, so a 324 MB log or 10x more sessions does not slow the page.

**Architecture:** A resumable log parser (`ClaudeLog`) keeps small per-log state in `~/.claude/project-hub/logstate/`. A `SyncState` thread in the server compares a cheap `stat` signature every 2 s, rebuilds with a throttle, and bumps a version. New read-only endpoints (`/api/version`, `/api/changes`, `/api/sessions`, `/api/session/<id>`, `/api/docs`, `/api/links`) slice the built data. `/api/data` stays so the current page keeps working until the UI plan moves off it.

**Tech Stack:** Python 3.12 stdlib only (`http.server`, `threading`, `sqlite3`, `unittest`).

**Spec:** `docs/superpowers/specs/2026-12-13-live-sync-design.md` (sections 3, 4, 5, 10). UI is the sibling plan `docs/superpowers/plans/2026-12-13-live-sync-ui.md`, written to start after this one.

## Global Constraints

- Python stdlib only, no new dependency, no SQLite for hub state (option D, thresholds in spec section 3).
- Tests: `cd ~/Work/project-hub && python3 -m unittest discover -s tests -t .` (72 pass today). New tests go in `tests/`, using `tests/fake_home.py:make_home`.
- Server binds `127.0.0.1` only. Every `/api/` route except `/api/ping` needs header `X-Hub-Token`.
- Never write to agent config (`~/.claude/settings.json`, `~/.codex/config.toml`, `~/.gemini/config`). Open live SQLite only through `scan.open_ro`.
- Logs are authoritative. State that does not match its log is discarded and rebuilt, never trusted.
- Bump `scan.CACHE_VERSION` only if parse OUTPUT changes. Bump `scan.LOG_STATE_VERSION` when the saved state shape changes.
- Code comments: short English, no semicolons. Commit messages: short, no `Co-Authored-By`, no "Generated with" footer.
- Work on branch `viewer` in `~/Work/project-hub`.
- Measured facts to rely on: 89 of 90 real logs have out-of-order timestamps, worst displacement 417 positions. `api-request` lines carry `timestamp` and no `cwd`, `message` or `isSidechain`. `api-request-blob` lines do carry `message`, so they are NOT skipped.

## Review Focus

- A log truncated, or replaced and rewritten with the same size or the same inode: must reparse, never resume at a stale offset.
- A line cut mid-write (no trailing newline): must not be consumed, and must be read once completed.
- Out-of-order timestamps (almost every real log): `minutes`, `start`, `end` must equal the old full-parse result.
- Only the `-wal` of Codex or agy changes: the signature must change.
- Corrupt, old-version or foreign state file: full reparse, no crash, no skipped bytes.

---

## File Structure

- `claude_log.py` (create): `ClaudeLog`, the resumable parser. Pure, no file I/O.
- `scan.py` (modify): `_parse_claude_main` delegates to `ClaudeLog`, adds `parse_claude_incremental`, `LOG_STATE_VERSION`, state pruning.
- `watch.py` (create): `signature(home)` and `SyncState`.
- `listing.py` (create): pure slicing functions over the built data dict (the future swap point for SQLite).
- `server.py` (modify): new routes, `sync` on `_HubServer`, `invalidate()` after every store write.
- `hub.py` (modify): start and stop `SyncState` in `_cmd_serve`.
- `rules.py` (modify): memoize `folder_project`.
- `tests/snapshot_real.py` (create): dump and diff real parse results, run by hand.
- Tests: `tests/test_claude_log.py`, `tests/test_scan.py`, `tests/test_watch.py`, `tests/test_listing.py`, `tests/test_server.py`.

### Task 1: Baseline snapshot tool and skip decoding `api-request` lines

**Files:**
- Create: `tests/snapshot_real.py`
- Modify: `scan.py` (`_parse_claude_main`, line loop around `json.loads`)
- Test: `tests/test_scan.py`

**Interfaces:**
- Produces: `python3 -m tests.snapshot_real dump <out.json>` writes `{log_path: result_dict_or_null}` for every `~/.claude/projects/*/*.jsonl` using `scan._parse_claude_main`. `python3 -m tests.snapshot_real diff <a.json> <b.json>` prints each differing path and field, exit code 1 if any.
- Produces: `scan._TS_RE = re.compile(r'"timestamp":"([^"]+)"')`.

- [ ] **Step 1: Write `tests/snapshot_real.py`** with the two sub-commands above (argparse, results sorted by path, `ensure_ascii=False`).
- [ ] **Step 2: Capture the baseline before any change.** Run `python3 -m tests.snapshot_real dump /private/tmp/claude-502/s/294126742020/scratchpad/baseline.json`. Expected: file with about 90 entries. Keep it for Tasks 2 and 3.
- [ ] **Step 3: Write the failing test** `ClaudeScan.test_api_request_lines_are_not_json_decoded` in `tests/test_scan.py`: append to the fixture log `{"type":"api-request","sessionId":"aaa","params":{"x":"y"},"timestamp":"2026-12-11T04:30:00Z"}` and a line starting `{"type":"api-request-blob"`. Patch `scan.json.loads` with a wrapper that records its argument. Assert no recorded string starts with `{"type":"api-request"` followed by anything but `-blob`, assert the blob line IS decoded, and assert the session `end` is `2026-12-11T04:30:00+00:00` (the timestamp still counts).
- [ ] **Step 4: Run it, expect FAIL** (`python3 -m unittest tests.test_scan -k api_request -v`).
- [ ] **Step 5: Implement** in the `_parse_claude_main` loop, before `json.loads`: if `line.startswith('{"type":"api-request"')` then take `m = _TS_RE.search(line)`; skip the line if `m` is None, else use `o = {"type": "api-request", "timestamp": m.group(1)}` and continue through the normal path. The closing quote in the prefix is what excludes `api-request-blob`.
- [ ] **Step 6: Run unit tests, expect pass.** Then `python3 -m tests.snapshot_real dump <scratchpad>/after1.json` and `diff baseline.json after1.json`. Expected: no differences.
- [ ] **Step 7: Measure.** Time `scan._parse_claude_main` on the 324 MB log `~/.claude/projects/-Users-flash-Work-ZP-formbuilder-main/08063d30-46a1-416e-a5da-590695f70ab7.jsonl`. Expected: clearly below the 1.6 s measured before (record the number in the commit message body).
- [ ] **Step 8: Commit** `git add tests/snapshot_real.py scan.py tests/test_scan.py && git commit -m "Skip JSON decoding of api-request lines"`.

### Task 2: Resumable parser `ClaudeLog`

**Files:**
- Create: `claude_log.py`, `tests/test_claude_log.py`
- Modify: `scan.py` (`_parse_claude_main` becomes a thin loop)

**Interfaces:**
- Consumes: `found.collect_candidates`, `found.command_cwd`, `found.is_session_file` (unchanged signatures); constants `DOC_EXTS`, `PROMPT_SKIP`, `TOKEN_KEYS`, `URL_RE`, `URL_SKIP_RE`, `REMINDER_RE`, `_iso_utc`, `_text_of` move to `claude_log.py` and are re-imported by `scan.py`.
- Produces:
  - `TIME_WINDOW = 2048`
  - `class ClaudeLog: __init__(self, home: Path | None, session_id: str)`
  - `ClaudeLog.feed(self, line: str) -> None` takes one complete line without its newline, ignores blank and invalid JSON, same rules as the current loop body.
  - `ClaudeLog.result(self) -> dict | None` returns exactly what `_parse_claude_main` returns today (same keys and values). It must not mutate the accumulators, so it can be called between `feed` calls.
  - `ClaudeLog.to_state(self) -> dict` (JSON-safe) and `ClaudeLog.from_state(cls, state: dict, home: Path | None, session_id: str) -> ClaudeLog`.

**Approach notes (decisions, not code):**
- State holds only what `result()` needs: titles, `model`, `cwd`, `last_cwd`, `last_ts`, `tokens`, `chars`, the set of seen assistant message ids (as a list), `prompt_count`, `first_prompts` (first 6), `last_prompt`, `files` and `urls` dicts in insertion order (urls order matters: result keeps the last 25 by first insertion), `candidates`.
- Time: keep `min_t`, `max_t`, `work_sec` and `window`, the sorted list of the most recent `TIME_WINDOW` epoch seconds. New timestamp: `bisect.insort` into the window. When the window exceeds `TIME_WINDOW`, pop the smallest and add its gap to the new smallest to `work_sec` if `0 <= gap < 300`. `result()` adds the gaps inside the window. A timestamp earlier than the whole window is inserted at the front. This is a shortcut: real logs never displaced more than 417 positions, so it is exact for them. Mark it with `# shortcut: ...` in the code.
- `result()` re-evaluates `found.is_session_file` for candidates each call, on a copy of `files`.

- [ ] **Step 1: Write failing tests** in `tests/test_claude_log.py` (use small hand-built record lists, not the real home):
  - `test_matches_full_parse_of_fixture`: feed every line of the `make_home` fixture log `aaa.jsonl`, assert `result()` equals `scan._parse_claude_main(path, home)` from the pre-change code path (compute expected from a literal dict copied from `tests/test_scan.py::test_main_session` fields: title `Tên tự đặt`, turns 2, tokens 150, one file `plan.md`).
  - `test_resume_equals_single_pass`: feed first half, `from_state(json.loads(json.dumps(log.to_state())))`, feed second half, assert `result()` equals single-pass result.
  - `test_state_is_json_safe`: `json.dumps(log.to_state())` does not raise.
  - `test_out_of_order_minutes_match_sorted_gaps`: records with timestamps shuffled inside a 10 minute span plus a gap over 300 s; expected minutes computed in the test with the sorted-gap formula `sum(b-a for sorted consecutive if 0<=b-a<300)`.
  - `test_result_does_not_consume_state`: call `result()` twice with a `feed` between, second result includes the new line.
  - `test_window_eviction_keeps_work`: more than `TIME_WINDOW` in-order timestamps spaced 60 s, assert minutes equals `(n-1)`.
- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: claude_log`).
- [ ] **Step 3: Implement `claude_log.py`** by moving the loop body of `_parse_claude_main` into `feed` and the post-loop code into `result`, following the approach notes. Keep the `ai-title`, `custom-title`, `isSidechain`, queued-command, URL, token-dedup and tool_use rules byte-for-byte as in the current code.
- [ ] **Step 4: Rewrite `scan._parse_claude_main(path, home)`** as: open the file, for each line ending in `\n` (keep the existing cut-off-line skip) call the fast-skip rule from Task 1 then `log.feed(line)`, return `log.result()`. Keep `_TS_RE` handling in `feed` input preparation, not in `ClaudeLog`.
- [ ] **Step 5: Run all tests, expect pass.** Run `snapshot_real dump after2.json` then `diff baseline.json after2.json`. Expected: no differences, including `minutes`. Any difference: stop and fix before continuing.
- [ ] **Step 6: Commit** `git add claude_log.py scan.py tests/test_claude_log.py && git commit -m "Add resumable Claude log parser"`.

**Amendments after review (13/12, these override the text above):**
- The api-request fast skip lives inside `ClaudeLog.feed`, `_TS_RE` is defined in `claude_log.py` and re-imported by `scan.py`. `scan.py` only passes complete lines.
- Window: once any timestamp has been evicted, a new timestamp older than `window[0]` only updates `min_t` and `max_t` and is not inserted (inserting it counts the same gap twice). Test `test_very_late_timestamp_is_not_double_counted`: 2049 timestamps 120 s apart, then one 60 s after the first, minutes equals the sorted-gap formula (4096).

### Task 2b: Keep token usage per model

Added 13/12: the owner will borrow budget, model share and token views, so the field is stored from the first state version.

- Modify `claude_log.py`, `scan.py`, `tests/test_claude_log.py`. `ClaudeLog.result()` adds `"usage": {model: {"input": int, "output": int, "cache_read": int, "cache_write": int}}`, built from each assistant `message.usage` (`input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`), counted once per message id with the same dedup rule as `tokens`, keyed by `message.model` (`""` when missing). `usage` is part of the saved state. Existing keys keep their values. Bump `scan.CACHE_VERSION` to 7.
- Tests: two models in one log give two entries, a repeated message id counts once, resume through `to_state`/`from_state` keeps the sums, and `sum(all four fields)` equals `tokens` if `tokens` is the sum of those four keys (read `TOKEN_KEYS` first).
- Out of scope: sub-agent logs (`*/*/subagents/*.jsonl`), prices, budgets, any UI.

### Task 3: Incremental `scan_claude` with per-log state files

**Files:**
- Modify: `scan.py`
- Test: `tests/test_scan.py`

**Interfaces:**
- Consumes: `ClaudeLog` (Task 2), `store.data_dir(home)`.
- Produces:
  - `scan.LOG_STATE_VERSION = 1`
  - `scan.parse_claude_incremental(path: Path, home: Path) -> dict | None`
  - State file `store.data_dir(home)/"logstate"/<log stem>.json` with keys `v` (LOG_STATE_VERSION), `path`, `inode`, `offset`, `head` (sha1 hex of the first `min(4096, offset)` bytes), `state` (`ClaudeLog.to_state()`).
  - `scan_claude(home, cache)` keeps its signature and the `(mtime, size)` memo in `cache`, but calls `parse_claude_incremental` on a miss, and deletes state files whose log no longer exists.

**Approach notes:** state is valid only if `v`, `path`, `inode` match, `size >= offset` and the `head` hash matches the current first bytes. Otherwise parse from offset 0 with a fresh `ClaudeLog`. Read the new bytes in binary from `offset`, keep only up to the last `b"\n"`, decode with `errors="ignore"`, feed each line. Advance `offset` by exactly the bytes consumed. Write the state with a temp file in the same directory and `os.replace`, after feeding finished, so a crash replays from the last saved offset. A write failure (`OSError`) must not fail the scan.

- [ ] **Step 1: Write failing tests** in `tests/test_scan.py` (class `IncrementalScan`, using `make_home`):
  - `test_append_reads_only_new_lines`: scan, patch `ClaudeLog.feed` with a counting wrapper, append one `user` record, scan again; assert one call and the result equals a fresh full parse of the same file.
  - `test_partial_last_line_waits`: append `'{"type":"user","mess'` without newline, rescan: `turns` unchanged and the saved `offset` is before the partial bytes. Then complete the line with a valid record ending in `\n`: `turns` +1.
  - `test_truncated_log_is_reparsed`: replace the log with a shorter valid log, rescan equals a full parse of the new content.
  - `test_replaced_inode_is_reparsed`: write a different log of the same size to a temp file and `os.replace` it over the original.
  - `test_same_inode_rewrite_is_reparsed`: overwrite the first 100 bytes in place (same size, same inode), rescan equals a full parse.
  - `test_bad_state_files_are_ignored`: for each of invalid JSON, wrong `v`, wrong `path`: rescan equals a full parse and no exception.
  - `test_failed_state_write_loses_nothing`: patch `os.replace` to raise `OSError` once, scan returns the correct result, next scan (no patch) is correct and `turns` is not doubled.
  - `test_state_removed_when_log_deleted`: delete the log, run `scan_claude`, state file is gone.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** `parse_claude_incremental` and update `scan_claude` as described. Bump nothing else.
- [ ] **Step 4: Run all tests, expect pass.** Then `snapshot_real dump after3.json` with an EMPTY `~/.claude/project-hub/logstate` (first run does the full parse and writes state) and `diff baseline.json after3.json`. Expected: no differences. Run the dump a second time: still no differences.
- [ ] **Step 5: Measure on a copy.** Copy the 324 MB log into a temp home, scan once (full), append one valid `user` record, scan again. Expected: the second scan takes under 50 ms (record both timings in the commit body).
- [ ] **Step 6: Commit** `git add scan.py tests/test_scan.py && git commit -m "Read only new log bytes with per-log state"`.

**Amendments after review (13/12, these override the text above):**
- State file name is `<stem>-<sha1(str(path))[:8]>.json` (log stems repeat across project folders).
- State also keeps `size`, `mtime_ns` and `tail` (sha1 of the last `min(4096, offset)` bytes before `offset`). It is valid only if `head` AND `tail` match, and, when `size` equals the saved size, `mtime_ns` is unchanged. A rewrite in the middle of a log followed by growth stays undetected: mark it `# shortcut:`.
- Restoring must never raise: `offset` must be an int with `0 <= offset <= size`, and any exception while loading or restoring a state (wrong types, missing keys) means a full parse. Tests add `offset: -1`, `offset: "x"`, `state: []`.
- The `scan_claude` memo key is `[st_mtime_ns, st_ctime_ns, st_size, st_ino]` plus the session (not float `st_mtime`).
- State and temp files are written with `tempfile.mkstemp` (two threads may scan at once).
- Tests add `test_rewrite_past_4096_is_reparsed` (change bytes just before the old end, then append).
- `snapshot_real dump` gains `--incremental --state-dir DIR`, which calls `parse_claude_incremental` with `store.data_dir` patched to DIR. Step 4 and every real-data check use it, always with `--projects <frozen copy>`.

### Task 4: Memoize path rules

**Files:**
- Modify: `rules.py` (`folder_project`)
- Test: `tests/test_rules.py`

**Interfaces:** `rules.folder_project(path: str, home: Path) -> str | None` keeps its signature, decorated with `functools.lru_cache(maxsize=65536)`. It is a pure function of `(path, home)` and the constant `PROJECT_RULES`, so no invalidation is needed.

- [ ] **Step 1: Write the failing test** `test_folder_project_is_cached`: call twice with the same arguments, assert `rules.folder_project.cache_info().hits >= 1` after a `cache_clear()` at the start.
- [ ] **Step 2: Run, expect FAIL** (`AttributeError: ... cache_info`).
- [ ] **Step 3: Add the decorator** and a one-line comment that tests reading `PROJECT_RULES` must call `cache_clear()` if they patch it. Fix any existing test that patches `PROJECT_RULES`.
- [ ] **Step 4: Run all tests, expect pass.** Time `build.build_data(Path.home())` three times before and after (warm). Expected: after is clearly lower than the 0.15 s warm figure (record numbers in the commit body).
- [ ] **Step 5: Commit** `git add rules.py tests/test_rules.py && git commit -m "Cache folder_project lookups"`.

### Task 5: `SyncState`, version and changes endpoints

**Files:**
- Create: `watch.py`, `tests/test_watch.py`
- Modify: `server.py`, `hub.py`, `tests/test_server.py`

**Interfaces:**
- Consumes: `build.build_data(home) -> dict`, `store.data_dir`.
- Produces:
  - `watch.signature(home: Path) -> tuple` of `(path_str, mtime_ns, size)` or `(path_str, None, None)` for: every `~/.claude/projects/*/*.jsonl`; `~/.codex/state_5.sqlite`, `state_5.sqlite-wal`, `thread_history_1.sqlite-wal`; for `d` in `antigravity`, `antigravity-cli`: `~/.gemini/<d>/conversation_summaries.db` and `-wal`; `data.json`, `path_map.json`, `open_with.json` in `store.data_dir(home)`; the IDE `state.vscdb` (`build.state_db_path(home)`) and its `-wal`.
  - `class SyncState: __init__(self, home: Path, poll: float = 2.0, min_interval: float = 5.0, clock=time.monotonic)`; `.start()`, `.stop()`, `.current() -> tuple[int, dict]` (builds synchronously if nothing built yet), `.invalidate() -> None` (bump version and rebuild on the next tick, ignoring the throttle), `.changed_since(version: int) -> dict` returning `{"version": int, "changed": [session ids], "removed": [session ids]}`, `._tick() -> None` (one loop step, called directly by tests).
  - Throttle: after a rebuild that took `d` seconds, the next signature-triggered rebuild waits at least `max(min_interval, 3 * d)`.
  - Per-session change tracking: after each build, compare each session dict with the previous build's dict of the same `id`. Changed or new ids get `session_version[id] = new version`. Ids gone from the previous build go to a removed log with the version. `changed_since(n)` returns ids whose version is greater than `n`.
  - Server: `_HubServer.sync` is a `SyncState` created in `make_server` (not started there). `hub._cmd_serve` calls `srv.sync.start()` before `serve_forever()` and `srv.sync.stop()` in its `finally`.
  - Routes (token required): `GET /api/version` returns `{"version": N}`. `GET /api/changes?since=N` returns `changed_since(N)`. `GET /api/data` returns the current data plus `"version"`, and also stores it in `server.last_data` as before.
  - Every handler that calls `store.update` (pin, rename, move, project, doc-state, apply) calls `self.server.sync.invalidate()` afterwards.
  - Tick errors: a failure in `build_data` is stored as a warning string in the next data's `warnings` and the loop continues.

- [ ] **Step 1: Write failing tests** in `tests/test_watch.py` using `make_home` and a fake `clock` callable you advance by hand, driving `_tick()` directly (no real thread):
  - `test_signature_stable_without_changes`.
  - `test_signature_changes_when_log_appended`, `test_signature_changes_for_new_log_file`, `test_signature_changes_when_only_wal_changes` (create then touch `~/.codex/state_5.sqlite-wal` with changed size, same for an agy `-wal`).
  - `test_rebuild_is_throttled`: count `build.build_data` calls via patch. Change the log, `_tick()` builds (first build is immediate). Change again, advance the clock 1 s, `_tick()` does not build. Advance past 5 s, `_tick()` builds and `version` is 2.
  - `test_throttle_scales_with_build_time`: patch `build_data` to advance the fake clock by 4 s per call, assert the next allowed build is 12 s after the previous end.
  - `test_invalidate_bypasses_throttle`: after a build, `invalidate()` then `_tick()` builds immediately and bumps `version`.
  - `test_changed_since_lists_only_changed_sessions`: append to one log, rebuild, `changed_since(old_version)["changed"] == ["aaa"]`; remove a log, rebuild, its id is in `removed`.
  - `test_tick_survives_build_error`: patch `build_data` to raise once, `_tick()` does not raise, the next tick with a change builds normally.
  - `test_choice_change_applies_without_log_read`: change `choices` in `data.json` through `store.update`, `invalidate()`, `_tick()`: the session's `project` changes and the Claude log was not parsed (assert `ClaudeLog.feed` call count 0 after the first build).
- [ ] **Step 2: Write failing server tests** in `tests/test_server.py` (reuse its existing helper for a running server and token): `test_version_requires_token` (403 without header), `test_data_includes_version`, `test_pin_bumps_version` (POST `/api/pin`, then `/api/version` is higher), `test_changes_endpoint_shape`.
- [ ] **Step 3: Run, expect FAIL.**
- [ ] **Step 4: Implement `watch.py`**, then wire `server.py` and `hub.py`. The loop body is `_tick()`: compute the signature first, build only if it differs from the last built one and the throttle allows, then store the signature that was read BEFORE the build so edits during a build trigger the next one.
- [ ] **Step 5: Run all tests, expect pass.**
- [ ] **Step 6: Live check.** Restart the hub (`python3 hub.py stop` then `python3 hub.py open`). In a loop, `curl` `/api/version` (token from `~/.claude/project-hub/server.json`, header `Host: 127.0.0.1:8765`) every second. Append one harmless line to a scratch copy is NOT enough: use a real running session, or `touch` the `-wal` of `~/.gemini/antigravity/conversation_summaries.db` and confirm `version` rises within about 7 s. Report idle CPU of the hub process (`ps -o %cpu`), expected near 0.
- [ ] **Step 7: Commit** `git add watch.py server.py hub.py tests/test_watch.py tests/test_server.py && git commit -m "Rebuild on a background thread and expose version and changes"`.

**Amendments after review (13/12, these override the text above):**
- `invalidate()` only marks the data dirty. `current()`, `changed_since()` and a new `current_version()` rebuild synchronously first when dirty, so a version number never labels old data and a read right after a POST sees the change. `/api/version` uses `current_version()`.
- One `_build_lock` covers build and publish (version, data, per-session versions, removals change together). No caller holds `server.data_lock` while waiting for a build. `_is_allowed_doc` and `/api/data` use `sync.current()` instead of building themselves. `apply.py` keeps its own scan: cache and state writes are atomic and self-consistent.
- The version bumps only when the published data differs from the previous build.
- A forced rebuild runs every `refresh_every=30.0` seconds even with an unchanged signature, because deleted or moved documents change the output without touching any watched file.
- If `warnings` report a failed source (`Claude:`, `Codex:`, `agy (`), the previous sessions of that tool that are missing now are carried over, not reported as removed.
- Session ids are not unique (copies of a log in two project folders). Change tracking compares the list of sessions sharing an id. `changed` and `removed` are disjoint: an id keeps only its latest event.
- `signature` treats a file that disappears during `stat` as missing, and the whole tick (signature included) is inside the error handler so the thread never dies.
- `store.load` corrupt-file recovery must not race `store.update`: make `_LOCK` an `RLock` and do the load under it (`store.py` is added to this task's files, with a test).
- `signature` and the memo use `mtime_ns`, size and inode.

### Task 6: Paginated endpoints

**Files:**
- Create: `listing.py`, `tests/test_listing.py`
- Modify: `server.py`, `tests/test_server.py`

**Interfaces:**
- Consumes: the data dict from `SyncState.current()` (`sessions`, `projects`, `pins`, ...).
- Produces in `listing.py` (pure functions over the data dict, so a future SQLite store only replaces the data source):
  - `session_summary(s: dict) -> dict`: `id, tool, sub, parent, title, project, start, end, minutes, tokens, turns, model, last, brief_tokens, full_tokens, n_files, n_urls`.
  - `list_sessions(data: dict, project: str | None, limit: int, cursor: str) -> dict` returns `{"items": [...], "next_cursor": str | None, "total": int}`, newest `end` first.
  - `list_files(data: dict, project: str | None, *, drafts: bool, frm: str, to: str, tool: str, q: str, limit: int, cursor: str) -> dict` and `list_urls(...)` (same params without `drafts`): the same selection as the page's `collect()` in `page.html` (dedupe by path or url keeping the first seen after sorting by `at` descending, filter entries by `project`, hide drafts unless `drafts`, session visibility by `frm`/`to` date range and `tool`, `q` case-insensitive substring over path, short path and session title). Each item carries `session` (the title of the session it came from).
  - Cursor: the decimal string of the next offset. Invalid cursor behaves as offset 0. `limit` is clamped to 1..200, default 50.
- Server routes (token required, all GET, each response also has `"version"`): `/api/sessions?project=&limit=&cursor=`, `/api/session/<id>` returns `{"version", "id", "files", "urls"}` and 404 `{"error": "Not found"}` for an unknown id, `/api/docs?project=&drafts=&from=&to=&tool=&q=&limit=&cursor=`, `/api/links?project=&from=&to=&tool=&q=&limit=&cursor=`.

- [ ] **Step 1: Write failing tests** in `tests/test_listing.py` with a small hand-built data dict (3 sessions, two projects, duplicate paths across sessions, one draft path under `/tmp/`):
  - `test_summary_has_counts_not_lists`.
  - `test_sessions_paginate_without_gaps_or_repeats`: walk all pages with `limit=2`, concatenated ids equal the full newest-first order.
  - `test_limit_is_clamped_and_bad_cursor_is_zero`.
  - `test_files_dedupe_keeps_latest_and_hide_drafts`, `test_files_filter_by_project_range_tool_and_q`.
  - `test_urls_dedupe_by_url`.
  - `test_files_equal_page_collect_semantics`: assert the item order and count for the fixture against literal expected paths written out in the test.
- [ ] **Step 2: Write failing server tests** in `tests/test_server.py`: `test_sessions_endpoint_pages`, `test_session_detail_and_404`, `test_docs_endpoint_total_and_cursor`, `test_listing_requires_token`.
- [ ] **Step 3: Run, expect FAIL.**
- [ ] **Step 4: Implement `listing.py` and the routes.** Parse query strings with `urllib.parse.parse_qs` from `urlsplit(self.path)`, and match `/api/session/<id>` by prefix with the id taken from the path and validated against the loaded sessions only (no filesystem access).
- [ ] **Step 5: Run all tests, expect pass.**
- [ ] **Step 6: Measure against the live hub.** `curl` `/api/sessions?limit=50` and `/api/docs?project=C-CodeX&limit=50`. Expected: each far below the 738 KB of `/api/data` (record sizes and times in the commit body). Run the real-data checks again: `snapshot_real diff baseline.json <fresh dump>` shows no differences.
- [ ] **Step 6b: Confirm the old page still works.** Run `python3 -m tests.ui_check <scratchpad>/ui` (expected: `UI check passed`).
- [ ] **Step 7: Commit** `git add listing.py server.py tests/test_listing.py tests/test_server.py && git commit -m "Add paginated sessions, docs and links endpoints"`.

---

**Amendments after review (13/12, these override the text above):**
- `/api/session/<id>` merges `files` and `urls` of all sessions that share the id.
- `/api/session/<id>` also returns `"summaries": [session_summary(s), ...]` for that id, so the page can refresh a changed session without reloading the list.
- Items from `list_files` and `list_urls` also carry `session_id`.
- `list_files` takes `old: str = ""` (`"0"` only current, `"1"` only old, empty both), applied after dedupe, and returns `old_total`. `/api/docs` passes `old=`.
- `session_summary` also returns `n_drafts`.

## Known limits (not tasks)

- Found-file candidates (files named in Bash commands) are re-evaluated only when the log changes, as today. A file created after the log's last line stays unlisted until the log changes or the hub restarts.
- Codex and agy still read their SQLite rows in full each build (0.02 s now). Moving them behind `listing.py` is the SQLite switch point if the thresholds in spec section 3 are crossed.
- agy profiles under `~/.agy-profiles` symlink `antigravity-cli/conversation_summaries.db` to the real home, so their sessions are scanned (checked for acc2). Runs sent through `agy.py` are hidden as sub-agents because their preview starts with `[`.

## Self-review notes

- Spec coverage: sections 3 (decision), 5 (thread, signature, throttle, version, incremental parse, fast skip, atomic state, API split) all map to Tasks 1 to 6. The page work in spec sections 5 (toast), 6, 7, 8 is in the UI plan. Spec section 10 measurements are the measure steps in Tasks 1, 3, 4, 5 and 6.
- Divergence from the spec text, deliberate: the spec said "rebuild only changed sessions". This plan instead memoizes the expensive per-path rule (`folder_project`) and keeps the global merge, because `mark_old` compares across sessions and per-session output caches would need invalidation rules that can silently go stale. The result is identical and the saving is measured in Task 4.
- Names used across tasks: `ClaudeLog`, `parse_claude_incremental`, `LOG_STATE_VERSION`, `SyncState`, `signature`, `changed_since`, `invalidate`, `listing.list_sessions`, `listing.list_files`, `listing.list_urls`, `listing.session_summary`.
