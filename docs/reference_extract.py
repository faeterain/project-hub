"""Throwaway: pull real session data from Claude Code logs to fill the design mockup."""
import collections, glob, json, os, re, sqlite3, datetime as dt

H = os.path.expanduser("~")
W = H + "/Work/ZP/formbuilder-main/"
HERE = os.path.dirname(os.path.abspath(__file__))
PROJECTS = [("C-CodeX", (W + "ccodex", H + "/Work/CCodex"), r"c-?codex"),
            ("ZP TH EDI", (W + "zp/",), r"workato|thedi|formbuilder|rama\b"),
            ("Presale", (W + "my-presale",), r"presale|proposal|deal\b"),
            ("Web / Dojo", (W + "web/",), r"dojo|portal"),
            ("Personal", (W + "personal/", H + "/Work/wearos", H + "/Work/newtab"), r"\bcv\b|phỏng vấn|pet ")]
DOC = (".md", ".html", ".docx", ".pptx", ".xlsx", ".pdf", ".drawio", ".png", ".csv")
NOISE = ("/.claude/", "/private/tmp/", "/.agents/", "/node_modules/", "/memory/")
URL = re.compile(r"https?://[^\s<>\"'`)\]|\\]+")
UNKNOWN = "Chưa phân loại"
ALIAS = {"Ccodex": "C-CodeX", "ZP": "ZP TH EDI"}


def query(path, sql):
    """Read-only look at another app's SQLite file."""
    if not os.path.exists(path):
        return []
    con = sqlite3.connect(f"file:{path}?immutable=1", uri=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


GROUPS = {}  # session id -> group the user made in the Claude Code tree
for (value,) in query(H + "/Library/Application Support/Antigravity IDE/User/globalStorage/state.vscdb",
                      "select value from ItemTable where key='Anthropic.claude-code'"):
    for k, groups in json.loads(value).items():
        if k.startswith("sessionGroups:"):
            for g in groups:
                if g["name"] != "Other":
                    GROUPS.update({i: ALIAS.get(g["name"], g["name"]) for i in g["sessionIds"]})


def guess(path, title):
    return project_of(path.rstrip("/") + "/") or next((n for n, _, pat in PROJECTS if re.search(pat, title.lower())), UNKNOWN)


def project_of(path):
    return next((n for n, roots, _ in PROJECTS if path.startswith(roots)), None)


def text_of(content):
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


sessions, full_chars, digest_chars = [], 0, 0
for f in glob.glob(H + "/.claude/projects/*/*.jsonl"):
    title = model = custom = ""
    prompts, files, urls, hits, seen, times = [], {}, {}, collections.Counter(), set(), []
    tokens = chars = 0
    for line in open(f, errors="ignore"):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get("type") == "ai-title":
            title = o.get("aiTitle", title)
        if o.get("type") == "custom-title":
            custom = o.get("customTitle", custom)
        if o.get("isSidechain"):
            continue
        ts = o.get("timestamp")
        if ts:
            times.append(dt.datetime.fromisoformat(ts.replace("Z", "+00:00")))
        m = o.get("message")
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        t = text_of(c).strip()
        full_chars += len(t)
        chars += len(t)
        if o.get("type") == "user" and t and not o.get("isMeta") and not t.startswith(("<", "Base directory", "This session is being", "Caveat:", "[Request")):
            prompts.append(t)
        for u in URL.findall(t) if not o.get("isMeta") else []:
            u = u.split("?")[0].rstrip(".,:;*_")
            if len(u) > 14 and not re.search(r"localhost|127\.0\.0\.1|example\.|schemas?\.|definite\.app|claude\.com/claude-code|\$|\{|<", u):
                urls[u] = ts or (times[-1].isoformat() if times else "")
        if o.get("type") == "assistant":
            model = m.get("model", model)
            if m.get("id") not in seen:
                seen.add(m.get("id"))
                use = m.get("usage") or {}
                tokens += sum(use.get(k, 0) or 0 for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        for b in c if isinstance(c, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("Write", "Edit"):
                p = (b.get("input") or {}).get("file_path", "")
                if project_of(p):
                    hits[project_of(p)] += 1
                if p.lower().endswith(DOC) and not os.path.basename(p).startswith((".", "agy_brief")) and not any(x in p for x in NOISE):
                    files[p] = ts or (times[-1].isoformat() if times else "")
    if not prompts or not times or not tokens:
        continue
    times.sort()
    work = sum(s for a, b in zip(times, times[1:]) if (s := (b - a).total_seconds()) < 300)
    name = custom or title or prompts[0][:70]
    if hits:
        project = hits.most_common(1)[0][0]
    else:
        head = (name + " " + " ".join(prompts[:3])).lower()
        project = next((n for n, _, pat in PROJECTS if re.search(pat, head)), UNKNOWN)
    sid = os.path.basename(f)[:-6]
    project = GROUPS.get(sid, project)
    brief = len(name) + sum(len(p[:300]) for p in prompts[:6]) + sum(len(p) for p in list(files)[:10])
    digest_chars += brief
    sessions.append({"id": sid, "tool": "Claude", "sub": False, "title": name, "project": project,
                     "start": times[0].isoformat(), "end": times[-1].isoformat(), "minutes": round(work / 60),
                     "tokens": tokens, "turns": len(prompts), "full": chars // 3, "brief": brief // 3, "model": model.replace("claude-", ""),
                     "last": " ".join(prompts[-1].split())[:160],
                     "files": [{"path": p, "at": a} for p, a in files.items()],
                     "urls": [{"url": u, "at": a} for u, a in list(urls.items())[-25:]]})

def row(sid, tool, is_sub, title, project, end, tokens=0, model="", parent=""):
    return {"parent": parent, "id": sid, "tool": tool, "sub": is_sub, "title": " ".join(title.split())[:90] or "(không tên)", "project": project,
            "start": end, "end": end, "minutes": 0, "tokens": tokens, "turns": 0, "full": 0, "brief": 0,
            "model": model, "last": "", "files": [], "urls": []}


parents = {s["id"]: s["project"] for s in sessions}
for meta in glob.glob(H + "/.claude/projects/*/*/subagents/*.meta.json"):
    log, parent = meta[:-10] + ".jsonl", meta.split("/")[-3]
    if not os.path.exists(log):
        continue
    info = json.load(open(meta))
    end = dt.datetime.fromtimestamp(os.path.getmtime(log), dt.timezone.utc).isoformat()
    sessions.append(row(os.path.basename(log)[:-6], "Claude", True, info.get("description", ""), parents.get(parent, UNKNOWN),
                        end, model=info.get("model", "").replace("claude-", ""), parent=parent))

spawned = dict(query(H + "/.codex/state_5.sqlite", "select child_thread_id, parent_thread_id from thread_spawn_edges"))
for sid, title, first, cwd, updated, tokens, source, origin, model in query(
        H + "/.codex/state_5.sqlite",
        "select id, coalesce(nullif(name,''), title), first_user_message, cwd, updated_at, tokens_used, source, originator, model from threads"):
    title = title or first or ""
    is_sub = source.startswith('{"subagent') or origin == "codex_exec"
    sessions.append(row(sid, "Codex", is_sub, title, guess(cwd, title + " " + (first or "")[:800]), dt.datetime.fromtimestamp(updated, dt.timezone.utc).isoformat(),
                        tokens, model or "", spawned.get(sid, "")))

seen_agy = set()
for d in ("antigravity", "antigravity-cli"):
    for sid, title, preview, uris, modified, depth, parent in query(
            H + f"/.gemini/{d}/conversation_summaries.db",
            "select conversation_id, title, preview, workspace_uris, last_modified_time, nesting_depth, parent_conversation_id from conversation_summaries"):
        if sid in seen_agy:
            continue
        seen_agy.add(sid)
        name = title or preview or ""
        cwd = (json.loads(uris or "[]") or [""])[0].replace("file://", "")
        is_sub = (depth or 0) > 0 or (preview or "").startswith("[")
        end = dt.datetime.fromisoformat(str(modified)).isoformat()
        sessions.append(row(sid, "agy", is_sub, name, guess(cwd, name + " " + (preview or "")[:800]), end, parent=parent or ""))

def version(p):
    """(same-document key, version number); no _vN suffix counts as v1."""
    m = re.match(r"(.*)[_-][vV](\d+)(\.\w+)$", p)
    if m:
        return (m[1], m[3]), int(m[2])
    return os.path.splitext(p), 1


edited = {}
for s in sessions:
    for x in s["files"]:
        edited[x["path"]] = max(x["at"], edited.get(x["path"], ""))
best = {}
for p in edited:
    k, n = version(p)
    if n > best.get(k, (0, ""))[0]:
        best[k] = (n, p)
for s in sessions:
    for x in s["files"]:
        k, n = version(x["path"])
        top, newer = best[k]
        # a lower version edited after the higher one may be the live file, so keep both
        if top > n and edited[newer] >= edited[x["path"]]:
            x["old"] = "đã có " + os.path.basename(newer)
        elif not os.path.exists(x["path"]):
            x["old"] = "đã xoá"
        x["short"] = x["path"].replace(W, "").replace(H, "~")

sessions.sort(key=lambda s: s["end"], reverse=True)
for s in sessions:
    for x in s["files"]:
        k, n = version(x["path"])
        if best[k][0] > n and edited[best[k][1]] >= edited[x["path"]]:
            assert x.get("old"), x["path"]
data = json.dumps(sessions, ensure_ascii=False).replace("</", "<\\/")
for src, dst in (("template.html", "mockup.html"), ("template_v2.html", "mockup_v2.html")):
    if os.path.exists(f"{HERE}/{src}"):
        open(f"{HERE}/{dst}", "w").write(open(f"{HERE}/{src}").read().replace("/*DATA*/[]", data))
ids = {s["id"] for s in sessions}
print("sub-agents with a known parent:", sum(s["sub"] and s.get("parent") in ids for s in sessions), "of", sum(s["sub"] for s in sessions))
print("sessions", len(sessions), dict(collections.Counter((s["tool"], "sub" if s["sub"] else "chính") for s in sessions)))
for n, c in collections.Counter(s["project"] for s in sessions).most_common():
    print(f"  {n:16} {c}")
print(f"full chat text ~{full_chars/3/1e6:.1f}M tokens, digest ~{digest_chars/3/1e3:.0f}k tokens")
