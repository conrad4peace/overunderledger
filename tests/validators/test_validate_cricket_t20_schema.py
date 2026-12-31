#!/usr/bin/env python3
"""Validate extracted Cricket-T20 canonical JSON files against the YAML schema.

Run from the repository root:
    python3 -m unittest discover -s tests/validators -v

The test validates every canonical_match.json currently present in the ESPN
BBL extracted-data directory. It deliberately discovers files dynamically so
newly extracted matches are included without changing the test.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPOSITORY_ROOT / "schemas" / "cricket-T20.yaml"
EXTRACTED_ROOT = (
    REPOSITORY_ROOT
    / "data"
    / "working"
    / "unverified"
    / "BBL"
    / "2026_27"
    / "extracted"
    / "espncricinfo"
)


def load_schema(path: Path) -> dict[str, Any]:
    """Load and structurally check the JSON Schema stored as YAML."""
    with path.open("r", encoding="utf-8") as handle:
        schema = yaml.safe_load(handle)
    if not isinstance(schema, dict):
        raise ValueError(f"Schema must contain a YAML object: {path}")
    Draft202012Validator.check_schema(schema)
    return schema


def validation_errors(
    validator: Draft202012Validator, document: dict[str, Any]
) -> list[str]:
    """Return all schema errors in a stable, readable order."""
    errors = sorted(
        validator.iter_errors(document),
        key=lambda error: (list(map(str, error.absolute_path)), error.message),
    )
    messages: list[str] = []
    for error in errors:
        location = "$"
        for part in error.absolute_path:
            location += f"[{part}]" if isinstance(part, int) else f".{part}"
        messages.append(f"{location}: {error.message}")
    return messages


class CricketT20CanonicalSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not SCHEMA_PATH.is_file():
            raise FileNotFoundError(f"Cricket-T20 schema not found: {SCHEMA_PATH}")
        cls.schema = load_schema(SCHEMA_PATH)
        cls.validator = Draft202012Validator(
            cls.schema, format_checker=FormatChecker()
        )
        cls.match_files = sorted(EXTRACTED_ROOT.glob("*/canonical_match.json"))

    def test_all_extracted_matches_conform_to_cricket_t20_schema(self) -> None:
        self.assertTrue(
            self.match_files,
            f"No canonical match files found under {EXTRACTED_ROOT}. "
            "Run the ESPN BBL extractor first.",
        )

        failures: list[str] = []
        invalid_files = 0
        for path in self.match_files:
            with self.subTest(match_file=str(path.relative_to(REPOSITORY_ROOT))):
                try:
                    with path.open("r", encoding="utf-8") as handle:
                        document = json.load(handle)
                except (OSError, json.JSONDecodeError) as exc:
                    invalid_files += 1
                    failures.append(f"{path.parent.name}: cannot read valid JSON: {exc}")
                    continue

                if not isinstance(document, dict):
                    invalid_files += 1
                    failures.append(f"{path.parent.name}: top-level JSON value is not an object")
                    continue

                errors = validation_errors(self.validator, document)
                if errors:
                    invalid_files += 1
                    match_id = document.get("match", {}).get("match_id", path.parent.name)
                    failures.extend(
                        f"Match {match_id} ({path.name}) — {message}"
                        for message in errors
                    )

        print(
            f"\nCricket-T20 schema validation: "
            f"{len(self.match_files) - invalid_files} "
            f"valid file(s) out of {len(self.match_files)} discovered."
        )
        if failures:
            self.fail(
                f"{len(failures)} schema/JSON validation error(s):\n  - "
                + "\n  - ".join(failures)
            )


if __name__ == "__main__":
    unittest.main()
