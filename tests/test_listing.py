import unittest

import listing


def _sample_data() -> dict:
    return {
        "projects": ["C-CodeX", "Presale"],
        "pins": [],
        "pending": 0,
        "warnings": [],
        "sessions": [
            {
                "id": "s1",
                "tool": "Claude",
                "sub": False,
                "parent": "",
                "title": "Alpha design",
                "project": "C-CodeX",
                "start": "2026-12-10T04:00:00+00:00",
                "end": "2026-12-10T05:00:00+00:00",
                "minutes": 60,
                "tokens": 1000,
                "turns": 4,
                "model": "m1",
                "last": "ok",
                "brief_tokens": 100,
                "full_tokens": 900,
                "files": [
                    {
                        "path": "/Users/demo/Work/CCodex/shared.md",
                        "short": "~/Work/CCodex/shared.md",
                        "at": "2026-12-10T04:30:00+00:00",
                        "project": "C-CodeX",
                        "old": "",
                        "draft": False,
                    },
                    {
                        "path": "/tmp/scratch.md",
                        "short": "/tmp/scratch.md",
                        "at": "2026-12-10T04:40:00+00:00",
                        "project": "C-CodeX",
                        "old": "",
                        "draft": True,
                    },
                    {
                        "path": "/Users/demo/Work/CCodex/early.md",
                        "short": "~/Work/CCodex/early.md",
                        "at": "2026-12-10T04:10:00+00:00",
                        "project": "C-CodeX",
                        "old": "",
                        "draft": False,
                    },
                ],
                "urls": [
                    {"url": "https://example.com/a", "at": "2026-12-10T04:15:00+00:00"},
                    {"url": "https://example.com/shared", "at": "2026-12-10T04:20:00+00:00"},
                ],
            },
            {
                "id": "s2",
                "tool": "Codex",
                "sub": False,
                "parent": "",
                "title": "Beta review",
                "project": "Presale",
                "start": "2026-12-11T04:00:00+00:00",
                "end": "2026-12-11T06:00:00+00:00",
                "minutes": 30,
                "tokens": 500,
                "turns": 2,
                "model": "m2",
                "last": "done",
                "brief_tokens": 50,
                "full_tokens": 450,
                "files": [
                    {
                        "path": "/Users/demo/Work/CCodex/shared.md",
                        "short": "~/Work/CCodex/shared.md",
                        "at": "2026-12-11T05:00:00+00:00",
                        "project": "C-CodeX",
                        "old": "",
                        "draft": False,
                    },
                    {
                        "path": "/Users/demo/Work/presale/deal.md",
                        "short": "~/Work/presale/deal.md",
                        "at": "2026-12-11T05:30:00+00:00",
                        "project": "Presale",
                        "old": "",
                        "draft": False,
                    },
                ],
                "urls": [
                    {"url": "https://example.com/shared", "at": "2026-12-11T05:10:00+00:00"},
                ],
            },
            {
                "id": "s3",
                "tool": "Claude",
                "sub": True,
                "parent": "s1",
                "title": "Gamma notes",
                "project": "C-CodeX",
                "start": "2026-12-09T04:00:00+00:00",
                "end": "2026-12-12T04:00:00+00:00",
                "minutes": 15,
                "tokens": 200,
                "turns": 1,
                "model": "m1",
                "last": "",
                "brief_tokens": 20,
                "full_tokens": 180,
                "files": [
                    {
                        "path": "/Users/demo/Work/CCodex/newer_note.md",
                        "short": "~/Work/CCodex/newer_note.md",
                        "at": "2026-12-12T03:00:00+00:00",
                        "project": "C-CodeX",
                        "old": "",
                        "draft": False,
                    },
                    {
                        "path": "/Users/demo/Work/CCodex/old_note.md",
                        "short": "~/Work/CCodex/old_note.md",
                        "at": "2026-12-09T04:30:00+00:00",
                        "project": "C-CodeX",
                        "old": "replaced",
                        "draft": False,
                    },
                ],
                "urls": [
                    {"url": "https://example.com/shared", "at": "2026-12-12T03:30:00+00:00"},
                    {"url": "https://example.com/gamma", "at": "2026-12-09T04:10:00+00:00"},
                ],
            },
        ],
    }


class ListingTests(unittest.TestCase):
    def test_malformed_pins_and_project_count(self):
        data = _sample_data()
        first = listing.list_files(data, "C-CodeX", limit=1)
        path = first["items"][0]["path"]
        data["pins"] = [None, "bad", {}, {"path": path}, {"project": "P"},
                        {"project": "P", "path": []}, {"project": "P", "path": path}]
        self.assertEqual([f["path"] for f in listing.pinned_files(data)], [path])
        self.assertEqual(listing.list_files(data, "C-CodeX", limit=1), first)
        data["pins"].append({"project": "C-CodeX", "path": path})
        page = listing.list_files(data, "C-CodeX", limit=1)
        self.assertEqual(page["total"], first["total"] - 1)
        self.assertNotEqual(page["items"][0]["path"], path)

    def test_pinned_files_skips_unlisted(self):
        data = _sample_data()
        data["pins"] = [{"project": "P", "path": "/missing.md"}]
        self.assertEqual(listing.pinned_files(data), [])

    def test_pinned_files_uses_pin_project_and_newest_copy(self):
        data = _sample_data()
        path = "/Users/demo/Work/CCodex/shared.md"
        data["pins"] = [{"project": "Pinned project", "path": path}]
        result = listing.pinned_files(data)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0], {**data["sessions"][1]["files"][0],
                                   "project": "Pinned project", "session": "Beta review", "session_id": "s2"})

    def test_summary_has_counts_not_lists(self):
        data = _sample_data()
        summary = listing.session_summary(data["sessions"][0])
        self.assertNotIn("files", summary)
        self.assertNotIn("urls", summary)
        self.assertEqual(summary["n_files"], 3)
        self.assertEqual(summary["n_drafts"], 1)
        self.assertEqual(summary["n_urls"], 2)
        self.assertEqual(
            set(summary),
            {
                "id",
                "tool",
                "sub",
                "parent",
                "title",
                "project",
                "start",
                "end",
                "minutes",
                "tokens",
                "turns",
                "model",
                "last",
                "brief_tokens",
                "full_tokens",
                "running",
                "last_files",
                "n_files",
                "n_drafts",
                "n_urls",
            },
        )
        self.assertEqual(listing.session_summary(data["sessions"][1])["n_drafts"], 0)

    def test_sessions_paginate_without_gaps_or_repeats(self):
        data = _sample_data()
        seen = []
        cursor = ""
        while True:
            page = listing.list_sessions(data, None, limit=2, cursor=cursor)
            self.assertEqual(page["total"], 3)
            seen.extend(item["id"] for item in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(seen, ["s3", "s2", "s1"])

    def test_limit_is_clamped_and_bad_cursor_is_zero(self):
        sessions = [
            {
                "id": f"s{i:03d}",
                "tool": "Claude",
                "sub": False,
                "parent": "",
                "title": f"Session {i:03d}",
                "project": "P",
                "start": f"2026-12-01T00:00:{i % 60:02d}+00:00",
                "end": f"2026-12-01T{(i // 60):02d}:{i % 60:02d}:00+00:00",
                "files": [
                    {
                        "path": f"/p/{i:03d}.md",
                        "short": f"~/p/{i:03d}.md",
                        "at": f"2026-12-01T{(i // 60):02d}:{i % 60:02d}:00+00:00",
                        "project": "P",
                        "old": "",
                        "draft": False,
                    }
                ],
                "urls": [
                    {
                        "url": f"https://example.com/{i:03d}",
                        "at": f"2026-12-01T{(i // 60):02d}:{i % 60:02d}:00+00:00",
                    }
                ],
            }
            for i in range(210)
        ]
        big = {"sessions": sessions}

        default_page = listing.list_sessions(big)
        self.assertEqual(default_page["total"], 210)
        self.assertEqual(len(default_page["items"]), 50)
        self.assertEqual(default_page["next_cursor"], "50")

        clamped_high = listing.list_sessions(big, limit=500)
        self.assertEqual(len(clamped_high["items"]), 200)
        self.assertEqual(clamped_high["next_cursor"], "200")

        for bad in ("not-a-number", "-3", "0_2", "+2", " 2", "٢", ""):
            res = listing.list_sessions(big, limit=0, cursor=bad)
            self.assertEqual(len(res["items"]), 1, bad)
            self.assertEqual(res["items"][0]["id"], "s209", bad)
            self.assertEqual(res["next_cursor"], "1", bad)

        for kind, fn, id_key in (
            ("files", listing.list_files, "path"),
            ("urls", listing.list_urls, "url"),
        ):
            walked = []
            cursor = ""
            while True:
                page = fn(big, "P", limit=70, cursor=cursor)
                self.assertEqual(page["total"], 210, kind)
                walked.extend(item[id_key] for item in page["items"])
                cursor = page["next_cursor"]
                if cursor is None:
                    break
            self.assertEqual(len(walked), 210, kind)
            self.assertEqual(len(set(walked)), 210, kind)

    def test_files_dedupe_keeps_first_and_hide_drafts(self):
        data = _sample_data()
        res = listing.list_files(data, "C-CodeX", drafts=False, frm="", to="", tool="", q="", limit=50, cursor="")
        paths = [item["path"] for item in res["items"]]
        self.assertNotIn("/tmp/scratch.md", paths)
        shared = next(item for item in res["items"] if item["path"] == "/Users/demo/Work/CCodex/shared.md")
        self.assertEqual(shared["at"], "2026-12-10T04:30:00+00:00")
        self.assertEqual(shared["session"], "Alpha design")

        with_drafts = listing.list_files(data, "C-CodeX", drafts=True, frm="", to="", tool="", q="", limit=50, cursor="")
        self.assertIn("/tmp/scratch.md", [item["path"] for item in with_drafts["items"]])

    def test_files_filter_by_project_range_tool_and_q(self):
        data = _sample_data()
        by_proj = listing.list_files(data, "Presale", drafts=False, frm="", to="", tool="", q="", limit=50, cursor="")
        self.assertEqual([item["path"] for item in by_proj["items"]], ["/Users/demo/Work/presale/deal.md"])

        by_range = listing.list_files(data, "C-CodeX", drafts=False, frm="2026-12-10", to="2026-12-11", tool="", q="", limit=50, cursor="")
        self.assertEqual(
            [item["path"] for item in by_range["items"]],
            ["/Users/demo/Work/CCodex/shared.md", "/Users/demo/Work/CCodex/early.md"],
        )

        # shared.md in s1 (Alpha design) was kept before s2 (Beta review, Codex)
        by_tool = listing.list_files(data, "C-CodeX", drafts=False, frm="", to="", tool="Codex", q="", limit=50, cursor="")
        self.assertEqual([item["path"] for item in by_tool["items"]], ["/Users/demo/Work/CCodex/shared.md"])

        self.assertEqual(
            listing.list_files(data, "C-CodeX", drafts=False, frm="", to="", tool="", q="/Users/demo", limit=50, cursor="")["items"],
            [],
        )
        by_joined = listing.list_files(data, "C-CodeX", drafts=False, frm="", to="", tool="", q="md Alpha", limit=50, cursor="")
        self.assertEqual(
            [item["path"] for item in by_joined["items"]],
            ["/Users/demo/Work/CCodex/shared.md", "/Users/demo/Work/CCodex/early.md"],
        )
        self.assertEqual(
            listing.list_files(data, "C-CodeX", drafts=False, frm="", to="", tool="", q="BETA", limit=50, cursor="")["items"],
            [],
        )
        by_beta = listing.list_files(data, None, drafts=False, frm="", to="", tool="", q="BETA", limit=50, cursor="")
        self.assertEqual([item["path"] for item in by_beta["items"]], ["/Users/demo/Work/presale/deal.md"])

    def test_urls_dedupe_by_url(self):
        data = _sample_data()
        res = listing.list_urls(data, "C-CodeX", frm="", to="", tool="", q="", limit=50, cursor="")
        self.assertEqual(
            [(item["url"], item["session"], item["at"]) for item in res["items"]],
            [
                ("https://example.com/shared", "Alpha design", "2026-12-10T04:20:00+00:00"),
                ("https://example.com/a", "Alpha design", "2026-12-10T04:15:00+00:00"),
                ("https://example.com/gamma", "Gamma notes", "2026-12-09T04:10:00+00:00"),
            ],
        )

    def test_files_equal_page_collect_semantics(self):
        data = _sample_data()
        res = listing.list_files(data, "C-CodeX", drafts=False, frm="", to="", tool="", q="", limit=50, cursor="")
        self.assertEqual(res["total"], 4)
        self.assertEqual(
            [(item["path"], item["session"], item["at"]) for item in res["items"]],
            [
                ("/Users/demo/Work/CCodex/newer_note.md", "Gamma notes", "2026-12-12T03:00:00+00:00"),
                ("/Users/demo/Work/CCodex/shared.md", "Alpha design", "2026-12-10T04:30:00+00:00"),
                ("/Users/demo/Work/CCodex/early.md", "Alpha design", "2026-12-10T04:10:00+00:00"),
                ("/Users/demo/Work/CCodex/old_note.md", "Gamma notes", "2026-12-09T04:30:00+00:00"),
            ],
        )

    def test_dedupe_retention_changes_sort_order_and_skips_ineligible(self):
        data = {
            "sessions": [
                {
                    "id": "s1",
                    "tool": "Claude",
                    "title": "First",
                    "project": "P",
                    "start": "2026-12-10T01:00:00+00:00",
                    "end": "2026-12-10T01:00:00+00:00",
                    "files": [
                        {"path": "/draft.md", "short": "~/draft.md", "at": "2026-12-10T01:00:00+00:00", "project": "P", "draft": True},
                        {"path": "/dup.md", "short": "~/dup.md", "at": "2026-12-10T01:00:00+00:00", "project": "P", "draft": False},
                        {"path": "/mid.md", "short": "~/mid.md", "at": "2026-12-10T02:00:00+00:00", "project": "P", "draft": False},
                    ],
                    "urls": [
                        {"url": "https://dup.test", "at": "2026-12-10T01:00:00+00:00"},
                        {"url": "https://mid.test", "at": "2026-12-10T02:00:00+00:00"},
                    ],
                },
                {
                    "id": "s2",
                    "tool": "Claude",
                    "title": "Second",
                    "project": "P",
                    "start": "2026-12-10T03:00:00+00:00",
                    "end": "2026-12-10T03:00:00+00:00",
                    "files": [
                        {"path": "/draft.md", "short": "~/draft.md", "at": "2026-12-10T03:00:00+00:00", "project": "P", "draft": False},
                        {"path": "/dup.md", "short": "~/dup.md", "at": "2026-12-10T04:00:00+00:00", "project": "P", "draft": False},
                    ],
                    "urls": [
                        {"url": "https://dup.test", "at": "2026-12-10T04:00:00+00:00"},
                    ],
                },
            ]
        }
        files = listing.list_files(data, "P", drafts=False)
        self.assertEqual(
            [(f["path"], f["session"], f["at"]) for f in files["items"]],
            [
                ("/draft.md", "Second", "2026-12-10T03:00:00+00:00"),
                ("/mid.md", "First", "2026-12-10T02:00:00+00:00"),
                ("/dup.md", "First", "2026-12-10T01:00:00+00:00"),
            ],
        )
        urls = listing.list_urls(data, "P")
        self.assertEqual(
            [(u["url"], u["session"], u["at"]) for u in urls["items"]],
            [
                ("https://mid.test", "First", "2026-12-10T02:00:00+00:00"),
                ("https://dup.test", "First", "2026-12-10T01:00:00+00:00"),
            ],
        )

    def test_urls_filters_and_file_pagination(self):
        data = _sample_data()
        urls = listing.list_urls(data, "C-CodeX", frm="2026-12-10", to="2026-12-11", tool="Claude", q="gamma", limit=1, cursor="0")
        self.assertEqual(urls["total"], 1)
        self.assertEqual([u["url"] for u in urls["items"]], ["https://example.com/gamma"])
        self.assertIsNone(urls["next_cursor"])

        joined_url = listing.list_urls(data, "C-CodeX", q="/a Alpha")
        self.assertEqual([u["url"] for u in joined_url["items"]], ["https://example.com/a"])

        seen_files = []
        cursor = ""
        while True:
            page = listing.list_files(data, "C-CodeX", limit=2, cursor=cursor)
            seen_files.extend(item["path"] for item in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(
            seen_files,
            [
                "/Users/demo/Work/CCodex/newer_note.md",
                "/Users/demo/Work/CCodex/shared.md",
                "/Users/demo/Work/CCodex/early.md",
                "/Users/demo/Work/CCodex/old_note.md",
            ],
        )

        seen_urls = []
        cursor = ""
        while True:
            page = listing.list_urls(data, "C-CodeX", limit=2, cursor=cursor)
            seen_urls.extend(item["url"] for item in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(
            seen_urls,
            [
                "https://example.com/shared",
                "https://example.com/a",
                "https://example.com/gamma",
            ],
        )

    def test_empty_dates_match_js_in_range(self):
        data = {
            "sessions": [
                {
                    "id": "empty-both",
                    "tool": "Claude",
                    "title": "Empty both",
                    "project": "P",
                    "start": "",
                    "end": "",
                    "files": [{"path": "/eb.md", "short": "~/eb.md", "at": "", "project": "P", "draft": False}],
                    "urls": [{"url": "https://eb.test", "at": ""}],
                },
                {
                    "id": "empty-end",
                    "tool": "Claude",
                    "title": "Empty end",
                    "project": "P",
                    "start": "2026-12-10T04:00:00+00:00",
                    "end": "",
                    "files": [{"path": "/ee.md", "short": "~/ee.md", "at": "", "project": "P", "draft": False}],
                    "urls": [{"url": "https://ee.test", "at": ""}],
                },
            ]
        }
        only_from_files = listing.list_files(data, "P", frm="2026-12-10", to="")
        self.assertEqual([f["path"] for f in only_from_files["items"]], ["/eb.md", "/ee.md"])
        only_from_urls = listing.list_urls(data, "P", frm="2026-12-10", to="")
        self.assertEqual([u["url"] for u in only_from_urls["items"]], ["https://eb.test", "https://ee.test"])

        only_to_files = listing.list_files(data, "P", frm="", to="2026-12-11")
        self.assertEqual([f["path"] for f in only_to_files["items"]], ["/ee.md"])
        only_to_urls = listing.list_urls(data, "P", frm="", to="2026-12-11")
        self.assertEqual([u["url"] for u in only_to_urls["items"]], ["https://ee.test"])

        both_files = listing.list_files(data, "P", frm="2026-12-10", to="2026-12-11")
        self.assertEqual([f["path"] for f in both_files["items"]], ["/ee.md"])

    def test_files_and_urls_carry_kept_session_id(self):
        data = _sample_data()
        files = listing.list_files(data, "C-CodeX")
        self.assertEqual(
            [(f["path"], f["session_id"]) for f in files["items"]],
            [
                ("/Users/demo/Work/CCodex/newer_note.md", "s3"),
                ("/Users/demo/Work/CCodex/shared.md", "s1"),
                ("/Users/demo/Work/CCodex/early.md", "s1"),
                ("/Users/demo/Work/CCodex/old_note.md", "s3"),
            ],
        )
        urls = listing.list_urls(data, "C-CodeX")
        self.assertEqual(
            [(u["url"], u["session_id"]) for u in urls["items"]],
            [
                ("https://example.com/shared", "s1"),
                ("https://example.com/a", "s1"),
                ("https://example.com/gamma", "s3"),
            ],
        )

    def test_files_old_filter_and_old_total(self):
        data = _sample_data()
        all_res = listing.list_files(data, "C-CodeX")
        self.assertEqual(all_res["total"], 4)
        self.assertEqual(all_res["old_total"], 1)

        cur_res = listing.list_files(data, "C-CodeX", old="0")
        self.assertEqual(cur_res["total"], 3)
        self.assertEqual(cur_res["old_total"], 1)
        self.assertEqual(
            [f["path"] for f in cur_res["items"]],
            [
                "/Users/demo/Work/CCodex/newer_note.md",
                "/Users/demo/Work/CCodex/shared.md",
                "/Users/demo/Work/CCodex/early.md",
            ],
        )

        old_res = listing.list_files(data, "C-CodeX", old="1")
        self.assertEqual(old_res["total"], 1)
        self.assertEqual(old_res["old_total"], 1)
        self.assertEqual([f["path"] for f in old_res["items"]], ["/Users/demo/Work/CCodex/old_note.md"])

        other_res = listing.list_files(data, "C-CodeX", old="bogus")
        self.assertEqual(other_res["total"], 4)
        self.assertEqual(other_res["old_total"], 1)

        q_old = listing.list_files(data, "C-CodeX", q="old_note", old="0")
        self.assertEqual((q_old["items"], q_old["total"], q_old["old_total"]), ([], 0, 1))

        q_cur = listing.list_files(data, "C-CodeX", q="newer_note", old="0")
        self.assertEqual((len(q_cur["items"]), q_cur["total"], q_cur["old_total"]), (1, 1, 0))

    def test_filter_ext_sort_name_and_pinned_search(self):
        data = _sample_data()
        data["sessions"][0]["files"].append({
            "path": "/Users/demo/Work/CCodex/app.py",
            "short": "~/Work/CCodex/app.py",
            "at": "2026-12-10T04:05:00+00:00",
            "project": "C-CodeX",
            "old": "",
            "draft": False,
        })
        data["pins"] = [{"project": "C-CodeX", "path": "/Users/demo/Work/CCodex/shared.md"}]

        # Filter by ext before pagination and expose available extensions
        py_only = listing.list_files(data, "C-CodeX", ext=".py", limit=1)
        self.assertEqual(py_only["total"], 1)
        self.assertEqual([f["path"] for f in py_only["items"]], ["/Users/demo/Work/CCodex/app.py"])
        self.assertEqual(py_only["exts"], [".md", ".py"])

        # Sort by name before pagination
        p1 = listing.list_files(data, "C-CodeX", sort="name", limit=2, cursor="0")
        p2 = listing.list_files(data, "C-CodeX", sort="name", limit=2, cursor=p1["next_cursor"])
        names = [f["path"].rsplit("/", 1)[-1] for f in p1["items"] + p2["items"]]
        self.assertEqual(names, ["app.py", "early.md", "newer_note.md", "old_note.md"])

        # Searching includes pinned matches while unfiltered list still excludes non-old pins
        q_pin = listing.list_files(data, "C-CodeX", q="shared", old="0")
        self.assertEqual([f["path"] for f in q_pin["items"]], ["/Users/demo/Work/CCodex/shared.md"])


if __name__ == "__main__":
    unittest.main()
