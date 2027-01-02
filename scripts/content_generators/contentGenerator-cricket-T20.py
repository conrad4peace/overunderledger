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
import math
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = REPOSITORY_ROOT / "data/published/BBL/2026_27"
DEFAULT_OUTPUT = REPOSITORY_ROOT / "bbl-2026-27.html"
DEFAULT_TIMEZONE = "Australia/Melbourne"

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
    """Build one team table per team, with the complete competition match history."""
    teams: dict[str, dict[str, Any]] = {}

    for match_data in matches:
        match = match_data["match"]
        match_id = str(match["match_id"])
        for team_data in match_data["team_stats"]:
            team_id = str(team_data.get("team_id") or "").strip()
            team_name = str(team_data.get("team_name") or "").strip()
            if not team_id or not team_name:
                raise ContentGenerationError(
                    f"Match {match_id}: team is missing team_id or team_name"
                )

            team = teams.setdefault(team_id, {
                "team_id": team_id,
                "team_name": team_name,
                "players": {},
            })
            if team["team_name"] != team_name:
                raise ContentGenerationError(
                    f"Team ID {team_id} has inconsistent names: "
                    f"{team['team_name']!r} and {team_name!r}"
                )

            for player in team_data.get("players", []):
                key = player_key(player)
                if key == "name:":
                    raise ContentGenerationError(
                        f"Match {match_id}: player is missing player_name"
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
                existing["match_stats"][match_id] = player.get("stats", {})

    result = list(teams.values())
    for team in result:
        # Every team gets the same complete match timeline. Players who did
        # not appear in a match receive blank cells for that match.
        team["matches"] = matches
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


def format_match_date(match: dict[str, Any], timezone_name: str) -> str:
    """Return the match date as DD/MM/YYYY in the competition's local timezone."""
    for key in ("local_date", "match_date", "date"):
        value = match.get(key)
        if isinstance(value, str) and value.strip():
            candidate = value.strip()[:10]
            try:
                return datetime.fromisoformat(candidate).strftime("%d/%m/%Y")
            except ValueError:
                pass

    start_time = match.get("start_time_utc")
    if not isinstance(start_time, str) or not start_time.strip():
        raise ContentGenerationError(
            f"Match {match.get('match_id', '?')}: start_time_utc is required"
        )
    try:
        instant = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        return instant.astimezone(ZoneInfo(timezone_name)).strftime("%d/%m/%Y")
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ContentGenerationError(
            f"Could not determine local match date for {match.get('match_id', '?')}: {exc}"
        ) from exc


def render_stat_cell(stats: dict[str, Any], stat_key: str) -> str:
    value = stats.get(stat_key)
    if value is None or value == "":
        display, value_attribute, state = "", "", "missing"
    elif isinstance(value, str) and value.upper() in {"DNB", "DNP"}:
        display = value.upper()
        value_attribute = f' data-value="{display}"'
        state = display.lower()
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        display = str(value)
        value_attribute = f' data-value="{html.escape(display, quote=True)}"'
        state = "numeric"
    elif isinstance(value, str):
        try:
            numeric = float(value)
        except ValueError as exc:
            raise ContentGenerationError(
                f"Unsupported canonical value for {stat_key}: {value!r}"
            ) from exc
        if not math.isfinite(numeric):
            raise ContentGenerationError(
                f"Non-finite canonical value for {stat_key}: {value!r}"
            )
        display = value
        value_attribute = f' data-value="{html.escape(display, quote=True)}"'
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


def render_team_table(team: dict[str, Any], timezone_name: str) -> str:
    team_name = html.escape(team["team_name"])
    team_id = html.escape(team["team_id"], quote=True)
    output = [
        f'<section class="team-section" data-team-id="{team_id}">',
        f'  <h2 class="team-heading">{team_name} Ledger</h2>',
        '  <div class="table-scroll">',
        '    <table class="match-stat-table">',
        '      <thead>',
        '        <tr class="match-heading-row">',
        '          <th class="player-heading" rowspan="2" scope="col">Player</th>',
        '          <th class="percentage-group-heading" colspan="6" scope="colgroup">% Above Line</th>',
    ]

    for match_data in team["matches"]:
        match = match_data["match"]
        match_id = html.escape(str(match["match_id"]), quote=True)
        timestamp = html.escape(str(match["start_time_utc"]), quote=True)
        date_label = format_match_date(match, timezone_name)
        venue = match.get("venue") or {}
        venue_name = venue.get("name", "") if isinstance(venue, dict) else str(venue)
        match_name = match.get("match_name") or match.get("name") or ""
        title = html.escape(
            f"{match_name or venue_name} | {match_id}".strip(" |"),
            quote=True,
        )
        output.append(
            f'          <th class="match-heading" colspan="{len(PLAYER_STATS)}" '
            f'data-match-id="{match_id}" data-match-start-utc="{timestamp}" '
            f'title="{title}" scope="colgroup">'
            f'<time datetime="{timestamp}">{date_label}</time></th>'
        )

    output.append("        </tr>")
    output.append('        <tr class="stat-heading-row">')
    for stat_key, stat_label in PLAYER_STATS:
        output.append(
            f'          <th class="percentage-heading percentage-{stat_key}" '
            f'data-stat="{stat_key}" scope="col">{stat_label}</th>'
        )
    for _match_data in team["matches"]:
        for stat_key, stat_label in PLAYER_STATS:
            output.append(
                f'          <th class="stat-heading stat-{stat_key}" '
                f'data-stat="{stat_key}" scope="col">{stat_label}</th>'
            )
    output.append("        </tr>")
    output.extend(["      </thead>", "      <tbody>"])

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
        for stat_key, _stat_label in PLAYER_STATS:
            output.append(
                f'          <td class="percentage-cell percentage-{stat_key}" '
                f'data-percent-for="{stat_key}" data-stat="{stat_key}">'
                '<span class="percentage-value">—</span></td>'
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



def render_html(
    matches: list[dict[str, Any]],
    page_title: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> str:
    first = matches[0]
    competition_name = str(first.get("competition", {}).get("name") or "Big Bash League")
    season = str(first.get("season") or "")
    team_views = build_team_views(matches)

    sections = "\n\n".join(
        render_team_table(team, timezone_name) for team in team_views
    )
    team_buttons = "\n".join(
        f'              <button type="button" class="team-select-button" '
        f'data-team-id="{html.escape(team["team_id"], quote=True)}" '
        f'aria-pressed="true"><span class="team-check" aria-hidden="true">✓</span>'
        f'{html.escape(team["team_name"])}</button>'
        for team in team_views
    )
    safe_title = html.escape(page_title)
    safe_competition = html.escape(competition_name)
    safe_season = html.escape(season)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta name="description" content="{safe_competition} player statistics"/>
<title>{safe_title}</title>
<link href="assets/css/cricket-T20.css" rel="stylesheet"/>
</head>
<body>
<main class="competition-page" data-game-type="T20" data-season="{safe_season}" data-sport="cricket">
<header class="competition-header">
  <h1>{safe_competition}</h1>
  <p class="season-label">{safe_season}</p>
</header>
<section class="competition-controls threshold-control-panel" aria-label="Over/Under and player prop controls">
  <form class="threshold-form" id="threshold-form">
    <div class="control-main-row">
      <div class="threshold-input-group">
        <label for="threshold-value">Over/Under line:</label>
        <input id="threshold-value" name="threshold" type="number" step="any" inputmode="decimal" required aria-describedby="threshold-help"/>
      </div>
      <div class="control-divider" aria-hidden="true"></div>
      <fieldset class="prop-selection-group batting-props">
        <legend>Batting Props</legend>
        <div class="prop-options">
          <label><input class="prop-toggle" data-prop="runs" type="checkbox" checked/>Runs</label>
          <label><input class="prop-toggle" data-prop="balls" type="checkbox" checked/>Balls</label>
          <label><input class="prop-toggle" data-prop="fours" type="checkbox" checked/>Fours</label>
          <label><input class="prop-toggle" data-prop="sixes" type="checkbox" checked/>Sixes</label>
        </div>
      </fieldset>
      <div class="control-divider" aria-hidden="true"></div>
      <fieldset class="prop-selection-group bowling-props">
        <legend>Bowling Props</legend>
        <div class="prop-options">
          <label><input class="prop-toggle" data-prop="wickets" type="checkbox" checked/>Wickets</label>
          <label><input class="prop-toggle" data-prop="overs" type="checkbox" checked/>Overs</label>
        </div>
      </fieldset>
      <div class="control-divider" aria-hidden="true"></div>
      <fieldset class="team-selection-group">
        <legend>Teams</legend>
        <div class="team-options" aria-label="Select teams to display">
{team_buttons}
        </div>
      </fieldset>
    </div>
    <p class="threshold-help" id="threshold-help">Numbers at or above the line are Over; numbers below it are Under. DNB, DNP and empty cells are excluded.</p>
    <div class="apply-action-row">
      <button class="apply-configurations-button" type="submit">Apply configurations</button>
    </div>
  </form>
</section>
<div class="status-indicator-row">
  <div class="threshold-result-panel" role="status" aria-live="polite">
    <p class="threshold-status" id="threshold-status"></p>
  </div>
  <div class="indicator-row" aria-label="Visual indicator settings">
    <label class="indicator-toggle" for="colour-indicators">
      <input id="colour-indicators" type="checkbox" role="switch" checked aria-describedby="indicator-help"/>
      <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
      <span class="indicator-toggle-label">Colour indicators</span>
    </label>
    <span class="indicator-help" id="indicator-help">Turn off to show O (Over) and U (Under) text markers.</span>
  </div>
</div>
<div class="team-tables">
{sections}
</div>
</main>
<script src="assets/js/cricket-T20.js" defer></script>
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
    parser.add_argument(
        "--timezone", default=DEFAULT_TIMEZONE,
        help="IANA timezone used to display match dates (default: Australia/Melbourne).",
    )
    args = parser.parse_args()

    try:
        matches = load_matches(args.input_dir, args.season)
        page = render_html(matches, args.title, args.timezone)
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
