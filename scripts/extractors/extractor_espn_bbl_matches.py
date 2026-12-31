#!/usr/bin/env python3
"""Extract ESPN BBL match metadata into the canonical Cricket-T20 schema.

Version: Beta-4

Beta-2 added team totals, participating-player identity and source provenance.
Beta-3 corrected legal-ball aggregates and batting-order positions.
Beta-4 populates each participating player's Cricket-T20 prop-line statistics.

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
from datetime import datetime, timezone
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


def integer_value(value: Any, label: str) -> int:
    """Convert an ESPN numeric value to a non-negative integer."""
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ExtractionError(f"Missing or invalid {label}: {value!r}") from exc
    if result < 0:
        raise ExtractionError(f"Negative {label}: {result}")
    return result


def line_stat(line: dict[str, Any], stat_name: str) -> int | None:
    """Find a named numeric statistic in an ESPN competitor innings line."""
    statistics = line.get("statistics") or {}
    for category in statistics.get("categories") or []:
        for stat in category.get("stats") or []:
            if stat.get("name") == stat_name:
                value = stat.get("value")
                if value is not None and value != "":
                    return integer_value(value, f"innings {stat_name}")
    return None


def line_balls(line: dict[str, Any]) -> int:
    """Return actual legal balls from ESPN's explicit balls statistic.

    ESPN's top-level overs value can represent the innings allocation
    (for example, 20 overs), rather than the number actually bowled. It must
    not be used to calculate balls faced or bowled.
    """
    value = line_stat(line, "balls")
    if value is None:
        raise ExtractionError("ESPN innings line is missing its actual legal-ball statistic")
    return value


def player_batting_position(entry: dict[str, Any], player_name: str, team_id: str) -> int:
    """Read a player's scorecard batting position from ESPN roster linescores."""
    positions: set[int] = set()
    for period in entry.get("linescores") or []:
        if not isinstance(period, dict):
            continue
        for line in period.get("linescores") or []:
            if not isinstance(line, dict):
                continue
            value = line_stat(line, "battingPosition")
            if value is not None and value > 0:
                positions.add(value)
    if len(positions) != 1:
        raise ExtractionError(
            f"Expected one valid ESPN battingPosition for {player_name} "
            f"(team {team_id}); found {sorted(positions)}"
        )
    return positions.pop()


def player_prop_stats(entry: dict[str, Any], player_name: str, team_id: str) -> dict[str, Any]:
    """Build the canonical player prop lines from ESPN roster innings statistics.

    ESPN names balls faced "ballsFaced" in batting lines and legal balls bowled
    "balls" in bowling lines. The canonical overs field stores legal balls,
    consistent with the schema's integer representation.
    """
    batting: dict[str, Any] | None = None
    bowling: dict[str, Any] | None = None

    for period in entry.get("linescores") or []:
        if not isinstance(period, dict):
            continue
        stats: dict[str, Any] = {}
        for category in (period.get("statistics") or {}).get("categories") or []:
            for stat in category.get("stats") or []:
                name = stat.get("name")
                if name:
                    stats[name] = stat.get("value")

        # ESPN assigns a battingPosition to DNB players too (often 12).
        # The explicit batted flag, not battingPosition, determines participation.
        if stats.get("batted") is not None and integer_value(stats.get("batted"), "player batted flag") == 1:
            if batting is not None:
                raise ExtractionError(f"Multiple batting innings found for {player_name} (team {team_id})")
            batting = stats

        bowling_position = stats.get("bowlingPosition")
        if bowling_position is not None and integer_value(bowling_position, "player bowling position") > 0:
            if bowling is not None:
                raise ExtractionError(f"Multiple bowling innings found for {player_name} (team {team_id})")
            bowling = stats

    if batting is None:
        batting_values: dict[str, Any] = {
            "runs": "DNB", "balls": "DNB", "fours": "DNB", "sixes": "DNB"
        }
    else:
        batting_values = {
            "runs": integer_value(batting.get("runs"), f"{player_name} batting runs"),
            "balls": integer_value(batting.get("ballsFaced"), f"{player_name} balls faced"),
            "fours": integer_value(batting.get("fours"), f"{player_name} fours"),
            "sixes": integer_value(batting.get("sixes"), f"{player_name} sixes"),
        }

    if bowling is None:
        bowling_values: dict[str, Any] = {"wickets": "DNB", "overs": "DNB"}
    else:
        bowling_values = {
            "wickets": integer_value(bowling.get("wickets"), f"{player_name} bowling wickets"),
            "overs": integer_value(bowling.get("balls"), f"{player_name} legal balls bowled"),
        }

    return {
        "@type": "PropLines-Cricket-T20",
        **batting_values,
        **bowling_values,
    }


def build_team_stats(competition: dict[str, Any], rosters: Any, match_id: str) -> list[dict[str, Any]]:
    """Build team aggregates and participating-player identities from ESPN summary."""
    competitors = competition.get("competitors")
    if not isinstance(competitors, list) or len(competitors) != 2:
        raise ExtractionError(f"Expected two competing teams for Cricket-T20 match {match_id}")
    if not isinstance(rosters, list):
        raise ExtractionError(f"ESPN summary has no rosters array for {match_id}")

    roster_by_team: dict[str, dict[str, Any]] = {}
    for roster in rosters:
        if isinstance(roster, dict):
            team_id = str((roster.get("team") or {}).get("id") or "")
            if team_id:
                roster_by_team[team_id] = roster

    team_lines: dict[str, list[dict[str, Any]]] = {}
    team_names: dict[str, str] = {}
    for competitor in competitors:
        team = competitor.get("team") or {}
        team_id = str(competitor.get("id") or team.get("id") or "")
        team_name = team.get("displayName") or team.get("name")
        if not team_id or not isinstance(team_name, str) or not team_name.strip():
            raise ExtractionError(f"ESPN competitor is missing team ID/name for {match_id}")
        team_names[team_id] = team_name.strip()
        lines = competitor.get("linescores")
        if not isinstance(lines, list):
            raise ExtractionError(f"ESPN competitor {team_id} has no innings linescores")
        team_lines[team_id] = [line for line in lines if isinstance(line, dict)]

    team_ids = list(team_names)
    output: list[dict[str, Any]] = []
    for team_id in team_ids:
        opponent_id = next(other for other in team_ids if other != team_id)
        batting_candidates = [line for line in team_lines[team_id]
                              if line.get("runs") is not None and integer_value(line["runs"], "team runs") > 0]
        bowling_candidates = [line for line in team_lines[opponent_id]
                              if line.get("runs") is not None and integer_value(line["runs"], "opponent runs") > 0]
        if len(batting_candidates) != 1 or len(bowling_candidates) != 1:
            raise ExtractionError(f"Could not identify one batting innings per team for {match_id}")
        batting, bowling = batting_candidates[0], bowling_candidates[0]

        roster = roster_by_team.get(team_id)
        if roster is None or not isinstance(roster.get("roster"), list):
            raise ExtractionError(f"ESPN summary has no usable roster for team {team_id} in {match_id}")
        players: list[dict[str, Any]] = []
        seen_player_ids: set[str] = set()
        for entry in roster["roster"]:
            if not isinstance(entry, dict):
                continue
            started = entry.get("starter") is True
            substituted_in = entry.get("subbedIn") is True
            if not (started or substituted_in):
                continue
            athlete = entry.get("athlete") or {}
            player_id = str(athlete.get("id") or "").strip()
            player_name = athlete.get("displayName") or athlete.get("name")
            if not player_id or not isinstance(player_name, str) or not player_name.strip():
                raise ExtractionError(f"Participating player is missing ID/name for team {team_id}")
            if player_id in seen_player_ids:
                continue
            seen_player_ids.add(player_id)
            batting_position = player_batting_position(entry, player_name.strip(), team_id)
            players.append({
                "player_id": player_id,
                "player_name": player_name.strip(),
                "team_position": batting_position,
                "stats": player_prop_stats(entry, player_name.strip(), team_id),
            })
        if not players:
            raise ExtractionError(f"No participating players found for team {team_id} in {match_id}")
        players.sort(key=lambda player: player["team_position"])

        # The opponent's batting innings is the current team's bowling innings.
        # Use its actual legal-ball statistic, not the allocated overs limit.
        bowling_balls = line_balls(bowling)

        output.append({
            "team_id": team_id,
            "team_name": team_names[team_id],
            "team_stats": {
                "total_runs": integer_value(batting.get("runs"), "team total runs"),
                "total_balls_batting": line_balls(batting),
                "total_wickets": integer_value(bowling.get("wickets"), "team wickets taken"),
                "total_balls_bowling": bowling_balls,
            },
            "players": players,
        })
    return output


def build_sources(match_id: str, raw_dir: Path, core: dict[str, Any], summary_path: Path) -> list[dict[str, Any]]:
    """Build provenance from the downloader manifest and preserved raw files."""
    manifest_path = raw_dir / match_id / "raw" / "download_manifest.json"
    manifest = read_json(manifest_path)
    retrieved_at = manifest.get("retrieved_at_utc") or core.get("retrieved_at_utc")
    if not isinstance(retrieved_at, str) or not retrieved_at.strip():
        raise ExtractionError(f"Download provenance has no retrieved_at_utc for {match_id}")
    try:
        parsed = datetime.fromisoformat(retrieved_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ExtractionError(f"Invalid retrieved_at_utc for {match_id}: {retrieved_at!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ExtractionError(f"retrieved_at_utc must include a timezone for {match_id}")
    series_id = str(core.get("series_id") or manifest.get("series_id") or "")
    source_url = (f"https://site.api.espn.com/apis/site/v2/sports/cricket/{series_id}/summary?event={match_id}"
                  if series_id else None)
    return [{
        "provider": str(manifest.get("provider") or "espncricinfo"),
        "provider_match_id": str(manifest.get("match_id") or match_id),
        "retrieved_at_utc": parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source_url": source_url,
        "source_file": str(summary_path.relative_to(REPOSITORY_ROOT)),
    }]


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
    team_stats = build_team_stats(competition, summary.get("rosters"), match_id)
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
        "team_stats": team_stats,
        "sources": build_sources(match_id, raw_dir, core, summary_path),
        "notes": ["Player prop-line statistics are populated in Beta-4."],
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
