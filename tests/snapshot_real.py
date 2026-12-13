"""Dump Claude parse results of real logs and compare two dumps.

The dumps hold private session data: keep them outside the repo.
"""

import argparse
from contextlib import nullcontext
import json
import sys
from pathlib import Path
from unittest import mock

import scan


def dump(out: Path, projects: Path, incremental: bool = False, state_dir: Path | None = None) -> int:
    if incremental and state_dir is None:
        raise ValueError("incremental dump requires a state directory")
    parse = scan.parse_claude_incremental if incremental else scan._parse_claude_main
    patch = mock.patch.object(scan.store, "data_dir", return_value=state_dir) if incremental else nullcontext()
    with patch:
        result = {str(p): parse(p, home=Path.home()) for p in sorted(projects.glob("*/*.jsonl"))}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(result)} logs -> {out}")
    return 0


def diff(a: Path, b: Path) -> int:
    old, new = (json.loads(p.read_text(encoding="utf-8")) for p in (a, b))
    lines = []
    for path in sorted(old.keys() | new.keys()):
        if path not in old or path not in new:
            lines.append(f"{path}: only in {a if path in old else b}")
        elif old[path] != new[path]:
            x, y = old[path], new[path]
            if x is None or y is None:
                lines.append(f"{path}: null vs result")
            else:
                lines += [f"{path}: {k}" for k in sorted(x.keys() | y.keys()) if x.get(k) != y.get(k)]
    print("\n".join(lines) or "no differences")
    return 1 if lines else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump")
    d.add_argument("out", type=Path)
    d.add_argument("--projects", type=Path, default=Path.home() / ".claude" / "projects")
    d.add_argument("--incremental", action="store_true")
    d.add_argument("--state-dir", type=Path)
    c = sub.add_parser("diff")
    c.add_argument("a", type=Path)
    c.add_argument("b", type=Path)
    args = ap.parse_args()
    if args.cmd == "dump":
        if args.incremental and args.state_dir is None:
            ap.error("--incremental requires --state-dir")
        return dump(args.out, args.projects, args.incremental, args.state_dir)
    return diff(args.a, args.b)


if __name__ == "__main__":
    sys.exit(main())
