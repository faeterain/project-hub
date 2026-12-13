from collections.abc import Callable
import json
import os
import uuid
from pathlib import Path
import tempfile
import threading

_LOCK = threading.RLock()


def data_dir(home: Path) -> Path:
    """Return the project-hub storage directory under home."""
    return home / ".claude" / "project-hub"


def _empty() -> dict:
    return {
        "projects": [],
        "choices": {},
        "renames": {},
        "local_titles": {},
        "moves": {},
        "pins": [],
        "doc_state": {},
        "folders": [],
    }


def load(home: Path) -> dict:
    """Load store data.json, renaming corrupt JSON to data.json.broken."""
    with _LOCK:
        path = data_dir(home) / "data.json"
        if not path.exists():
            return _empty()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("data.json must be a JSON object")
        except (ValueError, UnicodeDecodeError):
            broken = path.with_name("data.json.broken")
            if broken.exists():
                broken = path.with_name("data.json.broken." + uuid.uuid4().hex)
            os.rename(path, broken)
            return _empty()

        out = _empty()
        for k, default in out.items():
            val = raw.get(k)
            if isinstance(val, type(default)):
                out[k] = val
        out["folders"] = [
            f for f in out["folders"]
            if isinstance(f, dict) and isinstance(f.get("id"), str)
            and isinstance(f.get("name"), str) and isinstance(f.get("projects"), list)
            and all(isinstance(p, str) for p in f["projects"])
        ]
        return out


def update(home: Path, change: Callable[[dict], None]) -> dict:
    """Atomically load, mutate, and persist store data.json under a lock."""
    with _LOCK:
        data = load(home)
        change(data)
        d = data_dir(home)
        d.mkdir(parents=True, exist_ok=True)
        path = d / "data.json"
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".data-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return data
