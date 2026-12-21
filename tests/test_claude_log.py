import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from unittest import mock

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
        plan = str(self.home / "Work/CCodex/plan.md")
        brief_chars = len("Tên tự đặt") + len("Lập kế hoạch cho dự án") + len("Cập nhật thêm chi tiết") + len(plan)
        self.assertEqual(
            s,
            {
                "id": "aaa",
                "tool": "Claude",
                "sub": False,
                "parent": "",
                "title": "Tên tự đặt",
                "start": "2026-12-11T04:00:00+00:00",
                "end": "2026-12-11T04:02:00+00:00",
                "minutes": 2,
                "tokens": 150,
                "turns": 2,
                "model": "sonnet-4-6",
                "last": "Cập nhật thêm chi tiết",
                "brief_tokens": brief_chars // 3,
                "full_tokens": (22 + 94 + 22) // 3,
                "files": [{"path": plan, "at": "2026-12-11T04:01:00+00:00"}],
                "last_files": [],
                "in_turn": True,
                "urls": [{"url": "https://github.com/obra/superpowers", "at": "2026-12-11T04:01:00+00:00"}],
                "cwd": str(self.home / "Work/CCodex"),
                "head": "Tên tự đặt Lập kế hoạch cho dự án Cập nhật thêm chi tiết",
                "usage": {
                    "claude-sonnet-4-6": {
                        "input": 100,
                        "output": 50,
                        "cache_read": 0,
                        "cache_write": 0,
                    }
                },
            },
        )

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

    def test_result_keeps_eligible_candidates_out_of_state(self):
        log = self.parse(self.lines)
        candidate = str(self.home / "eligible.md")
        log.candidates[candidate] = log.last_ts
        before = log.to_state()
        with mock.patch("found.is_session_file", return_value=True):
            self.assertIn(candidate, [f["path"] for f in log.result()["files"]])
        self.assertEqual(log.to_state(), before)
        with mock.patch("found.is_session_file", return_value=False):
            self.assertNotIn(candidate, [f["path"] for f in log.result()["files"]])

    def test_seen_state_order_is_deterministic(self):
        log = self.parse(self.lines)
        log.seen = {"z", "a", 3, 1}
        self.assertEqual(log.to_state()["seen"], sorted(log.seen, key=repr))

    def test_state_isolation_no_shared_references(self):
        log = self.parse(self.lines + [
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T04:02:30Z",
                "message": {"id": "m2", "model": "claude-sonnet-4-6", "usage": {"input_tokens": 5}, "content": [{"type": "text", "text": "see notes.md"}]},
            })
        ])
        expected = log.result()
        state = log.to_state()
        restored = ClaudeLog.from_state(state, self.home, "aaa")

        # mutating state after from_state must not affect restored
        state["first_prompts"].append("leak")
        state["seen"].append("leak-id")
        state["files"]["/leak.md"] = "2026-12-11T04:00:00+00:00"
        state["urls"]["https://leak.test/path"] = "2026-12-11T04:00:00+00:00"
        state["candidates"]["/leak-cand.md"] = "2026-12-11T04:00:00+00:00"
        state["window"].append(9999999999999999)
        state["usage"]["claude-sonnet-4-6"]["input"] = 999999
        state["usage"]["leak-model"] = {"input": 1, "output": 0, "cache_read": 0, "cache_write": 0}
        self.assertEqual(restored.result(), expected)

        # mutating log after to_state must not affect saved state
        saved = restored.to_state()
        snap = json.loads(json.dumps(saved))
        restored.feed(json.dumps({"type": "user", "timestamp": "2026-12-11T04:03:00Z", "message": {"content": "more"}}))
        restored.feed(json.dumps({
            "type": "assistant",
            "timestamp": "2026-12-11T04:04:00Z",
            "message": {
                "id": "m3",
                "model": "claude-sonnet-4-6",
                "usage": {"input_tokens": 10},
                "content": [
                    {"type": "text", "text": "check https://another.test/doc and report.md"},
                    {"type": "tool_use", "name": "Write", "input": {"file_path": "/tmp/extra.md"}},
                ],
            },
        }))
        self.assertEqual(saved, snap)

    def test_files_and_urls_preserve_insertion_order(self):
        lines = list(TALK)
        for idx, name in enumerate(["a.md", "b.md", "c.md", "a.md"]):
            lines.append(json.dumps({
                "type": "assistant",
                "timestamp": f"2026-12-11T04:0{idx}:00Z",
                "message": {
                    "id": f"f{idx}",
                    "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": f"/tmp/{name}"}}],
                },
            }))
        for idx in range(27):
            lines.append(json.dumps({
                "type": "assistant",
                "timestamp": f"2026-12-11T04:{10 + idx:02d}:00Z",
                "message": {"id": f"u{idx}", "content": [{"type": "text", "text": f"https://site-{idx:02d}.test/page"}]},
            }))
        lines.append(json.dumps({
            "type": "assistant",
            "timestamp": "2026-12-11T04:50:00Z",
            "message": {"id": "u_repeat", "content": [{"type": "text", "text": "https://site-05.test/page"}]},
        }))

        single = fed(lines).result()
        half = fed(lines[:15])
        resumed = fed(lines[15:], reload(half)).result()

        self.assertEqual(
            single["files"],
            [
                {"path": "/tmp/a.md", "at": "2026-12-11T04:03:00+00:00"},
                {"path": "/tmp/b.md", "at": "2026-12-11T04:01:00+00:00"},
                {"path": "/tmp/c.md", "at": "2026-12-11T04:02:00+00:00"},
            ],
        )
        expected_urls = [
            {
                "url": f"https://site-{idx:02d}.test/page",
                "at": "2026-12-11T04:50:00+00:00" if idx == 5 else f"2026-12-11T04:{10 + idx:02d}:00+00:00",
            }
            for idx in range(2, 27)
        ]
        self.assertEqual(single["urls"], expected_urls)
        self.assertEqual((resumed["files"], resumed["urls"]), (single["files"], single["urls"]))


class Time(unittest.TestCase):
    def test_exactly_300_second_gap_is_not_work(self):
        self.assertEqual(fed(TALK + [tick(0), tick(300)]).result()["minutes"], 0)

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

    def test_max_year_timestamp_does_not_raise_and_keeps_microseconds(self):
        lines = TALK + [
            json.dumps({"type": "progress", "timestamp": "2026-12-11T04:00:00Z"}),
            json.dumps({"type": "progress", "timestamp": "9999-12-31T23:59:59.999999Z"}),
        ]
        res = fed(lines).result()
        self.assertEqual(res["end"], "9999-12-31T23:59:59.999999+00:00")

    def test_2300_timestamp_keeps_microsecond(self):
        lines = TALK + [
            json.dumps({"type": "progress", "timestamp": "2300-01-01T00:00:00.000001Z"}),
            json.dumps({"type": "progress", "timestamp": "2300-01-01T00:01:00.000001Z"}),
        ]
        res = fed(lines).result()
        self.assertEqual(res["start"], "2300-01-01T00:00:00.000001+00:00")
        self.assertEqual(res["end"], "2300-01-01T00:01:00.000001+00:00")
        self.assertEqual(res["minutes"], 1)

    def test_timestamps_stored_as_int_us_and_is_session_file_gets_float_seconds(self):
        lines = [
            json.dumps({"type": "user", "timestamp": "2026-12-11T04:00:00Z", "cwd": "/tmp", "message": {"content": "hi"}}),
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T04:02:00Z",
                "message": {"id": "m1", "usage": {"input_tokens": 1}, "content": [{"type": "text", "text": "wrote notes.md"}]},
            }),
        ]
        log = fed(lines)
        self.assertIs(type(log.min_t), int)
        self.assertIs(type(log.max_t), int)
        self.assertTrue(all(type(x) is int for x in log.window))
        with mock.patch("found.is_session_file", return_value=False) as m:
            log.result()
        self.assertEqual(m.call_count, 1)
        _, start_ts, end_ts = m.call_args[0]
        self.assertIs(type(start_ts), float)
        self.assertIs(type(end_ts), float)
        self.assertEqual(start_ts, datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(end_ts, datetime(2026, 12, 11, 4, 2, tzinfo=timezone.utc).timestamp())


class Usage(unittest.TestCase):
    def test_two_models_dedup_resume_and_total_match(self):
        lines = [
            json.dumps({"type": "user", "timestamp": "2026-12-11T04:00:00Z", "message": {"content": "hi"}}),
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T04:01:00Z",
                "message": {
                    "id": "m1",
                    "model": "claude-sonnet-4-6",
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 20,
                        "cache_read_input_tokens": 300,
                        "cache_creation_input_tokens": 40,
                    },
                    "content": [],
                },
            }),
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T04:01:30Z",
                "message": {
                    "id": "m1",
                    "model": "claude-sonnet-4-6",
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 20,
                        "cache_read_input_tokens": 300,
                        "cache_creation_input_tokens": 40,
                    },
                    "content": [],
                },
            }),
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T04:02:00Z",
                "message": {
                    "id": "m2",
                    "model": "claude-haiku-4-5",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "content": [],
                },
            }),
            json.dumps({
                "type": "assistant",
                "timestamp": "2026-12-11T04:02:30Z",
                "message": {
                    "id": "m3",
                    "usage": {"input_tokens": 3, "cache_read_input_tokens": 7},
                    "content": [],
                },
            }),
        ]
        single = fed(lines).result()
        resumed = fed(lines[2:], reload(fed(lines[:2]))).result()
        expected = {
            "claude-sonnet-4-6": {"input": 100, "output": 20, "cache_read": 300, "cache_write": 40},
            "claude-haiku-4-5": {"input": 10, "output": 5, "cache_read": 0, "cache_write": 0},
            "": {"input": 3, "output": 0, "cache_read": 7, "cache_write": 0},
        }
        self.assertEqual(single["usage"], expected)
        self.assertEqual(resumed, single)
        self.assertEqual(sum(sum(u.values()) for u in single["usage"].values()), single["tokens"])

    def test_in_turn_transitions_and_last_turn_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            old_doc = str(home / "Work/CCodex/old.md")
            new_doc = str(home / "Work/CCodex/new.md")
            lines = [
                json.dumps({
                    "type": "user",
                    "timestamp": "2026-12-11T05:00:00Z",
                    "cwd": str(home / "Work/CCodex"),
                    "message": {"content": "Lượt 1"},
                }),
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2026-12-11T05:00:10Z",
                    "message": {
                        "id": "t1",
                        "model": "claude-sonnet-4-6",
                        "stop_reason": "tool_use",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": old_doc}}],
                    },
                }),
            ]
            log = fed(lines, ClaudeLog(home, "turn-test"))
            self.assertTrue(log.result()["in_turn"])
            self.assertEqual([f["path"] for f in log.result()["last_files"]], [old_doc])

            # Ending turn 1 clears in_turn, even when trailing metadata lines follow
            lines_end = lines + [
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2026-12-11T05:00:20Z",
                    "message": {"id": "t1b", "model": "claude-sonnet-4-6", "stop_reason": "end_turn", "content": [{"type": "text", "text": "xong"}]},
                }),
                json.dumps({"type": "system", "subtype": "stop_hook_summary", "timestamp": "2026-12-11T05:00:21Z"}),
                json.dumps({"type": "cost-state"}),
            ]
            log2 = reload(fed(lines_end[:2], ClaudeLog(home, "turn-test")), home, "turn-test")
            log2 = fed(lines_end[2:], log2)
            self.assertFalse(log2.result()["in_turn"])

            # Turn 2 resets last_files to documents touched in turn 2 only; [Request interrupted stops in_turn
            lines_t2 = [
                json.dumps({"type": "user", "timestamp": "2026-12-11T05:01:00Z", "message": {"content": "Lượt 2"}}),
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2026-12-11T05:01:05Z",
                    "message": {
                        "id": "t2",
                        "model": "claude-sonnet-4-6",
                        "stop_reason": "tool_use",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": new_doc}}],
                    },
                }),
            ]
            log3 = reload(log2, home, "turn-test")
            res_t2 = fed(lines_t2, log3).result()
            self.assertTrue(res_t2["in_turn"])
            self.assertEqual([f["path"] for f in res_t2["last_files"]], [new_doc])
            self.assertEqual({f["path"] for f in res_t2["files"]}, {old_doc, new_doc})

            log3.feed(json.dumps({"type": "user", "timestamp": "2026-12-11T05:01:10Z", "message": {"content": "[Request interrupted by user]"}}))
            self.assertFalse(log3.result()["in_turn"])


if __name__ == "__main__":
    unittest.main()
