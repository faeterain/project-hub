"""Resumable parser for one Claude Code main session log."""

import bisect
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re

import found

DOC_EXTS = (".md", ".html", ".docx", ".pptx", ".xlsx", ".pdf", ".drawio", ".png", ".csv")
PROMPT_SKIP = ("<", "Base directory", "This session is being", "Caveat:", "[Request")
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
URL_RE = re.compile(r"https?://[^\s<>\"'`)\]|\\]+")
URL_SKIP_RE = re.compile(r"localhost|127\.0\.0\.1|example\.|schemas?\.|definite\.app|claude\.com/claude-code|\$|\{|<")
REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_TS_RE = re.compile(r'\{"type":"api-request","sessionId":"[^"\\]*","id":"[^"\\]*","timestamp":"([^"\\]+)",')
TIME_WINDOW = 2048
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_US = timedelta(microseconds=1)
_USAGE_FIELDS = (
    ("input", "input_tokens"),
    ("output", "output_tokens"),
    ("cache_read", "cache_read_input_tokens"),
    ("cache_write", "cache_creation_input_tokens"),
)


def _iso_utc(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def _work(times: list[int]) -> int:
    """Microseconds between neighbouring sorted timestamps, leaving out pauses of 5 minutes or more."""
    return sum(gap for a, b in zip(times, times[1:]) if 0 <= (gap := b - a) < 300_000_000)


def _is_turn_file(path: str, turn_start_ts: float, end_ts: float) -> bool:
    """Return True if path is an existing regular file touched in [turn_start-2s, end+600s]."""
    return found.is_session_file(path, turn_start_ts + 58.0, end_ts)


def _copy_state(items) -> dict:
    out = {}
    for k, v in items:
        if isinstance(v, list):
            out[k] = v.copy()
        elif isinstance(v, dict):
            out[k] = {ik: iv.copy() if isinstance(iv, dict) else iv for ik, iv in v.items()}
        else:
            out[k] = v
    return out


class ClaudeLog:
    """Accumulates one log line by line, so a saved state can continue with only the new lines."""

    def __init__(self, home: Path | None, session_id: str):
        self.home = home
        self.session_id = session_id
        self.ai_title = self.custom_title = self.model = self.cwd = self.last_cwd = self.last_ts = ""
        self.tokens = self.chars = self.prompt_count = 0
        self.first_prompts: list[str] = []
        self.last_prompt = ""
        self.seen: set = set()
        self.files: dict[str, str] = {}
        self.urls: dict[str, str] = {}
        self.candidates: dict[str, str] = {}
        self.min_t: int | None = None
        self.max_t: int | None = None
        self.work_us = 0
        self.window: list[int] = []
        self.evicted = False
        self.usage: dict[str, dict[str, int]] = {}
        self.in_turn = False
        self.last_prompt_t: int | None = None
        self.turn_files: dict[str, str] = {}
        self.turn_candidates: dict[str, str] = {}

    def to_state(self) -> dict:
        state = _copy_state((k, v) for k, v in vars(self).items() if k not in ("home", "session_id"))
        state["seen"] = sorted(self.seen, key=repr)
        return state

    @classmethod
    def from_state(cls, state: dict, home: Path | None, session_id: str) -> "ClaudeLog":
        log = cls(home, session_id)
        vars(log).update(_copy_state(state.items()))
        log.seen = set(state["seen"])
        return log

    def _add_time(self, t: int) -> None:
        if self.min_t is None:
            self.min_t = self.max_t = t
        else:
            self.min_t, self.max_t = min(self.min_t, t), max(self.max_t, t)
        # shortcut: keeps only the last TIME_WINDOW sorted timestamps, widen if logs ever displace more than 417 positions
        if self.evicted and t < self.window[0]:
            return
        bisect.insort(self.window, t)
        if len(self.window) > TIME_WINDOW:
            oldest = self.window.pop(0)
            self.work_us += _work([oldest, self.window[0]])
            self.evicted = True

    def _add_prompt(self, text: str, t_us: int | None = None) -> None:
        self.prompt_count += 1
        if len(self.first_prompts) < 6:
            self.first_prompts.append(text)
        self.last_prompt = text
        self.turn_files.clear()
        self.turn_candidates.clear()
        self.last_prompt_t = t_us if t_us is not None else self.max_t

    def feed(self, line: str) -> None:
        """Take one complete log line without its newline. Blank and invalid lines are ignored."""
        line = line.strip()
        if not line:
            return
        m = _TS_RE.match(line)
        if m and '"message":' not in line and '"isSidechain":' not in line:
            # shortcut: these lines are huge so only the head is read, a later top-level "cwd" or a corrupt tail goes unseen
            o = {"type": "api-request", "timestamp": m.group(1)}
        else:
            try:
                o = json.loads(line)
            except ValueError:
                return
            if not isinstance(o, dict):
                return

        rtype = o.get("type")
        if rtype == "ai-title":
            self.ai_title = o.get("aiTitle", self.ai_title)
        elif rtype == "custom-title":
            self.custom_title = o.get("customTitle", self.custom_title)

        if o.get("isSidechain"):
            return

        if rtype in ("api-request", "progress"):
            self.in_turn = True
        elif rtype == "system" and o.get("subtype") in ("stop_hook_summary", "turn_duration"):
            self.in_turn = False

        if isinstance(o.get("cwd"), str) and o["cwd"]:
            self.last_cwd = o["cwd"]
            if not self.cwd:
                self.cwd = self.last_cwd
        rec_cwd = self.last_cwd

        t_us: int | None = None
        ts_raw = o.get("timestamp")
        if isinstance(ts_raw, str) and ts_raw:
            dt = _iso_utc(ts_raw)
            if dt is not None:
                t_us = (dt - _EPOCH) // _US
                self._add_time(t_us)
                self.last_ts = dt.isoformat()

        # a message typed while Claude was working is stored as a queued_command, not a user record
        a = o.get("attachment")
        if rtype == "attachment" and isinstance(a, dict) and a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind") == "human":
            self.in_turn = True
            queued = _text_of(a.get("prompt")).strip()
            if queued and not queued.startswith(PROMPT_SKIP):
                self._add_prompt(queued, t_us)
                self.chars += len(queued)
            return

        m = o.get("message")
        if not isinstance(m, dict):
            return

        c = m.get("content")
        t = _text_of(c).strip()
        self.chars += len(t)

        if rtype == "user":
            self.in_turn = not t.startswith("[Request interrupted")
        if rtype == "user" and t and not o.get("isMeta") and not t.startswith(PROMPT_SKIP):
            self._add_prompt(t, t_us)

        if not o.get("isMeta") and t:
            clean = REMINDER_RE.sub("", t)
            for u in URL_RE.findall(clean):
                u = u.rstrip(".,:;*_")
                if len(u) > 14 and not URL_SKIP_RE.search(u):
                    self.urls[u] = self.last_ts

        if rtype == "assistant":
            sr = m.get("stop_reason")
            has_tu = isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in c)
            if sr in ("end_turn", "max_tokens", "stop_sequence", "refusal"):
                self.in_turn = False
            elif sr == "tool_use" or has_tu:
                self.in_turn = True
            else:
                self.in_turn = False
            if isinstance(m.get("model"), str):
                self.model = m["model"]
            mid = m.get("id")
            if mid is None or mid not in self.seen:
                if mid is not None:
                    self.seen.add(mid)
                use = m.get("usage")
                if isinstance(use, dict) and use:
                    model = m.get("model") if isinstance(m.get("model"), str) else ""
                    entry = self.usage.setdefault(model, {dst: 0 for dst, _ in _USAGE_FIELDS})
                    for dst, src in _USAGE_FIELDS:
                        n = use.get(src, 0) or 0
                        entry[dst] += n
                        self.tokens += n
            found.collect_candidates(t, rec_cwd, self.home, self.last_ts, self.candidates)
            found.collect_candidates(t, rec_cwd, self.home, self.last_ts, self.turn_candidates)
            for b in c if isinstance(c, list) else []:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                bname = b.get("name")
                binp = b.get("input") or {}
                if bname in ("Write", "Edit"):
                    fp = binp.get("file_path", "")
                    if isinstance(fp, str) and fp.lower().endswith(DOC_EXTS):
                        self.files[fp] = self.last_ts
                        self.turn_files[fp] = self.last_ts
                elif bname == "Bash":
                    cmd = binp.get("command", "")
                    if isinstance(cmd, str):
                        cmd_cwd = found.command_cwd(cmd, rec_cwd, self.home)
                        found.collect_candidates(cmd, cmd_cwd, self.home, self.last_ts, self.candidates)
                        found.collect_candidates(cmd, cmd_cwd, self.home, self.last_ts, self.turn_candidates)

    def result(self) -> dict | None:
        """Session row for everything fed so far. Leaves the accumulators untouched."""
        if not self.prompt_count or self.min_t is None or not self.tokens:
            return None

        files = dict(self.files)
        start_dt = _EPOCH + timedelta(microseconds=self.min_t)
        end_dt = _EPOCH + timedelta(microseconds=self.max_t)
        start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
        for norm, at in self.candidates.items():
            if found.is_session_file(norm, start_ts, end_ts) and at >= files.get(norm, ""):
                files[norm] = at
        projects = (self.home or Path.home()) / ".claude" / "projects"
        for fp in list(files):
            try:
                parts = Path(os.path.abspath(fp)).relative_to(projects.absolute()).parts
                if len(parts) >= 4 and parts[2] == "tool-results":
                    del files[fp]
            except ValueError:
                pass
        turn_files = {p: a for p, a in self.turn_files.items() if p in files}
        turn_start_ts = ((_EPOCH + timedelta(microseconds=self.last_prompt_t)).timestamp() if self.last_prompt_t is not None else start_ts)
        for norm, at in self.turn_candidates.items():
            if norm in files and _is_turn_file(norm, turn_start_ts, end_ts) and at >= turn_files.get(norm, ""):
                turn_files[norm] = at
        total_us = self.work_us + _work(self.window)
        name = self.custom_title or self.ai_title or self.first_prompts[0][:70]
        head = (name + " " + " ".join(self.first_prompts[:3])).strip()
        brief_chars = len(name) + sum(len(p[:300]) for p in self.first_prompts) + sum(len(p) for p in list(files)[:10])

        return {
            "id": self.session_id,
            "tool": "Claude",
            "sub": False,
            "parent": "",
            "title": name,
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
            "minutes": round(total_us / 60_000_000),
            "tokens": self.tokens,
            "turns": self.prompt_count,
            "model": self.model.replace("claude-", ""),
            "last": " ".join(self.last_prompt.split())[:160],
            "brief_tokens": brief_chars // 3,
            "full_tokens": self.chars // 3,
            "files": [{"path": p, "at": a} for p, a in files.items()],
            "last_files": [{"path": p, "at": a} for p, a in turn_files.items()],
            "in_turn": self.in_turn,
            "urls": [{"url": u, "at": a} for u, a in list(self.urls.items())[-25:]],
            "cwd": self.cwd,
            "head": head,
            "usage": {k: dict(v) for k, v in self.usage.items()},
        }
