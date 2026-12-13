import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from claude_log import TIME_WINDOW, ClaudeLog
from tests.fake_home import make_home

BASE = datetime(2026, 12, 11, 4, tzinfo=timezone.utc)


def stamp(sec: float) -> str:
    return (BASE + timedelta(seconds=sec)).isoformat()


def tick(sec: float) -> str:
    return json.dumps({"type": "progress", "timestamp": stamp(sec)})


# one prompt and one assistant reply with usage, without which result() is None
TALK = [
    json.dumps({"type": "user", "message": {"content": "Phiên thử"}}),
    json.dumps({"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 1}, "content": []}}),
]


def gap_minutes(secs: list) -> int:
    s = sorted(secs)
    return round(sum(b - a for a, b in zip(s, s[1:]) if 0 <= b - a < 300) / 60)


def fed(lines: list, log: ClaudeLog | None = None) -> ClaudeLog:
    log = log or ClaudeLog(None, "s")
    for line in lines:
        log.feed(line)
    return log


def reload(log: ClaudeLog, home: Path | None = None, sid: str = "s") -> ClaudeLog:
    return ClaudeLog.from_state(json.loads(json.dumps(log.to_state())), home, sid)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = make_home(Path(self.tmp.name))
        self.lines = (self.home / ".claude/projects/p/aaa.jsonl").read_text(encoding="utf-8").splitlines()

    def tearDown(self):
        self.tmp.cleanup()

    def parse(self, lines):
        return fed(lines, ClaudeLog(self.home, "aaa"))

    def test_matches_full_parse_of_fixture(self):
        s = self.parse(self.lines + ["", "not json", "[1]"]).result()
        self.assertEqual((s["id"], s["tool"], s["sub"], s["title"], s["turns"], s["tokens"]), ("aaa", "Claude", False, "Tên tự đặt", 2, 150))
        self.assertEqual([Path(f["path"]).name for f in s["files"]], ["plan.md"])
        self.assertEqual(s["urls"][0]["url"], "https://github.com/obra/superpowers")
        self.assertEqual((s["start"], s["end"], s["minutes"]), ("2026-12-11T04:00:00+00:00", "2026-12-11T04:02:00+00:00", 2))

    def test_resume_equals_single_pass(self):
        single = self.parse(self.lines).result()
        for cut in range(len(self.lines) + 1):
            with self.subTest(cut=cut):
                log = reload(self.parse(self.lines[:cut]), self.home, "aaa")
                self.assertEqual(fed(self.lines[cut:], log).result(), single)

    def test_state_is_json_safe(self):
        json.dumps(self.parse(self.lines).to_state())

    def test_result_does_not_consume_state(self):
        log = self.parse(self.lines)
        first = log.result()
        self.assertEqual(log.result(), first)
        log.feed(json.dumps({"type": "user", "timestamp": "2026-12-11T04:03:00Z", "message": {"content": "Thêm một lượt"}}))
        second = log.result()
        self.assertEqual((second["turns"], second["last"], second["minutes"]), (3, "Thêm một lượt", 3))
        self.assertEqual(first["turns"], 2)


class Time(unittest.TestCase):
    def test_out_of_order_minutes_match_sorted_gaps(self):
        secs = [240, 0, 600, 60, 1500, 420, 120, 1560, 30]
        s = fed(TALK + [tick(x) for x in secs]).result()
        self.assertEqual(s["minutes"], gap_minutes(secs))
        self.assertEqual((s["start"], s["end"]), (stamp(0), stamp(1560)))

    def test_window_eviction_keeps_work(self):
        n = TIME_WINDOW + 10
        s = fed(TALK + [tick(i * 60) for i in range(n)]).result()
        self.assertEqual((s["minutes"], s["start"]), (n - 1, stamp(0)))

    def test_very_late_timestamp_is_not_double_counted(self):
        secs = [i * 120 for i in range(2049)]
        log = reload(fed(TALK + [tick(x) for x in secs]))
        log.feed(tick(60))
        self.assertEqual(gap_minutes(secs + [60]), 4096)
        self.assertEqual(log.result()["minutes"], 4096)

    def test_float_epoch_noise_does_not_change_minutes(self):
        # exactly 90 s of work in four runs, whose raw float gaps sum to 89.9999993
        secs = [0.318, 60.347, 1000.173, 1007.05, 2000.532, 2005.995, 3000.63, 3018.261]
        self.assertEqual(fed(TALK + [tick(x) for x in secs]).result()["minutes"], 2)


if __name__ == "__main__":
    unittest.main()
