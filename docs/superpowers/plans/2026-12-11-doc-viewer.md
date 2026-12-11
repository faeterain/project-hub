# In-page document viewer: spec and plan

## Intent

The user reads documents agents made without opening another app. One viewer panel in the web
page for every format, low memory: nothing stays running after a file is converted.

Scope: documents from sessions, including Office/PDF files made by scripts (Claude logs only;
Codex and agy sessions have no file lists, known gap).

## Approaches considered

1. **macOS Quick Look (`qlmanage`) for Office, chosen.** No install, 0.1-0.5 s and 35-118 MB per
   file, then exits. docx/xlsx render well; pptx needs its PDF attachments turned into PNG (`sips`).
   `qlmanage` produces nothing for markdown, so markdown uses a vendored `vendor/markdown-it.min.js`.
2. flyfish-dev/file-viewer: one browser library for all formats, about 40 MB of assets.
3. Porting cweijan/vscode-office viewers: React inside VS Code webview messaging, needs a build chain.

## Global constraints

- Python 3 standard library only. No pip packages. macOS.
- Writes only under `<home>/.claude/project-hub/`.
- Server stays bound to 127.0.0.1 with the existing Host check.
- Document content is untrusted: it must never be able to read the API token or reach the network.
- Every file stays under 400 lines. Existing tests keep passing: `python3 -m unittest discover -s tests -t .`

## Task 1: find Office/PDF files made by scripts

Files: create `found.py`; modify `scan.py`; create `tests/test_found.py`.

Today `scan._parse_claude_main` lists only `file_path` of `Write`/`Edit` tool calls.
Add: files ending `.docx .xlsx .pptx .pdf` (case-insensitive) that are mentioned in
(a) the `command` of a `Bash` tool_use, or (b) assistant text (including markdown link targets).

Candidate paths:
- quoted paths, also with spaces: `--out "/a/My Report.xlsx"`
- unquoted tokens: `python3 make.py --out report.docx`, `-o=report.docx`
- markdown link targets: `[x](docs/a%20b.pptx)` (URL-decode)
- `~` expands to the user's home passed to the scanner if available, else `os.path.expanduser`
- relative paths resolve against that record's `cwd` (fall back to the last seen cwd)
- ignore anything that is part of an `http(s)://` URL, names starting `~$`, paths containing `/node_modules/`

Keep a candidate only if, at parse time, it is an existing regular file AND its creation time
(`st_birthtime`, when the platform has it) or modification time is inside
`[session start - 60 s, session end + 600 s]`. This separates files the session produced from
inputs it only read.

Output: same `files` dict as Write/Edit: key = absolute normalised path, value = timestamp of the
last mention. A malformed command or an absurdly long string must never raise or hang (bound the
text you run regexes on; no catastrophic backtracking). Bump `scan.CACHE_VERSION` to 3.

Tests (use real temp files and `os.utime`): the three path forms are found; a file whose times are
outside the window is not; a missing file is not; a URL ending `.pdf` is not; `~$x.docx` is not.

## Task 2: preview backend

Files: create `preview.py`, `tests/test_preview.py`; modify `server.py`.
`vendor/markdown-it.min.js` is already in the repo: read it, do not edit it.

### API

`POST /api/view` body `{"path": "<absolute path>"}`, needs `X-Hub-Token` like other `/api/*`.
Success 200: `{"url": "/view/<ticket>/<name>", "kind": "<kind>"}`

| extension | kind | `<name>` | how it is built |
|---|---|---|---|
| .docx .xlsx .pptx | office | Preview.html | `qlmanage -p -o <tmpdir> <file>`, output is `<tmpdir>/*.qlpreview/Preview.html` plus attachments |
| .md | markdown | markdown.html | self-contained page: inline markdown-it with `html: false`, `linkify: true`, links get `target="_blank" rel="noopener noreferrer"` |
| .html | html | page.html | byte copy |
| .csv | text | text.html | escaped inside `<pre>` |
| .pdf | pdf | document.pdf | byte copy |
| .png | image | image.png | byte copy |

Errors, body `{"error": "<Vietnamese sentence>"}`:
- 404 not an allowed file: reuse exactly the `/api/open` rule (path listed in current data, extension
  in `scan.DOC_EXTS`, not a symlink, regular file, no executable bit). Move that rule into one method
  used by both routes.
- 415 `.drawio` and any other extension: "Chưa xem được loại file này"
- 413 larger than 50 MB: "File lớn hơn 50 MB"
- 500 conversion failed or timed out: "Không chuyển được file này"

The markdown/text page style: dark (`#121211` background, `#f3f2ee` text), readable column about
820 px, 15px/1.65 system font, tables with visible borders that scroll horizontally, code blocks
that scroll. Page has `<meta charset="utf-8">` and viewport meta. Markdown source is embedded as a
JSON string with `<` escaped as `<`, so `</script>` in a document cannot break out.

### PowerPoint images

Quick Look HTML references `AttachmentN.pdf` as images, which Chrome cannot show. After
conversion, turn every `*.pdf` attachment into PNG with `sips -s format png <pdf> --out <png>`,
at most 8 in parallel, and rewrite the references in all `*.html` and `*.css` files of the preview.
A single failed attachment must not fail the whole preview.

### Cache and tickets

- Cache directory: `<home>/.claude/project-hub/preview/<key>/`, key = hex sha256 of
  `path|st_mtime_ns|st_size` (first 32 chars). Build in a temp directory next to it, then rename,
  so a half-built preview is never served. An existing complete directory is reused.
- A per-key lock so a double click converts once.
- `make_server` deletes the whole preview cache on start.
- Each successful `/api/view` creates `ticket = secrets.token_urlsafe(24)` and the server remembers
  ticket -> cache directory (in memory).
- Subprocess timeout 40 s. No shell. Pass the source path as a single argument.

### Serving `GET /view/<ticket>/<name>`

No `X-Hub-Token` (an iframe cannot send it). Host check still applies. Never put the API token in
this URL. 404 for unknown ticket, `..`, absolute or nested-outside names, symlinks, non-files.
Resolve and verify the result is inside the ticket's directory.

Headers on every response: `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
`Cache-Control: no-store`, correct `Content-Type` by extension (html, css, js, png, jpg, gif, svg,
pdf; otherwise `application/octet-stream`).

For every type except `.pdf` and `.png`/`.jpg`/`.gif` also send `Content-Security-Policy`, with
`P = http://<Host header>/view/<ticket>/`:

```
sandbox allow-scripts; default-src 'none'; script-src P 'unsafe-inline'; style-src P 'unsafe-inline';
img-src P data:; font-src P data:; frame-src P; connect-src 'none'; form-action 'none'; base-uri 'none'
```

(one header line). Only for `markdown.html` the sandbox directive is
`sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox`.

### Injection for tests

`make_server(home, port, token, opener=None, quicklook=None, to_png=None)`:
`quicklook(src: str, outdir: str) -> None` and `to_png(pdf: str, png: str) -> None`; defaults run
`qlmanage` and `sips`. Tests inject fakes and must not need the real tools.

Tests: each kind returns the right url/kind; unlisted path 404; `.drawio` 415; oversize 413; failing
converter 500 and no leftover cache directory; second view reuses the cache (converter called once);
traversal `/view/<ticket>/../x` and unknown ticket 404; CSP present on HTML and absent on PDF;
`/view` rejects a foreign Host; pptx references rewritten to PNG; `</script>` in markdown stays inert.

## Task 3: viewer panel (Claude)

Files: `page.html`, `tests/ui_check.py`. Clicking a document name opens a panel over the page with
one iframe (`sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"`, none for pdf),
a "Mở bằng app" button (existing `/api/open`) and "Đóng". Closing removes the iframe.

## Task 4: review (Codex), then sign-off (Claude)

Codex reviews and fixes tasks 1-3. Claude runs the full tests, the browser check and real
conversions.
