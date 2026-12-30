import importlib.util
import unittest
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
        self.fixture = {
            "matches": [
                {"match_id": "100", "match_status": "RESULT", "downloads": {"espncricinfo": False}},
                {"match_id": "101", "match_status": "RESULT", "downloads": {"espncricinfo": True}},
                {"match_id": "102", "match_status": "UPCOMING", "downloads": {"espncricinfo": False}},
                {"match_id": "103", "match_status": "RESULT", "downloads": {}},
            ]
        }

    def test_selects_only_completed_false_or_missing_flags(self):
        selected = module.select_matches(self.fixture)
        self.assertEqual([row["match_id"] for row in selected], ["100", "103"])

    def test_match_id_filter_still_obeys_completion_and_flag(self):
        self.assertEqual([row["match_id"] for row in module.select_matches(self.fixture, "100")], ["100"])
        self.assertEqual(module.select_matches(self.fixture, "101"), [])
        self.assertEqual(module.select_matches(self.fixture, "102"), [])

    def test_unknown_match_id_fails(self):
        with self.assertRaises(RuntimeError):
            module.select_matches(self.fixture, "999")


if __name__ == "__main__":
    unittest.main()
