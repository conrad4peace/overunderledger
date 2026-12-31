#!/usr/bin/env python3
"""Extract ESPN BBL match metadata into the canonical Cricket-T20 schema.

Version: Beta-1

Beta-1 deliberately populates match and competition metadata only. The
team_stats, sources and notes fields are emitted as JSON null, as requested.
This is an intentionally partial document and does not yet validate against
the current schema, which requires team_stats and sources to be arrays.

Run from the repository root:
    python3 scripts/extractors/extractor_espn_bbl_matches.py
    python3 scripts/extractors/extractor_espn_bbl_matches.py --match-id 1545514

Raw ESPN files are read-only. Output is written separately under extracted/.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = REPOSITORY_ROOT / "data/fixtures/BBL/2026-2027_bbl_fixtures.json"
DEFAULT_WORKING = REPOSITORY_ROOT / "data/working/unverified/BBL/2026_27/espncricinfo"
DEFAULT_OUTPUT = REPOSITORY_ROOT / "data/working/unverified/BBL/2026_27/extracted/espncricinfo"


class ExtractionError(RuntimeError):
    """Raised when required source data is missing or inconsistent."""


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ExtractionError(f"File not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Invalid JSON in {path} at line {exc.lineno}: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise ExtractionError(f"Expected a JSON object in {path}")
    return value


def ref_id(value: Any) -> str | None:
    """Return the final path segment from an ESPN Core $ref."""
    if not isinstance(value, dict):
        return None
    ref = value.get("$ref")
    if not isinstance(ref, str):
        return None
    return ref.rstrip("/").rsplit("/", 1)[-1]


def parse_match_number(value: Any) -> int | None:
    """Extract the numeric match number without an ordinal suffix."""
    if not isinstance(value, str):
        return None
    match = re.search(r"\b(\d+)(?:st|nd|rd|th)\s+Match\b", value, re.IGNORECASE)
    return int(match.group(1)) if match else None


def parse_score(score: Any) -> int | None:
    """Read the leading team-run total from an ESPN competitor score string."""
    if not isinstance(score, str):
        return None
    match = re.match(r"\s*(\d+)", score)
    return int(match.group(1)) if match else None


def parse_winner(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


def build_result(competition: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    competitors = competition.get("competitors")
    if not isinstance(competitors, list):
        raise ExtractionError("ESPN summary has no competitors array")

    winners = [team for team in competitors if parse_winner(team.get("winner"))]
    if len(winners) != 1:
        raise ExtractionError(
            f"Expected exactly one ESPN winner; found {len(winners)}. "
            "The match may not have a final result yet."
        )

    winner = winners[0]
    winner_id = str(winner.get("id") or (winner.get("team") or {}).get("id") or "")
    winner_name = (winner.get("team") or {}).get("displayName") or (winner.get("team") or {}).get("name")
    if not winner_id or not winner_name:
        raise ExtractionError("Winner is missing a team ID or name")

    loser_candidates = [team for team in competitors if team is not winner]
    if len(loser_candidates) != 1:
        raise ExtractionError("Expected exactly one opposing team")
    loser = loser_candidates[0]
    winner_runs = parse_score(winner.get("score"))
    loser_runs = parse_score(loser.get("score"))
    if winner_runs is None or loser_runs is None:
        raise ExtractionError("Could not read both final team scores from ESPN summary")

    margin_runs = winner_runs - loser_runs
    margin_wickets = None
    if margin_runs <= 0:
        # Beta-1 only derives run margins. Other result forms remain explicit nulls.
        margin_runs = None

    description = f"{winner_name} won by {winner_runs - loser_runs} runs" if winner_runs > loser_runs else f"{winner_name} won"
    return "completed", {
        "description": description,
        "winner_team_id": winner_id,
        "margin_runs": margin_runs,
        "margin_wickets": margin_wickets,
        "method": None,
    }


def extract_one(
    fixture_match: dict[str, Any],
    raw_dir: Path,
    output_dir: Path,
    gender: str,
) -> Path:
    match_id = str(fixture_match.get("match_id", "")).strip()
    if not match_id:
        raise ExtractionError("Fixture entry has no match_id")

    core_path = raw_dir / match_id / "raw" / "espn_core_events.json"
    summary_path = raw_dir / match_id / "raw" / "espn_site_summary.json"
    core = read_json(core_path)
    summary = read_json(summary_path)

    if str(core.get("match_id")) != match_id:
        raise ExtractionError(f"Core aggregate match_id does not match fixture {match_id}")

    header = summary.get("header") or {}
    competitions = header.get("competitions") or []
    if not competitions:
        raise ExtractionError(f"ESPN summary has no competition metadata for {match_id}")
    competition = competitions[0]

    competitors = competition.get("competitors")
    if not isinstance(competitors, list) or len(competitors) < 2:
        raise ExtractionError(f"ESPN summary has incomplete competing teams for {match_id}")

    competing_teams: list[dict[str, str]] = []
    for competitor in competitors:
        team = competitor.get("team") or {}
        team_id = str(competitor.get("id") or team.get("id") or "")
        team_name = team.get("displayName") or team.get("name")
        if not team_id or not isinstance(team_name, str) or not team_name.strip():
            raise ExtractionError(f"ESPN competitor is missing team ID/name for {match_id}")
        competing_teams.append({"team_id": team_id, "team_name": team_name.strip()})

    match_status, result = build_result(competition)
    game_info = summary.get("gameInfo") or {}
    venue = game_info.get("venue") or {}
    address = venue.get("address") or {}

    match_date = fixture_match.get("match_date_utc")
    start_time = fixture_match.get("start_time_utc")
    if not isinstance(match_date, str) or not match_date:
        raise ExtractionError(f"Fixture {match_id} has no match_date_utc")
    if not isinstance(start_time, str) or not start_time:
        raise ExtractionError(f"Fixture {match_id} has no start_time_utc")

    match_name = fixture_match.get("match_name") or header.get("competitions", [{}])[0].get("description")
    match_number = parse_match_number(match_name)
    # ESPN Site summary places league metadata under header, not at root.
    league = header.get("league") or {}
    leagues = header.get("leagues") or []
    fallback_league = leagues[0] if leagues else {}
    competition_code = str(league.get("id") or fallback_league.get("id") or "")
    competition_name = league.get("name") or fallback_league.get("name")
    if not competition_code or not competition_name:
        raise ExtractionError(f"ESPN summary is missing competition code/name for {match_id}")

    output = {
        "schema_version": "2.0.0",
        "sport": "cricket",
        "game_type": "T20",
        "competition": {
            "code": competition_code,
            "name": competition_name,
            "gender": gender,
        },
        "season": str((header.get("season") or {}).get("year") or (header.get("season") or {}).get("year")),
        "match": {
            "match_id": match_id,
            "date_utc": match_date,
            "start_time_utc": start_time,
            "match_number": match_number,
            "match_type": None,
            "match_status": match_status,
            "result": result,
            "venue": {
                "venue_id": str(venue["id"]) if venue.get("id") is not None else None,
                "name": venue.get("fullName") or fixture_match.get("venue"),
                "city": address.get("city") or fixture_match.get("city"),
                "country": address.get("country"),
            },
            "competing_teams": competing_teams,
        },
        "team_stats": None,
        "sources": None,
        "notes": None,
    }

    if not output["season"] or output["season"] == "None":
        raise ExtractionError(f"ESPN summary is missing season year for {match_id}")
    if not output["match"]["venue"]["name"]:
        raise ExtractionError(f"Venue name is missing for {match_id}")

    destination = output_dir / match_id / "canonical_match.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return destination


def load_fixture(path: Path) -> list[dict[str, Any]]:
    fixture = read_json(path)
    matches = fixture.get("matches")
    if not isinstance(matches, list):
        raise ExtractionError("Fixture JSON must contain a matches array")
    return matches


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract ESPN BBL match metadata into canonical Cricket-T20 JSON.")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_WORKING,
                        help="Provider directory containing <match_id>/raw/")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--match-id", help="Extract one match only; default is all downloaded matches.")
    parser.add_argument("--gender", choices=("male", "female", "mixed"), default="male")
    args = parser.parse_args()

    try:
        matches = load_fixture(args.fixture)
        if args.match_id:
            matches = [m for m in matches if str(m.get("match_id")) == args.match_id]
            if not matches:
                raise ExtractionError(f"Match ID {args.match_id} not found in fixture")

        selected = [
            match for match in matches
            if (args.raw_dir / str(match.get("match_id")) / "raw" / "espn_core_events.json").is_file()
        ]
        if args.match_id and not selected:
            raise ExtractionError(f"No downloaded ESPN Core aggregate found for match {args.match_id}")

        print(f"Matches available for extraction: {len(selected)}")
        successes = 0
        failures = 0
        for fixture_match in selected:
            match_id = str(fixture_match.get("match_id"))
            try:
                path = extract_one(fixture_match, args.raw_dir, args.output_dir, args.gender)
                print(f"SUCCESS: {match_id} -> {path}")
                successes += 1
            except (ExtractionError, OSError, ValueError) as exc:
                print(f"FAILED: {match_id}: {exc}", file=sys.stderr)
                failures += 1

        print(f"Extraction summary: {successes} succeeded | {failures} failed")
        return 1 if failures else 0
    except ExtractionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
