#!/usr/bin/env python3
"""Generate a static Cricket-T20 HTML page from canonical Over Under Ledger JSON.

The input files must already be canonical, provider-independent match data.
This script does not read provider-native files, make network requests, or
perform verification. It generates presentation markup only; browser-side
JavaScript and CSS will provide interactive selection and threshold styling.

Run from the repository root:
    python3 scripts/content_generators/contentGenerator-cricket-T20.py
    python3 scripts/content_generators/contentGenerator-cricket-T20.py --input-dir data/published/BBL/2026_27
    python3 scripts/content_generators/contentGenerator-cricket-T20.py --output bbl-2026-27.html
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = REPOSITORY_ROOT / "data/published/BBL/2026_27"
DEFAULT_OUTPUT = REPOSITORY_ROOT / "bbl-2026-27.html"

# These are canonical prop-line keys, not provider-specific statistic names.
PLAYER_STATS = (
    ("runs", "Runs"),
    ("balls", "Balls"),
    ("fours", "Fours"),
    ("sixes", "Sixes"),
    ("wickets", "Wickets"),
    ("overs", "Overs"),
)


class ContentGenerationError(RuntimeError):
    """Raised when canonical input data cannot be rendered safely."""


def read_match(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContentGenerationError(
            f"Invalid JSON in {path} at line {exc.lineno}: {exc.msg}"
        ) from exc
    except OSError as exc:
        raise ContentGenerationError(f"Could not read {path}: {exc}") from exc

    if not isinstance(value, dict):
        raise ContentGenerationError(f"Expected a JSON object in {path}")
    return value


def load_matches(input_dir: Path, season: str | None) -> list[dict[str, Any]]:
    paths = sorted(input_dir.rglob("canonical_match.json"))
    if not paths:
        raise ContentGenerationError(
            f"No canonical_match.json files found beneath {input_dir}"
        )

    matches: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for path in paths:
        match_data = read_match(path)
        match = match_data.get("match")
        if not isinstance(match, dict):
            raise ContentGenerationError(f"{path}: missing match object")

        match_id = str(match.get("match_id") or "").strip()
        if not match_id:
            raise ContentGenerationError(f"{path}: match.match_id is missing")
        if match_id in seen_ids:
            raise ContentGenerationError(f"Duplicate canonical match_id: {match_id}")
        seen_ids.add(match_id)

        if match_data.get("sport") != "cricket" or match_data.get("game_type") != "T20":
            raise ContentGenerationError(f"{path}: expected cricket T20 canonical data")

        match_season = str(match_data.get("season") or "")
        if season and match_season != season:
            continue

        start_time = match.get("start_time_utc")
        if not isinstance(start_time, str) or not start_time.strip():
            raise ContentGenerationError(
                f"{path}: match.start_time_utc is required for browser-local date handling"
            )

        teams = match_data.get("team_stats")
        if not isinstance(teams, list) or not teams:
            raise ContentGenerationError(f"{path}: team_stats must be a non-empty array")

        matches.append(match_data)

    if not matches:
        qualifier = f" for season {season}" if season else ""
        raise ContentGenerationError(f"No canonical matches found{qualifier}")

    # Sort by the absolute UTC start instant. The browser will convert each
    # timestamp to its own local date for display and local-date comparisons.
    matches.sort(key=lambda item: str(item["match"]["start_time_utc"]))
    return matches


def player_key(player: dict[str, Any]) -> str:
    player_id = player.get("player_id")
    if player_id is not None and str(player_id).strip():
        return f"id:{str(player_id).strip()}"
    return f"name:{str(player.get('player_name') or '').strip().casefold()}"


def build_team_views(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build one team table per team, with its own match columns and player rows."""
    teams: dict[str, dict[str, Any]] = {}

    for match_data in matches:
        match = match_data["match"]
        for team_data in match_data["team_stats"]:
            team_id = str(team_data.get("team_id") or "").strip()
            team_name = str(team_data.get("team_name") or "").strip()
            if not team_id or not team_name:
                raise ContentGenerationError(
                    f"Match {match['match_id']}: team is missing team_id or team_name"
                )

            team = teams.setdefault(team_id, {
                "team_id": team_id,
                "team_name": team_name,
                "matches": [],
                "players": {},
            })
            if team["team_name"] != team_name:
                raise ContentGenerationError(
                    f"Team ID {team_id} has inconsistent names: "
                    f"{team['team_name']!r} and {team_name!r}"
                )

            team["matches"].append(match_data)
            for player in team_data.get("players", []):
                key = player_key(player)
                if key == "name:":
                    raise ContentGenerationError(
                        f"Match {match['match_id']}: player is missing player_name"
                    )
                existing = team["players"].get(key)
                if existing is None:
                    team["players"][key] = {
                        "player_id": player.get("player_id"),
                        "player_name": str(player["player_name"]),
                        "team_position": player.get("team_position"),
                        "match_stats": {},
                    }
                    existing = team["players"][key]
                elif existing["player_name"] != str(player["player_name"]):
                    raise ContentGenerationError(
                        f"Player identity {key} has inconsistent names within "
                        f"{team_name}: {existing['player_name']!r} and {player['player_name']!r}"
                    )
                existing["match_stats"][str(match["match_id"])] = player.get("stats", {})

    result = list(teams.values())
    for team in result:
        team["matches"].sort(
            key=lambda item: str(item["match"]["start_time_utc"])
        )
        team["players"] = sorted(
            team["players"].values(),
            key=lambda player: (
                player["team_position"] is None,
                player["team_position"] if player["team_position"] is not None else 0,
                player["player_name"].casefold(),
            ),
        )
    result.sort(key=lambda team: team["team_name"].casefold())
    return result


def render_stat_cell(stats: dict[str, Any], stat_key: str) -> str:
    value = stats.get(stat_key)
    if value is None:
        display = ""
        value_attribute = ""
        state = "missing"
    elif value == "DNB":
        display = "DNB"
        value_attribute = ' data-value="DNB"'
        state = "dnb"
    elif isinstance(value, int) and not isinstance(value, bool):
        display = str(value)
        value_attribute = f' data-value="{value}"'
        state = "numeric"
    else:
        raise ContentGenerationError(
            f"Unsupported canonical value for {stat_key}: {value!r}"
        )

    return (
        f'<td class="stat-cell stat-{stat_key}" data-stat="{stat_key}" '
        f'data-state="{state}"{value_attribute}>'
        f'<span class="stat-value">{html.escape(display)}</span></td>'
    )


def render_team_table(team: dict[str, Any]) -> str:
    team_name = html.escape(team["team_name"])
    team_id = html.escape(team["team_id"], quote=True)
    output = [
        f'<section class="team-section" data-team-id="{team_id}">',
        f"  <h2 class=\"team-heading\">{team_name}</h2>",
        '  <div class="table-scroll">',
        '    <table class="match-stat-table">',
        "      <thead>",
        "        <tr class=\"match-heading-row\">",
        '          <th class="player-heading" rowspan="2" scope="col">Player</th>',
    ]

    for match_data in team["matches"]:
        match = match_data["match"]
        match_id = html.escape(str(match["match_id"]), quote=True)
        timestamp = html.escape(str(match["start_time_utc"]), quote=True)
        match_number = match.get("match_number")
        label = f"Match {match_number}" if match_number is not None else "Match"
        title = html.escape(
            f"{match.get('venue', {}).get('name', '')} | {match_id}",
            quote=True,
        )
        output.append(
            f'          <th class="match-heading" colspan="{len(PLAYER_STATS)}" '
            f'data-match-id="{match_id}" data-match-start-utc="{timestamp}" '
            f'title="{title}" scope="colgroup">'
            f'<time datetime="{timestamp}">{html.escape(label)}</time></th>'
        )

    output.append("        </tr>")
    output.append('        <tr class="stat-heading-row">')
    for _match_data in team["matches"]:
        for stat_key, stat_label in PLAYER_STATS:
            output.append(
                f'          <th class="stat-heading stat-{stat_key}" '
                f'data-stat="{stat_key}" scope="col">{stat_label}</th>'
            )
    output.append("        </tr>")
    output.append("      </thead>")
    output.append("      <tbody>")

    for player in team["players"]:
        player_id = player.get("player_id")
        player_id_attr = (
            f' data-player-id="{html.escape(str(player_id), quote=True)}"'
            if player_id is not None else ""
        )
        output.append(f'        <tr class="player-row"{player_id_attr}>')
        output.append(
            f'          <th class="player-name" scope="row">'
            f'{html.escape(player["player_name"])}</th>'
        )
        for match_data in team["matches"]:
            match_id = str(match_data["match"]["match_id"])
            stats = player["match_stats"].get(match_id, {})
            for stat_key, _stat_label in PLAYER_STATS:
                output.append(f"          {render_stat_cell(stats, stat_key)}")
        output.append("        </tr>")

    output.extend([
        "      </tbody>",
        "    </table>",
        "  </div>",
        "</section>",
    ])
    return "\n".join(output)


def render_html(matches: list[dict[str, Any]], page_title: str) -> str:
    first = matches[0]
    competition_name = str(first.get("competition", {}).get("name") or page_title)
    season = str(first.get("season") or "")
    team_views = build_team_views(matches)

    sections = "\n\n".join(render_team_table(team) for team in team_views)
    safe_title = html.escape(page_title)
    safe_competition = html.escape(competition_name)
    safe_season = html.escape(season)

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="{safe_competition} player statistics">
  <title>{safe_title}</title>
  <link rel="stylesheet" href="assets/css/cricket-T20.css">
</head>
<body>
  <main class="competition-page" data-sport="cricket" data-game-type="T20"
        data-season="{safe_season}">
    <header class="competition-header">
      <h1>{safe_competition}</h1>
      <p class="season-label">{safe_season}</p>
    </header>

    <div class="competition-controls" aria-label="Statistics display controls">
      <!-- Stat, history and threshold controls will be added with the UI layer. -->
    </div>

    <div class="team-tables">
{sections}
    </div>
  </main>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate static Cricket-T20 HTML from canonical match JSON."
    )
    parser.add_argument(
        "--input-dir", type=Path, default=DEFAULT_INPUT,
        help="Directory containing canonical_match.json files (searched recursively).",
    )
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT,
        help="Destination HTML file.",
    )
    parser.add_argument(
        "--season", help="Include only this four-digit season (for example 2026).",
    )
    parser.add_argument(
        "--title", default="Over Under Ledger",
        help="HTML document title.",
    )
    args = parser.parse_args()

    try:
        matches = load_matches(args.input_dir, args.season)
        page = render_html(matches, args.title)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(page, encoding="utf-8")
        team_count = len(build_team_views(matches))
        print(
            f"Content generation complete: {len(matches)} match(es), "
            f"{team_count} team table(s) -> {args.output}"
        )
        return 0
    except (ContentGenerationError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
