# project-hub Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development or superpowers:executing-plans. Do only the tasks assigned to you. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A local web page that lists every Claude Code, Codex and agy session grouped by project, with the documents and links each one used, pins, rename and regroup.

**Architecture:** Python scanners turn the three tools' logs into session dicts. A rules layer assigns projects and marks outdated documents. A localhost-only HTTP server serves one static page and a small JSON API. User choices live in one JSON file; everything else is recomputed from logs.

**Tech Stack:** Python 3 standard library only (`http.server`, `sqlite3`, `unittest`). One HTML file with inline CSS and JS.

**Spec:** `docs/spec.md` (Vietnamese). UI layout: `docs/mockup.html` (approved).

## Who does what

| Task | Owner | Files (only the owner edits them) |
|---|---|---|
| 1 Claude scanner | agy | `scan.py`, `tests/test_scan.py`, `tests/fake_home.py` |
| 2 Codex and agy scanners, cache | agy | same as Task 1 |
| 3 Rules | agy | `rules.py`, `tests/test_rules.py` |
| 4 Store and data assembly | agy | `store.py`, `build.py`, `tests/test_build.py` |
| 5 Apply to Claude Code history | agy | `apply.py`, `tests/test_apply.py` |
| 6 Server and CLI | agy | `server.py`, `hub.py`, `tests/test_server.py` |
| 7 Backend review and fix | Codex | everything from Tasks 1-6 |
| 8 Web page | Codex builds, Claude reviews | `page.html` |
| 9 SKILL.md, install, end-to-end check, sign-off | Claude | `SKILL.md`, `tests/ui_check.py` |

Tasks 1-6 run in order. Task 8 runs in parallel with them against the API contract below and `tests/sample_data.json`. Task 7 starts after Task 6.

## Global Constraints

- Python 3 standard library only. No `pip install`. No file over 400 lines.
- Test command: `python3 -m unittest discover -s tests -t . -v`
- Every function that touches the filesystem takes `home: Path`. Tests use a temporary fake home. **Never read or write the real `~` from tests.**
- Other apps' SQLite files are read with `sqlite3.connect(f"file:{path}?immutable=1", uri=True)` (`mode=ro` fails on Codex's database).
- The only writes outside `<home>/.claude/project-hub/` are: appending a `custom-title` line to a Claude session log, and updating one key in the IDE's `state.vscdb`.
- No network calls, no model calls.
- Server binds `127.0.0.1` only. UI text is Vietnamese.
- Do not run `git commit`. Claude commits after verifying each task.
- `docs/reference_extract.py` is a throwaway script that already parses all three sources on real data. Copy its parsing. Where it disagrees with this plan or a test, the plan and tests win.

## Data contract

```
Session = {
  "id": str, "tool": "Claude"|"Codex"|"agy", "sub": bool, "parent": str,      # "" when unknown
  "title": str, "project": str, "start": str, "end": str,                     # ISO 8601 UTC
  "minutes": int, "tokens": int, "turns": int, "model": str,
  "last": str,                                                                # last user prompt, max 160 chars
  "brief_tokens": int, "full_tokens": int,
  "files": [File], "urls": [{"url": str, "at": str}]
}
File = {"path": str, "short": str, "at": str, "project": str, "old": str, "draft": bool}   # old == "" means current
Data = {
  "projects": [str],            # most recently active first, "Chưa phân loại" last
  "sessions": [Session],        # newest end first
  "pins": [{"project": str, "path": str}],
  "pending": int,               # renames + moves not yet applied
  "warnings": [str]
}
```

Scanners return **raw** sessions: the same keys without `project`, plus `"cwd": str` and `"head": str` (title and first prompts, for guessing). Raw files are `{"path", "at"}`.

## API contract

All `/api/*` routes except `/api/ping` require header `X-Hub-Token`. Every request requires `Host` to be `127.0.0.1:<port>` or `localhost:<port>`. Violations return 403. Bad bodies return 400 with `{"error": str}`.

| Route | Body | Response |
|---|---|---|
| `GET /` | | `page.html` with `__TOKEN__` replaced by the token |
| `GET /api/ping` | | `{"app": "project-hub"}` |
| `GET /api/data` | | `Data` |
| `POST /api/pin` | `{"project", "path", "on": bool}` | `{"ok": true}` |
| `POST /api/rename` | `{"id", "title"}` | `{"ok": true}` |
| `POST /api/move` | `{"id", "project"}` | `{"ok": true}` |
| `POST /api/project` | `{"name"}` | `{"ok": true}` |
| `POST /api/doc-state` | `{"path", "state": "old"\|"current"\|null}` | `{"ok": true}` |
| `POST /api/open` | `{"path"}` | `{"ok": true}`, 404 if the path is not a listed document |
| `GET /api/apply-preview` | | `{"renames": [{"id","title"}], "moves": [{"id","project"}], "ide_running": bool}` |
| `POST /api/apply` | `{}` | `{"renamed": int, "grouped": int, "skipped": [str], "backup": str}` |

## Review Focus

1. A session log being written right now (last line cut off, no trailing newline): the scan skips that line; a rename appended afterwards starts on its own line. (Tasks 1, 5)
2. One source is missing, locked or has a changed schema: the other two still load and `warnings` says which failed. (Task 2)
3. Titles or prompts containing HTML or `<script>`: shown as plain text. (Task 8)
4. The IDE is running when the user applies: `state.vscdb` is not touched, renames still apply, the message says to quit the IDE. (Task 5)
5. `data.json` is corrupt: it is renamed to `data.json.broken`, never silently overwritten. (Task 4)

---

### Task 1: Claude scanner (agy)

**Files:** Create `scan.py`, `tests/__init__.py`, `tests/fake_home.py`, `tests/test_scan.py`

**Interfaces — Produces:**
- `scan.scan_claude(home: Path, cache: dict) -> list[dict]` raw sessions, main and sub-agents.
- `tests.fake_home.make_home(root: Path) -> Path` and `tests.fake_home.write_jsonl(path: Path, records: list[dict]) -> None`.

Log facts:
- Main logs: `<home>/.claude/projects/<dir>/<session-id>.jsonl`.
- Title: record `type=="custom-title"` field `customTitle` beats `type=="ai-title"` field `aiTitle`, which beats the first prompt cut to 70 chars.
- A user prompt: `type=="user"`, no `isMeta`, no `isSidechain`, text not starting with `<`, `Base directory`, `This session is being`, `Caveat:`, `[Request`.
- Files: assistant `tool_use` blocks named `Write` or `Edit`, `input.file_path`, extension in `(".md",".html",".docx",".pptx",".xlsx",".pdf",".drawio",".png",".csv")`. A record without `timestamp` uses the last timestamp seen.
- URLs: from message text with `<system-reminder>...</system-reminder>` blocks removed; skip localhost, 127.0.0.1 and example domains; keep the last 25.
- `tokens`: sum of `input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, counted once per `message.id`.
- `minutes`: sum of gaps between consecutive timestamps shorter than 300 s.
- Skip a session with no prompt or no tokens.
- Sub-agents: `<dir>/<parent-id>/subagents/agent-*.jsonl` with `agent-*.meta.json` `{agentType, description, model}`. `sub=True`, `parent=<parent-id>`, title = `description`.
- `full_tokens` = text characters // 3. `brief_tokens` = (title + first 6 prompts cut to 300 chars + first 10 file paths) characters // 3.

- [ ] **Step 1: Write `tests/fake_home.py` and the failing tests**

```python
class ClaudeScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = make_home(Path(self.tmp.name))
    def tearDown(self): self.tmp.cleanup()

    def test_main_session(self):
        s = next(s for s in scan.scan_claude(self.home, {}) if s["id"] == "aaa")
        self.assertEqual((s["tool"], s["sub"], s["title"], s["turns"], s["tokens"]), ("Claude", False, "Tên tự đặt", 2, 150))
        self.assertEqual([Path(f["path"]).name for f in s["files"]], ["plan.md"])      # code.py is not a document
        self.assertEqual(s["urls"][0]["url"], "https://github.com/obra/superpowers")   # the reminder URL is dropped
        self.assertTrue(s["files"][0]["at"])                                            # record had no timestamp

    def test_sub_agent_has_parent(self):
        s = next(s for s in scan.scan_claude(self.home, {}) if s["sub"])
        self.assertEqual((s["parent"], s["title"]), ("aaa", "Tra cứu repo"))

    def test_cut_off_last_line_is_skipped(self):
        log = self.home / ".claude/projects/p/aaa.jsonl"
        log.write_text(log.read_text() + '{"type":"user","mess')
        self.assertEqual(next(s for s in scan.scan_claude(self.home, {}) if s["id"] == "aaa")["turns"], 2)
```

`make_home` writes session `aaa` in `.claude/projects/p/`: an `ai-title` "Tiêu đề AI", a `custom-title` "Tên tự đặt", two user prompts, one assistant message (id `m1`, 100 input + 50 output tokens, repeated twice to prove de-duplication) with a `Write` of `<home>/Work/CCodex/plan.md` and an `Edit` of `<home>/Work/CCodex/code.py` in a record with no timestamp, text containing `https://github.com/obra/superpowers` and a `<system-reminder>https://noise.test/x</system-reminder>`. It creates `plan.md` on disk and one sub-agent under `aaa/subagents/`.

- [ ] **Step 2:** Run the test command. Expected: FAIL, `scan` has no attribute `scan_claude`.
- [ ] **Step 3:** Implement `scan_claude`. Stream line by line; ignore lines that are not valid JSON.
- [ ] **Step 4:** Run the test command. Expected: PASS.

### Task 2: Codex and agy scanners, cache (agy)

**Files:** Modify `scan.py`, `tests/fake_home.py`, `tests/test_scan.py`

**Interfaces — Produces:**
- `scan.scan_codex(home) -> list[dict]`, `scan.scan_agy(home) -> list[dict]`
- `scan.scan_all(home: Path, cache_path: Path | None = None) -> tuple[list[dict], list[str]]` (sessions newest first, warnings)

Facts:
- Codex: `<home>/.codex/state_5.sqlite`, table `threads(id,name,title,first_user_message,cwd,updated_at,tokens_used,source,originator,model)`; `updated_at` is Unix seconds. Parents: table `thread_spawn_edges(child_thread_id,parent_thread_id)`. Sub when `source` starts with `{"subagent` or `originator == "codex_exec"`. Title = `name` or `title` or first message.
- agy: `<home>/.gemini/antigravity/conversation_summaries.db` and `<home>/.gemini/antigravity-cli/conversation_summaries.db`, table `conversation_summaries(conversation_id,title,preview,workspace_uris,last_modified_time,nesting_depth,parent_conversation_id)`. `workspace_uris` is a JSON list of `file://` URIs. De-duplicate by id. Sub when `nesting_depth > 0` or `preview` starts with `[`.
- Codex and agy sessions have `files=[]`, `urls=[]` in this version.
- Cache: Claude logs total about 2.4 GB. `scan_claude` stores each parsed result in `cache[str(path)] = [mtime, size, session]` and reuses it while both match. `scan_all` loads and saves the cache as JSON at `cache_path`; an unreadable cache is ignored.

- [ ] **Step 1: Write the failing tests**

```python
    def test_all_three_tools(self):
        sessions, warnings = scan.scan_all(self.home)
        self.assertEqual({s["tool"] for s in sessions}, {"Claude", "Codex", "agy"})
        self.assertEqual(warnings, [])
        child = next(s for s in sessions if s["id"] == "codex-child")
        self.assertEqual((child["sub"], child["parent"]), (True, "codex-main"))
        self.assertEqual(sum(s["id"] == "agy-1" for s in sessions), 1)                 # present in both dbs

    def test_broken_source_does_not_hide_the_others(self):
        (self.home / ".codex/state_5.sqlite").write_bytes(b"not a database")
        sessions, warnings = scan.scan_all(self.home)
        self.assertIn("Claude", {s["tool"] for s in sessions})
        self.assertEqual(len(warnings), 1); self.assertIn("Codex", warnings[0])

    def test_cache_reused_until_file_changes(self):
        cache = {}; scan.scan_claude(self.home, cache)
        key = str(self.home / ".claude/projects/p/aaa.jsonl")
        cache[key][2]["title"] = "từ cache"
        self.assertEqual(next(s for s in scan.scan_claude(self.home, cache) if s["id"] == "aaa")["title"], "từ cache")
        with open(key, "a") as f: f.write("\n")
        self.assertEqual(next(s for s in scan.scan_claude(self.home, cache) if s["id"] == "aaa")["title"], "Tên tự đặt")
```

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the three functions. A source that does not exist is silent; a source that raises adds one warning naming it.
- [ ] **Step 4:** Run. Expected: PASS.

### Task 3: Rules (agy)

**Files:** Create `rules.py`, `tests/test_rules.py`

**Interfaces — Produces:**
- `rules.UNKNOWN = "Chưa phân loại"`
- `rules.folder_project(path: str, home: Path) -> str | None`
- `rules.project_for(session: dict, home: Path, choices: dict[str, str], tree: dict[str, str]) -> str`
- `rules.version_key(path: str) -> tuple[tuple[str, str], int]`
- `rules.mark_old(files: dict[str, str], overrides: dict[str, str]) -> dict[str, str]` — `files` maps path to last log timestamp; returns path to reason (only old ones).
- `rules.is_draft(path: str) -> bool`
- `rules.mask_url(url: str) -> str`

Values:
- Folder rules (relative to home): C-CodeX = `Work/ZP/formbuilder-main/ccodex`, `Work/CCodex`; ZP TH EDI = `Work/ZP/formbuilder-main/zp`; Presale = `Work/ZP/formbuilder-main/my-presale`; Web / Dojo = `Work/ZP/formbuilder-main/web`; Personal = `Work/ZP/formbuilder-main/personal`, `Work/wearos`, `Work/newtab-ext`.
- Title patterns (last resort, on `head` lowercased): C-CodeX `c-?codex`; ZP TH EDI `workato|thedi|formbuilder|rama\b`; Presale `presale|proposal|deal\b`; Web / Dojo `dojo|portal`; Personal `\bcv\b|phỏng vấn|pet `.
- `project_for` order: `choices[id]` > `tree[id]` > most common folder rule among the session's files > folder rule of `cwd` > title pattern > UNKNOWN.
- Version: suffix `_vN`/`-vN` gives N; suffix `_YYYYMMDD`/`-YYYY-MM-DD` gives the 8-digit number; no suffix gives 1. Key = (path without suffix, extension).
- Old: a lower version is old when the higher one was edited at the same time or later; "edited" = the later of the log timestamp and the file's mtime. Reason `đã có <name>`. A missing file is old with reason `đã xoá`. Override `"current"` removes it; override `"old"` adds reason `bạn đánh dấu cũ`.
- Draft: file name starts with `.` or `agy_brief`, or path contains `/.agents/`, `/.claude/`, `/memory/`, `/tmp/`, `/private/tmp/`, `/node_modules/`. (`x_draft_v1.md` is not a draft.)
- `mask_url`: replace with `***` the value of any query or fragment parameter whose name contains `token`, `sig`, `key`, `secret`, `password`, `auth`, `jwt`, `credential` (case-insensitive), and any `user:password@` part.

- [ ] **Step 1: Write the failing tests**

```python
    def test_project_order(self):
        s = {"id": "x", "files": [{"path": str(self.home / "Work/CCodex/a.md")}], "cwd": "", "head": "workato"}
        self.assertEqual(rules.project_for(s, self.home, {"x": "Mine"}, {"x": "Tree"}), "Mine")
        self.assertEqual(rules.project_for(s, self.home, {}, {"x": "Tree"}), "Tree")
        self.assertEqual(rules.project_for(s, self.home, {}, {}), "C-CodeX")
        self.assertEqual(rules.project_for({**s, "files": []}, self.home, {}, {}), "ZP TH EDI")
        self.assertEqual(rules.project_for({**s, "files": [], "head": "zzz"}, self.home, {}, {}), rules.UNKNOWN)

    def test_versions(self):
        old, new = self.make("plan.md", mtime=1000), self.make("plan_v2.md", mtime=2000)
        marked = rules.mark_old({old: "", new: ""}, {})
        self.assertEqual(marked, {old: "đã có plan_v2.md"})

    def test_lower_version_edited_later_is_kept(self):
        old, new = self.make("t.html", mtime=3000), self.make("t_v2.html", mtime=2000)
        self.assertEqual(rules.mark_old({old: "", new: ""}, {}), {})

    def test_deleted_and_override(self):
        a = self.make("a.md", mtime=1000); gone = str(self.dir / "gone.md")
        self.assertEqual(rules.mark_old({a: "", gone: ""}, {}), {gone: "đã xoá"})
        self.assertEqual(rules.mark_old({a: "", gone: ""}, {a: "old", gone: "current"}), {a: "bạn đánh dấu cũ"})

    def test_draft(self):
        self.assertTrue(rules.is_draft("/h/p/.agy-brief.md")); self.assertTrue(rules.is_draft("/h/p/.agents/t.md"))
        self.assertFalse(rules.is_draft("/h/p/lg_proposal_draft_v1.md"))

    def test_mask_url(self):
        self.assertEqual(rules.mask_url("https://u:pw@x.com/f?id=7&access_token=abc&X-Amz-Signature=zz"),
                         "https://***@x.com/f?id=7&access_token=***&X-Amz-Signature=***")
```

`self.make(name, mtime)` creates the file in a temporary directory and sets its mtime with `os.utime`. Log timestamps are `""` in these tests so mtime decides.

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. **Step 4:** Run. Expected: PASS.

### Task 4: Store and data assembly (agy)

**Files:** Create `store.py`, `build.py`, `tests/test_build.py`

**Interfaces — Consumes:** `scan.scan_all`, all of `rules`.
**Produces:**
- `store.data_dir(home) -> Path` = `<home>/.claude/project-hub`
- `store.load(home) -> dict` with keys `projects: list`, `choices: dict`, `renames: dict`, `moves: dict`, `pins: list`, `doc_state: dict`
- `store.update(home, change: Callable[[dict], None]) -> dict` — loads, applies, writes atomically (temp file + `os.replace`) under a `threading.Lock`.
- `build.tree_groups(home) -> dict[str, str]` session id to group name. DB: `<home>/Library/Application Support/Antigravity IDE/User/globalStorage/state.vscdb`, `ItemTable(key,value)`, key `Anthropic.claude-code`, JSON keys `sessionGroups:<workspace>` = `[{id,name,collapsed,sessionIds}]`. Ignore group `Other`; rename `Ccodex`→`C-CodeX`, `ZP`→`ZP TH EDI`.
- `build.build_data(home: Path) -> dict` — the `Data` contract.

Rules: a pending rename replaces `title`. `File.project` = `rules.folder_project(path)` or the session's project. `File.short` = path with `<home>/Work/ZP/formbuilder-main/` removed, else home replaced by `~`. `urls` and `last` pass through `rules.mask_url` for every URL they contain. `pending` = `len(renames) + len(moves)`. `projects` includes user-created empty ones.

- [ ] **Step 1: Write the failing tests**

```python
    def test_data_shape(self):
        d = build.build_data(self.home)
        s = next(s for s in d["sessions"] if s["id"] == "aaa")
        self.assertEqual(s["project"], "C-CodeX")
        self.assertEqual(set(s["files"][0]), {"path", "short", "at", "project", "old", "draft"})
        self.assertEqual(d["pending"], 0)

    def test_choices_and_rename_win(self):
        store.update(self.home, lambda x: (x["choices"].update(aaa="Mới"), x["moves"].update(aaa="Mới"), x["renames"].update(aaa="Đổi")))
        d = build.build_data(self.home)
        s = next(s for s in d["sessions"] if s["id"] == "aaa")
        self.assertEqual((s["project"], s["title"], d["pending"]), ("Mới", "Đổi", 2))
        self.assertIn("Mới", d["projects"])

    def test_corrupt_store_is_kept(self):
        p = store.data_dir(self.home) / "data.json"; p.parent.mkdir(parents=True, exist_ok=True); p.write_text("{oops")
        self.assertEqual(store.load(self.home)["pins"], [])
        self.assertEqual((p.parent / "data.json.broken").read_text(), "{oops")
```

- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run. Expected: PASS.

### Task 5: Apply to Claude Code history (agy)

**Files:** Create `apply.py`, `tests/test_apply.py`

**Interfaces — Consumes:** `store.load/update`, `store.data_dir`.
**Produces:**
- `apply.ide_running() -> bool` — `pgrep -f "Antigravity IDE.app/Contents/MacOS"` exit code 0.
- `apply.append_title(log: Path, session_id: str, title: str) -> None` — appends `{"type":"custom-title","sessionId":...,"customTitle":...}` plus newline; writes a newline first if the file does not end with one.
- `apply.apply_pending(home: Path, running: bool | None = None) -> dict` — `{"renamed","grouped","skipped","backup"}`.
- `apply.restore(home: Path, running: bool | None = None) -> Path` — copies the newest backup over `state.vscdb`; raises `RuntimeError` if the IDE is running or there is no backup.

Rules:
- Only Claude sessions that have a main log are applied. Codex and agy entries are removed from pending and listed in `skipped`.
- Renames are applied even when the IDE is running.
- Groups: if the IDE is running, leave `state.vscdb` untouched, keep the moves pending, add to `skipped`: `Thoát hẳn Antigravity IDE rồi bấm áp dụng lại để gom nhóm`.
- Otherwise copy `state.vscdb` to `<data_dir>/backups/state-<YYYYmmdd-HHMMSS>.vscdb` first. Then do the whole read-modify-write inside one `BEGIN IMMEDIATE` transaction and read the value back; raise `RuntimeError` if it differs. Find a session's log with `<home>/.claude/projects/*/<id>.jsonl`. Pick the workspace key in this order: (a) the `sessionGroups:` key whose groups already contain the id; (b) the existing key whose path is the longest prefix of the `cwd` in the log's **first** record that has one (one session records many different `cwd` values); (c) otherwise skip with `Không tìm thấy workspace của phiên <id>` and keep it pending. Never create a new `sessionGroups:` key. In that key: remove the id from every group, add it to the group whose name is the project (reverse the aliases: `C-CodeX`→existing `Ccodex` if present), creating `{id: uuid4, name, collapsed: false, sessionIds: []}` if absent. Moving to `Chưa phân loại` only removes it. All other JSON keys and database rows stay byte-for-byte equal in value.
- Applied entries are removed from `renames`/`moves`; `choices` stays.

- [ ] **Step 1: Write the failing tests**

```python
    def test_title_goes_on_its_own_line(self):
        log = Path(self.tmp.name) / "s.jsonl"; log.write_text('{"type":"user"}')        # no trailing newline
        apply.append_title(log, "s", "Tên mới")
        lines = log.read_text().splitlines()
        self.assertEqual(len(lines), 2); self.assertEqual(json.loads(lines[1])["customTitle"], "Tên mới")

    def test_ide_running_leaves_database_alone(self):
        store.update(self.home, lambda x: (x["renames"].update(aaa="T"), x["moves"].update(aaa="Mới")))
        before = self.db.read_bytes()
        r = apply.apply_pending(self.home, running=True)
        self.assertEqual((r["renamed"], r["grouped"]), (1, 0)); self.assertEqual(self.db.read_bytes(), before)
        self.assertIn("aaa", store.load(self.home)["moves"])

    def test_group_written_with_backup_and_restore(self):
        store.update(self.home, lambda x: x["moves"].update(aaa="Mới"))
        before = self.read_state()
        r = apply.apply_pending(self.home, running=False)
        after = self.read_state()
        groups = after[f"sessionGroups:{self.workspace}"]
        self.assertEqual([g["name"] for g in groups if "aaa" in g["sessionIds"]], ["Mới"])
        self.assertEqual(after["hiddenSessionIds"], before["hiddenSessionIds"])
        self.assertTrue(Path(r["backup"]).exists())
        apply.restore(self.home, running=False)
        self.assertEqual(self.read_state(), before)

    def test_log_cwd_in_a_subfolder_uses_the_workspace_key(self):
        # session "bbb" is in no group yet; its first record's cwd is a subfolder, later records move elsewhere
        store.update(self.home, lambda x: x["moves"].update(bbb="Mới"))
        r = apply.apply_pending(self.home, running=False)
        state = self.read_state()
        self.assertEqual(r["grouped"], 1)
        self.assertEqual([k for k in state if k.startswith("sessionGroups:")], [f"sessionGroups:{self.workspace}"])
        self.assertIn("bbb", next(g for g in state[f"sessionGroups:{self.workspace}"] if g["name"] == "Mới")["sessionIds"])

    def test_unknown_workspace_is_skipped(self):
        store.update(self.home, lambda x: x["moves"].update(ccc="Mới"))   # cwd outside every workspace
        before = self.read_state()
        r = apply.apply_pending(self.home, running=False)
        self.assertEqual(r["grouped"], 0); self.assertEqual(self.read_state(), before)
        self.assertIn("ccc", store.load(self.home)["moves"])
```

`fake_home` must create `state.vscdb` with `ItemTable(key TEXT PRIMARY KEY, value BLOB)`, one `Anthropic.claude-code` row containing a group `Cũ` holding `aaa` plus `hiddenSessionIds: ["z"]`, and one unrelated row. Session `aaa`'s records carry `cwd` = `self.workspace`. Session `bbb` (main log, one prompt, some tokens) has first `cwd` = `self.workspace + "/sub/dir"` and a later record with `cwd` = `/somewhere/else`. Session `ccc` has `cwd` = `/somewhere/else` only.

- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run. Expected: PASS.

### Task 6: Server and CLI (agy)

**Files:** Create `server.py`, `hub.py`, `tests/test_server.py`

**Interfaces — Consumes:** `build.build_data`, `store.update`, `apply.apply_pending`, `apply.ide_running`, `apply.restore`.
**Produces:**
- `server.make_server(home: Path, port: int, token: str, opener=None) -> ThreadingHTTPServer` — `opener(path: str)` defaults to `subprocess.run(["open", path])`. The API contract above. `page.html` is read from the folder of `server.py`.
- `hub.py` commands (default `--home` is `Path.home()`):
  - `open [--from YYYY-MM-DD] [--to YYYY-MM-DD]` — reuse the server if `/api/ping` on port 8765 answers `project-hub`, else start `serve` detached (`start_new_session=True`, output to `<data_dir>/server.log`); open `http://127.0.0.1:8765/?from=..&to=..` in the browser; print the URL.
  - `serve [--port 8765]` — random token via `secrets.token_urlsafe(24)`; write `<data_dir>/server.json` `{pid, port}`.
  - `stop`
  - `current` — prints JSON `{"session_id": env CLAUDE_CODE_SESSION_ID or "", "assigned": str|null, "guess": str|null, "projects": [str]}`
  - `assign <session_id> <project>` — sets `choices` and `moves`.
  - `digest [--from] [--to] [--full]` — prints JSON `{"sessions":[{id,tool,title,project,prompts?,files}], "estimated_tokens": int}` for main sessions with no entry in `choices`; `--full` includes the log path of each.
  - `regroup <file.json>` — file is `{session_id: project}`; skips ids already in `choices`; prints `{"changed": int, "kept": int}`.
  - `restore`

`/api/open` accepts only a path that appears in the current data with a document extension. Cache the last `build_data` result in memory for that check.

- [ ] **Step 1: Write the failing tests** (start the server on port 0 in a thread, use `http.client`)

```python
    def test_guard(self):
        self.assertEqual(self.get("/api/data", token=None)[0], 403)
        self.assertEqual(self.get("/api/data", host="evil.test")[0], 403)
        self.assertEqual(self.get("/api/ping", token=None)[0], 200)

    def test_data_and_pin(self):
        path = next(s for s in self.get("/api/data")[1]["sessions"] if s["id"] == "aaa")["files"][0]["path"]
        self.assertEqual(self.post("/api/pin", {"project": "C-CodeX", "path": path, "on": True})[0], 200)
        self.assertEqual(self.get("/api/data")[1]["pins"], [{"project": "C-CodeX", "path": path}])

    def test_open_only_listed_documents(self):
        self.get("/api/data")
        self.assertEqual(self.post("/api/open", {"path": "/etc/passwd"})[0], 404)
        self.assertEqual(self.opened, [])

    def test_bad_body(self):
        self.assertEqual(self.post("/api/rename", {"id": "aaa"})[0], 400)
```

`self.opened` is the list the fake `opener` appends to. `self.get`/`self.post` return `(status, parsed_json)`.

- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run. Expected: PASS.

### Task 7: Backend review and fix (Codex)

**Files:** any file from Tasks 1-6.

- [ ] **Step 1:** Run the test command and paste the output.
- [ ] **Step 2:** Review against `docs/spec.md`, this plan and the Review Focus list. Look hardest at: writes to `state.vscdb` and session logs, the server guard, `/api/open`, secrets reaching the page.
- [ ] **Step 3:** For each real defect add a failing test, then fix it.
- [ ] **Step 4:** Run the tests. Report findings as `file:line`, what changed, raw test output.

### Task 8: Web page (Codex builds, Claude reviews)

**Files:** Create `page.html`

**Interfaces — Consumes:** the API contract and `Data`. Develop against `tests/sample_data.json`.

Start from `docs/mockup.html` and keep its layout, styles and Vietnamese copy. Changes:
- The documents, links count and pins shown for project P are the files with `File.project == P`, taken from any session. The session table lists sessions with `Session.project == P`.
- `var TOKEN = "__TOKEN__";` Data comes from `GET /api/data`; show `Đang đọc log…` while loading, and an error with a `Thử lại` button if it fails.
- Pins, rename, move, new group go through the API, then reload data. Remove `localStorage` pins.
- `Mở` calls `POST /api/open` (browsers block `file://` links from http pages).
- Apply dialog: show `apply-preview`, the real `Áp dụng` button calls `/api/apply` and shows the result. When `ide_running`, say that groups need the IDE closed.
- Regroup dialog: the button copies `/project-hub gom [--from D] [--to D] [--full]`.
- Sub-agent rows fold under their parent row behind `N sub-agent`; sub-agents whose parent is not listed become one expandable line per day `N lượt sub-agent không rõ phiên cha`.
- Documents tab: a checkbox `Hiện cả file nháp` (drafts hidden by default everywhere) and per row a button `Đánh dấu cũ` or `Đánh dấu mới nhất`.
- `?from=` and `?to=` preset the custom date range.
- `warnings` show as one line above the filters.
- All text from data is set with `textContent`, never `innerHTML`.

- [ ] **Step 1:** Write `page.html`.
- [ ] **Step 2 (Claude):** `tests/ui_check.py` with Playwright against a real server on a fake home: no JS errors, no horizontal overflow at 1440 and 390 px, contrast ≥ 4.5, pin survives reload, a session titled `<img src=x onerror=alert(1)>` shows as text.

### Task 9: Skill, install, end-to-end, sign-off (Claude)

**Files:** Create `SKILL.md`

- [ ] **Step 1:** `SKILL.md`: trigger `/project-hub`. Flow: run `hub.py current`; if not assigned, propose the guess (or list projects, newest first) and ask the user; `assign`; `open`. `/project-hub gom`: `digest`, propose a project per session as a table, write only after the user agrees, `regroup`.
- [ ] **Step 2:** Link `~/.claude/skills/project-hub` to this folder.
- [ ] **Step 3:** Run on real data. First scan and second (cached) scan timed.
- [ ] **Step 4:** Run apply against a **copy** of the real `state.vscdb` in a fake home and diff every other key.
- [ ] **Step 5:** Final review, all tests, report to the user. Writing to the real `state.vscdb` happens only when the user presses the button.
