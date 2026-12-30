import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "downloaders" / "download_espn_bbl_matches.py"
spec = importlib.util.spec_from_file_location("espn_downloader", SCRIPT)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


class AnalyseCoreRefsTests(unittest.TestCase):
    def test_deduplicates_repeated_refs_and_records_locations(self):
        entries = [
            ("https://core.espnuk.org/detail/1", 9, 7),
            ("https://core.espnuk.org/detail/2", 9, 8),
            ("https://core.espnuk.org/detail/1", 9, 8),
        ]
        unique_refs, duplicates = module.analyse_core_refs(entries)
        self.assertEqual(unique_refs, [
            "https://core.espnuk.org/detail/1",
            "https://core.espnuk.org/detail/2",
        ])
        self.assertEqual(duplicates, [{
            "ref": "https://core.espnuk.org/detail/1",
            "occurrences": [
                {"page": 9, "item_index": 7},
                {"page": 9, "item_index": 8},
            ],
        }])

    def test_no_duplicates(self):
        unique_refs, duplicates = module.analyse_core_refs([
            ("https://core.espnuk.org/detail/1", 1, 1),
        ])
        self.assertEqual(unique_refs, ["https://core.espnuk.org/detail/1"])
        self.assertEqual(duplicates, [])


class SelectMatchesTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc)
        self.fixture = {
            "matches": [
                {"match_id": "100", "start_time_utc": "2026-12-30T08:00:00Z",
                 "match_status": None, "downloads": {"espncricinfo": False}},
                {"match_id": "101", "start_time_utc": "2026-12-29T08:00:00Z",
                 "match_status": "RESULT", "downloads": {"espncricinfo": True}},
                {"match_id": "102", "start_time_utc": "2027-01-01T08:00:00Z",
                 "match_status": "UPCOMING", "downloads": {"espncricinfo": False}},
                {"match_id": "103", "start_time_utc": "2026-12-28T08:00:00Z",
                 "match_status": "UPCOMING", "downloads": {}},
                {"match_id": "104", "start_time_utc": "2026-12-30T08:00:00Z",
                 "match_status": "RESULT", "downloads": {"espncricinfo": False}},
            ]
        }

    def test_selects_started_matches_regardless_of_match_status(self):
        selected = module.select_matches(self.fixture, now=self.now)
        self.assertEqual([row["match_id"] for row in selected], ["103", "100", "104"])

    def test_future_matches_are_not_selected(self):
        selected = module.select_matches(self.fixture, now=self.now)
        self.assertNotIn("102", [row["match_id"] for row in selected])

    def test_downloaded_matches_are_not_selected(self):
        selected = module.select_matches(self.fixture, now=self.now)
        self.assertNotIn("101", [row["match_id"] for row in selected])

    def test_match_id_filter_still_obeys_start_time_and_download_flag(self):
        self.assertEqual([row["match_id"] for row in module.select_matches(self.fixture, "100", self.now)], ["100"])
        self.assertEqual(module.select_matches(self.fixture, "101", self.now), [])
        self.assertEqual(module.select_matches(self.fixture, "102", self.now), [])

    def test_unknown_match_id_fails(self):
        with self.assertRaises(RuntimeError):
            module.select_matches(self.fixture, "999", self.now)

    def test_invalid_or_timezone_naive_start_time_fails(self):
        for value in ("not-a-date", "2026-12-30T08:00:00"):
            fixture = {"matches": [{"match_id": "200", "start_time_utc": value}]}
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                module.select_matches(fixture, now=self.now)

    def test_fixture_counts(self):
        self.assertEqual(module.fixture_counts(self.fixture, self.now), (5, 1, 3, 1))


if __name__ == "__main__":
    unittest.main()
