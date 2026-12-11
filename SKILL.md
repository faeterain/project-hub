---
name: project-hub
description: Opens a local web page listing every Claude Code, Codex and agy session grouped by project, with the documents and links each used, pins, rename and regroup. Use when the user types /project-hub, asks where a document or link from an earlier session went, which session to continue, or to group sessions by project ("gom nhóm session").
---

# project-hub

All commands: `python3 ~/.claude/skills/project-hub/hub.py <command>`. Talk to the user in Vietnamese.

## /project-hub

1. Run `current`. It prints `session_id`, `assigned`, `guess`, `projects`.
2. If `assigned` is null:
   - Conversation already has work in it: decide the project from what was discussed (`guess` is a hint from file paths), then ask one question to confirm.
   - New conversation: list `projects` (already newest first) and let the user pick one or type a new name.
   - Then run `assign <session_id> "<project>"`.
3. Run `open` (add `--from YYYY-MM-DD --to YYYY-MM-DD` if the user named a period). Give the user the URL it prints.

## /project-hub gom [--from D] [--to D] [--full]

Regroups old sessions by reading them. Only on request.

1. Run `digest` with the same options. It lists sessions the user has not assigned, with `estimated_tokens`.
2. If the estimate is above 100000, say the number and ask before reading.
3. Without `--full`, decide from title, prompts and files. Read a session log only when those are not enough. With `--full`, read the logs.
4. Show a table: session title, current project, proposed project. Write nothing until the user agrees.
5. Save `{"<session_id>": "<project>"}` to a file in the scratchpad and run `regroup <file>`. It never changes sessions the user assigned.

## Other

- `stop` stops the web server.
- `restore` puts back the IDE history database from the last backup. The IDE must be fully quit.
- Applying names and groups to the Claude Code history tree happens only from the button on the web page.
