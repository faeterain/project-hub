from datetime import datetime, timezone
from pathlib import Path
import threading
import time

import build
import rules
import store


def _stat_entry(path: Path) -> tuple[str, int | None, int | None, int | None]:
    try:
        st = path.stat()
    except OSError:
        return (str(path), None, None, None)
    return (str(path), st.st_mtime_ns, st.st_size, st.st_ino)


def signature(home: Path) -> tuple[tuple[str, int | None, int | None, int | None], ...]:
    """Return a stat tuple of (path, mtime_ns, size, ino) for all watched files under home."""
    paths: list[Path] = []
    projects_dir = home / ".claude" / "projects"
    if projects_dir.exists():
        paths.extend(sorted(projects_dir.glob("*/*.jsonl")))

    codex_dir = home / ".codex"
    paths.extend([
        codex_dir / "state_5.sqlite",
        codex_dir / "state_5.sqlite-wal",
        codex_dir / "thread_history_1.sqlite-wal",
    ])
    codex_sessions = codex_dir / "sessions"
    if codex_sessions.exists():
        seen_days: set[str] = set()
        for dt in (datetime.now(), datetime.now(timezone.utc)):
            rel = dt.strftime("%Y/%m/%d")
            if rel in seen_days:
                continue
            seen_days.add(rel)
            day_dir = codex_sessions / rel
            if day_dir.exists():
                paths.extend(sorted(day_dir.glob("*.jsonl")))

    for d in ("antigravity", "antigravity-cli"):
        db = home / ".gemini" / d / "conversation_summaries.db"
        paths.append(db)
        paths.append(db.with_name(db.name + "-wal"))

    data_dir = store.data_dir(home)
    paths.extend([
        data_dir / "data.json",
        data_dir / "path_map.json",
        data_dir / "open_with.json",
    ])

    ide_db = build.state_db_path(home)
    paths.append(ide_db)
    paths.append(ide_db.with_name(ide_db.name + "-wal"))

    return tuple(_stat_entry(p) for p in paths)


def _failed_tools(warnings: list[str]) -> set[str]:
    failed: set[str] = set()
    for w in warnings:
        if w.startswith("Claude:"):
            failed.add("Claude")
        elif w.startswith("Codex:"):
            failed.add("Codex")
        elif w.startswith("agy (") or w.startswith("agy:"):
            failed.add("agy")
    return failed


def _carry_over_failed(new_data: dict, prev_data: dict | None) -> dict:
    # shortcut: carry-over is per tool so one failed agy db also carries sessions of the healthy one, track per db if that matters
    if prev_data is None:
        return new_data
    failed = _failed_tools(new_data.get("warnings", []))
    if not failed:
        return new_data

    present: dict[str, set[str]] = {}
    for s in new_data.get("sessions", []):
        present.setdefault(s.get("tool", ""), set()).add(s["id"])

    carried = [
        s for s in prev_data.get("sessions", [])
        if s.get("tool") in failed and s["id"] not in present.get(s.get("tool", ""), set())
    ]
    if not carried:
        return new_data

    sessions = list(new_data.get("sessions", [])) + carried
    sessions.sort(key=lambda s: s.get("end", ""), reverse=True)
    projects = list(new_data.get("projects", []))
    for s in carried:
        proj = s.get("project")
        if proj and proj not in projects:
            if proj == rules.UNKNOWN:
                projects.append(proj)
            elif projects and projects[-1] == rules.UNKNOWN:
                projects.insert(-1, proj)
            else:
                projects.append(proj)
    return {**new_data, "sessions": sessions, "projects": projects}


def _group_by_id(sessions: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for s in sessions:
        grouped.setdefault(s["id"], []).append(s)
    return grouped


class SyncUnavailableError(RuntimeError):
    pass


class SyncState:
    def __init__(
        self,
        home: Path,
        poll: float = 2.0,
        min_interval: float = 5.0,
        clock=time.monotonic,
        refresh_every: float = 30.0,
    ):
        self.home = home
        self._poll = poll
        self._min_interval = min_interval
        self._refresh_every = refresh_every
        self._clock = clock

        self._build_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._start_version = time.time_ns() // 1_000_000
        self._version = self._start_version
        self._data: dict | None = None
        self._by_id: dict[str, list[dict]] = {}
        self._session_version: dict[str, int] = {}
        self._removed: dict[str, int] = {}
        self._last_sig: tuple | None = None
        self._last_build_end: float | None = None
        self._last_build_dur = 0.0
        self._last_build_failed = False
        self._dirty_seq = 0
        self._built_seq = 0
        self._tick_error: str | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="project-hub-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5.0)
            if not thread.is_alive():
                self._thread = None

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            self._tick()
            self._stop_event.wait(self._poll)

    def invalidate(self) -> None:
        with self._state_lock:
            self._dirty_seq += 1

    def _is_dirty_locked(self) -> bool:
        return self._data is None or self._built_seq != self._dirty_seq

    def _failure_throttled_locked(self, now: float) -> bool:
        if not self._last_build_failed or self._last_build_end is None:
            return False
        wait = max(self._min_interval, 3.0 * self._last_build_dur)
        return (now - self._last_build_end) < wait

    def _require_data_locked(self) -> dict:
        if self._data is None:
            raise SyncUnavailableError(self._tick_error or "sync: no data available")
        return self._data

    def _build_locked(self, sig_before: tuple | None = None) -> None:
        # Capture dirty_seq and signature before building so mid-build edits trigger another build
        with self._state_lock:
            seq_before = self._dirty_seq

        t0 = self._clock()
        new_data: dict | None = None
        try:
            if sig_before is None:
                sig_before = signature(self.home)
            new_data = build.build_data(self.home)
        finally:
            t1 = self._clock()
            dur = max(0.0, t1 - t0)
            with self._state_lock:
                self._last_build_end = t1
                self._last_build_dur = dur
                if new_data is None:
                    self._last_build_failed = True
                else:
                    prev_data = self._data
                    if self._tick_error is not None:
                        warnings = list(new_data.get("warnings", []))
                        warnings.append(self._tick_error)
                        new_data = {**new_data, "warnings": warnings}
                        self._tick_error = None

                    new_data = _carry_over_failed(new_data, prev_data)

                    if prev_data is None or new_data != prev_data:
                        new_ver = self._version + 1
                        new_by_id = _group_by_id(new_data.get("sessions", []))
                        prev_by_id = self._by_id
                        for sid, group in new_by_id.items():
                            if prev_by_id.get(sid) != group:
                                self._session_version[sid] = new_ver
                                self._removed.pop(sid, None)
                        for sid in prev_by_id:
                            if sid not in new_by_id:
                                self._removed[sid] = new_ver
                                self._session_version.pop(sid, None)
                        self._version = new_ver
                        self._data = new_data
                        self._by_id = new_by_id

                    self._last_sig = sig_before
                    self._built_seq = seq_before
                    self._last_build_failed = False

    def _ensure_fresh(self) -> None:
        now = self._clock()
        with self._state_lock:
            if not self._is_dirty_locked() or self._failure_throttled_locked(now):
                return
        with self._build_lock:
            now = self._clock()
            with self._state_lock:
                if not self._is_dirty_locked() or self._failure_throttled_locked(now):
                    return
            try:
                self._build_locked()
            except Exception as e:
                with self._state_lock:
                    self._tick_error = f"sync: {e}"

    def current(self) -> tuple[int, dict]:
        self._ensure_fresh()
        with self._state_lock:
            data = self._require_data_locked()
            return self._version, data

    def current_version(self) -> int:
        self._ensure_fresh()
        with self._state_lock:
            self._require_data_locked()
            return self._version

    def changed_since(self, version: int) -> dict:
        self._ensure_fresh()
        with self._state_lock:
            self._require_data_locked()
            if version < self._start_version or version > self._version:
                return {"version": self._version, "changed": [], "removed": [], "reset": True}
            return {
                "version": self._version,
                "changed": sorted(sid for sid, v in self._session_version.items() if v > version),
                "removed": sorted(sid for sid, v in self._removed.items() if v > version),
                "reset": False,
            }

    def version_status(self) -> dict:
        self._ensure_fresh()
        with self._state_lock:
            self._require_data_locked()
            return {"version": self._version, "stale": self._last_build_failed}

    def _tick(self) -> None:
        try:
            with self._build_lock:
                sig = signature(self.home)
                now = self._clock()
                with self._state_lock:
                    if self._failure_throttled_locked(now):
                        return
                    first = self._data is None
                    dirty = self._built_seq != self._dirty_seq
                    last_sig = self._last_sig
                    last_end = self._last_build_end
                    last_dur = self._last_build_dur
                    failed = self._last_build_failed

                should_build = first or dirty or failed
                if not should_build and last_end is not None:
                    elapsed = now - last_end
                    wait = max(self._min_interval, 3.0 * last_dur)
                    refresh_wait = max(self._refresh_every, 3.0 * last_dur)
                    if sig != last_sig and elapsed >= wait:
                        should_build = True
                    elif self._refresh_every > 0 and elapsed >= refresh_wait:
                        should_build = True

                if should_build:
                    self._build_locked(sig_before=sig)
        except Exception as e:
            with self._state_lock:
                self._tick_error = f"sync: {e}"
