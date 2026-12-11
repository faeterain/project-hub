import json
import sqlite3
from pathlib import Path


def write_jsonl(path: Path, records: list[dict]) -> None:
    """Write records as newline-delimited JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def make_home(root: Path, with_ide: bool = False) -> Path:
    """Create a temporary fake home directory for project-hub tests."""
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    workspace = str(home / "Work/CCodex")

    plan_md = home / "Work/CCodex/plan.md"
    plan_md.parent.mkdir(parents=True, exist_ok=True)
    plan_md.write_text("# Plan\n", encoding="utf-8")
    code_py = home / "Work/CCodex/code.py"
    code_py.write_text("print(1)\n", encoding="utf-8")

    records = [
        {
            "type": "user",
            "timestamp": "2026-12-11T04:00:00Z",
            "cwd": str(home / "Work/CCodex"),
            "message": {"role": "user", "content": "Lập kế hoạch cho dự án"},
        },
        {
            "type": "assistant",
            "timestamp": "2026-12-11T04:01:00Z",
            "message": {
                "id": "m1",
                "model": "claude-sonnet-4-6",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "content": [
                    {
                        "type": "text",
                        "text": "Xem https://github.com/obra/superpowers <system-reminder>https://noise.test/x</system-reminder>",
                    }
                ],
            },
        },
        {
            "type": "assistant",
            "message": {
                "id": "m1",
                "model": "claude-sonnet-4-6",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "content": [
                    {"type": "tool_use", "name": "Write", "input": {"file_path": str(plan_md)}},
                    {"type": "tool_use", "name": "Edit", "input": {"file_path": str(code_py)}},
                ],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-12-11T04:02:00Z",
            "message": {"role": "user", "content": "Cập nhật thêm chi tiết"},
        },
        {"type": "ai-title", "sessionId": "aaa", "aiTitle": "Tiêu đề AI"},
        {"type": "custom-title", "sessionId": "aaa", "customTitle": "Tên tự đặt"},
    ]
    write_jsonl(home / ".claude/projects/p/aaa.jsonl", records)

    sub_dir = home / ".claude/projects/p/aaa/subagents"
    write_jsonl(
        sub_dir / "agent-sub1.jsonl",
        [{"type": "user", "timestamp": "2026-12-11T04:01:30Z", "message": {"role": "user", "content": "Tìm repo"}}],
    )
    (sub_dir / "agent-sub1.meta.json").write_text(
        json.dumps(
            {
                "agentType": "Explore",
                "description": "Tra cứu repo",
                "model": "claude-haiku-4-5",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    codex_db = home / ".codex/state_5.sqlite"
    codex_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(codex_db) as con:
        con.execute(
            "CREATE TABLE threads (id TEXT PRIMARY KEY, name TEXT, title TEXT, first_user_message TEXT, "
            "cwd TEXT, updated_at INTEGER, tokens_used INTEGER, source TEXT, originator TEXT, model TEXT)"
        )
        con.execute("CREATE TABLE thread_spawn_edges (child_thread_id TEXT, parent_thread_id TEXT)")
        con.execute(
            "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("codex-main", "", "Codex main", "Check workato flow", str(home / "Work/ZP/formbuilder-main/zp"), 1765425600, 500, "cli", "codex_cli", "gpt-5"),
        )
        con.execute(
            "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("codex-child", "Review", "", "Review code", str(home / "Work/ZP/formbuilder-main/zp"), 1765425660, 200, '{"subagent":true}', "codex_exec", "gpt-5"),
        )
        con.execute("INSERT INTO thread_spawn_edges VALUES (?, ?)", ("codex-child", "codex-main"))

    for d in ("antigravity", "antigravity-cli"):
        agy_db = home / f".gemini/{d}/conversation_summaries.db"
        agy_db.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(agy_db) as con:
            con.execute(
                "CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, "
                "workspace_uris TEXT, last_modified_time TEXT, nesting_depth INTEGER, parent_conversation_id TEXT)"
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("agy-1", "Agy task", "Build dojo page", json.dumps([f"file://{home / 'Work/ZP/formbuilder-main/web'}"]), "2026-12-11T03:00:00Z", 0, ""),
            )

    write_jsonl(
        home / ".claude/projects/p/bbb.jsonl",
        [
            {
                "type": "user",
                "timestamp": "2026-12-11T02:00:00Z",
                "cwd": workspace + "/sub/dir",
                "message": {"role": "user", "content": "Phiên bbb"},
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-11T02:01:00Z",
                "cwd": "/somewhere/else",
                "message": {
                    "id": "mb1",
                    "model": "claude-sonnet-4-6",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "content": [{"type": "text", "text": "ok"}],
                },
            },
        ],
    )
    write_jsonl(
        home / ".claude/projects/p/ccc.jsonl",
        [
            {
                "type": "user",
                "timestamp": "2026-12-11T01:00:00Z",
                "cwd": "/somewhere/else",
                "message": {"role": "user", "content": "Phiên ccc"},
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-11T01:01:00Z",
                "cwd": "/somewhere/else",
                "message": {
                    "id": "mc1",
                    "model": "claude-sonnet-4-6",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "content": [{"type": "text", "text": "ok"}],
                },
            },
        ],
    )

    if with_ide:
        add_ide_state(home, workspace)

    return home


def add_ide_state(home: Path, workspace: str) -> Path:
    """Create a fake Antigravity IDE state.vscdb with group Cũ holding aaa."""
    db = home / "Library/Application Support/Antigravity IDE/User/globalStorage/state.vscdb"
    db.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "hiddenSessionIds": ["z"],
        f"sessionGroups:{workspace}": [
            {"id": "g-old", "name": "Cũ", "collapsed": False, "sessionIds": ["aaa"]}
        ],
    }
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB)")
        con.execute("INSERT INTO ItemTable VALUES (?, ?)", ("Anthropic.claude-code", json.dumps(payload, ensure_ascii=False).encode("utf-8")))
        con.execute("INSERT INTO ItemTable VALUES (?, ?)", ("other.extension", b'{"keep":1}'))
    return db
