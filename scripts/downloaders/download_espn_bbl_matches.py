#!/usr/bin/env python3
"""
Download Men's BBL match scorecards from ESPNcricinfo.

Reads the fixture, processes completed matches not already marked as downloaded,
updates downloads.espncricinfo, and writes presentation-ready JSON to
 data/published/BBL/2026_27/.

Run from the repository root:
    python3 scripts/downloaders/download_espn_bbl_matches.py

Options include --match-id, --refresh-successful, --include-incomplete,
--include-core-events, and --dry-run. Raw Core API event files are optional
local diagnostics and are not used to create published scorecard data.

Dependencies: pip install -r requirements.txt, then playwright install webkit.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = REPOSITORY_ROOT / "data/fixtures/BBL/2026-2027_bbl_fixtures.json"
DEFAULT_PUBLISHED = REPOSITORY_ROOT / "data/published/BBL/2026_27"
DEFAULT_WORKING = REPOSITORY_ROOT / "data/working/unverified/BBL/2026_27/espncricinfo"
CORE_API_BASE = "http://core.espnuk.org/v2/sports/cricket"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Fixture not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid fixture JSON at line {exc.lineno}: {exc.msg}") from exc
    if not isinstance(value, dict) or not isinstance(value.get("matches"), list):
        raise RuntimeError("Fixture must be an object containing a 'matches' array.")
    return value


def write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def safe_match_id(match: dict[str, Any]) -> str:
    value = str(match.get("match_id", "")).strip()
    if not value.isdigit():
        raise ValueError(f"Invalid fixture match_id: {value!r}")
    return value


def value_from(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in row and row[key] is not None:
            return row[key]
    return None


def normalise_batting(match: Any) -> list[dict[str, Any]]:
    innings_list = getattr(match, "batting_scorecard", None)
    if innings_list is None:
        raise RuntimeError("ESPN package returned no batting_scorecard property.")
    result = []
    for innings_no, innings in enumerate(innings_list, start=1):
        for player in innings:
            if not isinstance(player, dict):
                continue
            name = value_from(player, "name", "player_name")
            if not name:
                raise RuntimeError(f"Batting row in innings {innings_no} has no player name.")
            result.append({
                "innings": innings_no,
                "player_id": value_from(player, "player_id", "id", "pid"),
                "player": str(name),
                "runs": player.get("runs"),
                "balls": value_from(player, "balls", "balls_faced"),
                "fours": value_from(player, "fours", "4s"),
                "sixes": value_from(player, "sixes", "6s"),
                "dismissal": value_from(player, "dismissal", "how_out"),
                "batted": player.get("batted", True),
                "is_out": player.get("is_out"),
            })
    return result


def format_overs(value: Any) -> str | None:
    """Retain cricket notation (e.g. 3.2 means three overs and two balls)."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    whole = int(number)
    balls = int(round((number - whole) * 10))
    return f"{whole}.{balls}" if 0 <= balls <= 5 else str(value)


def normalise_bowling(match: Any) -> list[dict[str, Any]]:
    innings_list = getattr(match, "bowling_scorecard", None)
    if innings_list is None:
        raise RuntimeError("ESPN package returned no bowling_scorecard property.")
    result = []
    for innings_no, innings in enumerate(innings_list, start=1):
        for player in innings:
            if not isinstance(player, dict):
                continue
            name = value_from(player, "name", "player_name")
            if not name:
                raise RuntimeError(f"Bowling row in innings {innings_no} has no player name.")
            overs = value_from(player, "overs", "over")
            result.append({
                "innings": innings_no,
                "player_id": value_from(player, "player_id", "id", "pid"),
                "player": str(name),
                "overs": overs,
                "overs_display": format_overs(overs),
                "maidens": value_from(player, "maidens", "maidens_overs"),
                "runs_conceded": value_from(player, "runs", "conceded", "runs_conceded"),
                "wickets": player.get("wickets"),
            })
    return result


def request_json(session: requests.Session, url: str, params: dict[str, Any] | None,
                 timeout: int, retries: int) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = session.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise RuntimeError(f"Expected JSON object from {url}.")
            return data
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(min(2 ** attempt, 8))
    raise RuntimeError(f"Request failed after {retries + 1} attempt(s): {url}: {last_error}")


def fetch_core_events(match_id: str, series_id: str, session: requests.Session,
                      timeout: int, retries: int) -> list[dict[str, Any]]:
    """Fetch the diagnostic Core API feed; this data is not used as scorecard data."""
    endpoint = f"{CORE_API_BASE}/leagues/{series_id}/events/{match_id}/competitions/{match_id}/details"
    refs = []
    page = 1
    while True:
        response = request_json(session, endpoint, {"page_size": 25, "page": page}, timeout, retries)
        items = response.get("items")
        if not isinstance(items, list):
            raise RuntimeError(f"Unexpected Core API page response for match {match_id}.")
        refs.extend(items)
        if page >= int(response.get("pageCount") or 1):
            break
        page += 1
    events = []
    for item in refs:
        ref = item.get("$ref") if isinstance(item, dict) else None
        if ref:
            events.append(request_json(session, ref, None, timeout, retries))
    if refs and not events:
        raise RuntimeError(f"Core API returned no event records for match {match_id}.")
    return sorted(events, key=lambda event: int(event.get("sequence") or -1))


def build_published_record(fixture_match: dict[str, Any], match: Any,
                           batting: list[dict[str, Any]],
                           bowling: list[dict[str, Any]]) -> dict[str, Any]:
    team_1 = getattr(match, "team_1", {}) or {}
    team_2 = getattr(match, "team_2", {}) or {}
    fallbacks = fixture_match.get("teams", ["", ""])
    teams = [
        (team_1.get("team_long_name") if isinstance(team_1, dict) else None) or (fallbacks[0] if len(fallbacks) > 0 else ""),
        (team_2.get("team_long_name") if isinstance(team_2, dict) else None) or (fallbacks[1] if len(fallbacks) > 1 else ""),
    ]
    innings_rows = []
    for index, innings in enumerate(getattr(match, "innings", []) or [], start=1):
        innings_rows.append({
            "innings": index,
            "batting_team_id": innings.get("batting_team_id"),
            "runs": innings.get("runs"),
            "wickets": innings.get("wickets"),
            "overs": innings.get("overs"),
            "fours": innings.get("fours"),
            "sixes": innings.get("sixes"),
        })
    return {
        "competition": "BBL", "season": "2026/27",
        "match_id": safe_match_id(fixture_match),
        "match_date_utc": fixture_match.get("match_date_utc"),
        "start_time_utc": fixture_match.get("start_time_utc"),
        "match_name": fixture_match.get("match_name"),
        "match_status": getattr(match, "status", None) or fixture_match.get("match_status"),
        "result": getattr(match, "result", None),
        "teams": teams,
        "venue": getattr(match, "ground_name", None) or fixture_match.get("venue"),
        "city": getattr(match, "town_name", None) or fixture_match.get("city"),
        "source": "espncricinfo", "retrieved_at_utc": utc_now(),
        "batting": batting, "bowling": bowling, "innings": innings_rows,
    }


def process_match(fixture_match: dict[str, Any], series_id: str, working_dir: Path,
                  session: requests.Session, timeout: int, retries: int,
                  include_core_events: bool) -> dict[str, Any]:
    match_id = safe_match_id(fixture_match)
    try:
        from espncricinfo.match import Match
        match = Match(int(match_id), int(series_id))
        batting = normalise_batting(match)
        bowling = normalise_bowling(match)
        if not batting or not any(row.get("runs") is not None for row in batting):
            raise RuntimeError("Batting scorecard is empty or has no run figures.")
        if not bowling or not any(row.get("wickets") is not None for row in bowling):
            raise RuntimeError("Bowling scorecard is empty or has no wicket figures.")
        record = build_published_record(fixture_match, match, batting, bowling)
        if include_core_events:
            try:
                events = fetch_core_events(match_id, series_id, session, timeout, retries)
                write_json(working_dir / f"espn_match_{match_id}_events.json", {
                    "match_id": match_id, "retrieved_at_utc": utc_now(), "events": events,
                })
                record["core_event_count"] = len(events)
            except Exception as exc:
                print(f"  WARNING: optional Core API diagnostic failed: {exc}", file=sys.stderr)
        return {"ok": True, "record": record}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def build_season_files(published_dir: Path, fixture: dict[str, Any]) -> None:
    """Create website manifest and combined season JSON from successful match files."""
    manifest, match_records = [], []
    for item in fixture.get("matches", []):
        if not isinstance(item, dict) or (item.get("downloads") or {}).get("espncricinfo") is not True:
            continue
        match_id = safe_match_id(item)
        path = published_dir / f"match_{match_id}.json"
        if not path.is_file():
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"WARNING: cannot include {path.name}: {exc}", file=sys.stderr)
            continue
        match_records.append(record)
        manifest.append({
            "match_id": match_id, "match_date_utc": item.get("match_date_utc"),
            "start_time_utc": item.get("start_time_utc"), "match_name": item.get("match_name"),
            "teams": item.get("teams", []), "match_url": item.get("match_url"),
            "data_file": path.name,
        })
    key = lambda row: (row.get("match_date_utc") or "", row["match_id"])
    manifest.sort(key=key)
    match_records.sort(key=key)
    write_json(published_dir / "season_index.json", {
        "competition": "BBL", "season": "2026/27", "source": "espncricinfo",
        "updated_at_utc": utc_now(), "match_count": len(manifest), "matches": manifest,
    })
    write_json(published_dir / "season_data.json", {
        "competition": "BBL", "season": "2026/27", "source": "espncricinfo",
        "updated_at_utc": utc_now(), "match_count": len(match_records), "matches": match_records,
    })


def main() -> int:
    parser = argparse.ArgumentParser(description="Download Men's BBL scorecards from ESPNcricinfo.")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--published-dir", type=Path, default=DEFAULT_PUBLISHED)
    parser.add_argument("--working-dir", type=Path, default=DEFAULT_WORKING)
    parser.add_argument("--match-id", help="Process only this match ID.")
    parser.add_argument("--refresh-successful", action="store_true", help="Redownload matches already marked true.")
    parser.add_argument("--include-incomplete", action="store_true", help="Attempt matches not marked RESULT.")
    parser.add_argument("--include-core-events", action="store_true", help="Save raw Core API events locally for diagnostics.")
    parser.add_argument("--dry-run", action="store_true", help="Do not write files or change fixture flags.")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()
    if args.timeout <= 0 or args.retries < 0 or args.delay < 0:
        parser.error("--timeout must be positive; --retries and --delay cannot be negative.")

    try:
        fixture = read_json(args.fixture)
        series_id = str(fixture.get("series_id") or "").strip()
        if not series_id.isdigit():
            raise RuntimeError("Fixture series_id must be numeric.")
        matches = fixture["matches"]
        selected = []
        known_ids = set()
        for item in matches:
            if not isinstance(item, dict):
                continue
            match_id = safe_match_id(item)
            known_ids.add(match_id)
            if args.match_id and match_id != args.match_id:
                continue
            if str(item.get("match_status") or "").upper() != "RESULT" and not args.include_incomplete:
                continue
            if (item.get("downloads") or {}).get("espncricinfo") is True and not args.refresh_successful:
                continue
            selected.append(item)  # false is both initial/unattempted and retryable failure
        if args.match_id and args.match_id not in known_ids:
            raise RuntimeError(f"Match ID {args.match_id} was not found in the fixture.")

        print(f"Fixture matches: {len(matches)} | selected for download: {len(selected)}")
        if not selected:
            print("No eligible matches require downloading.")
            if not args.dry_run:
                build_season_files(args.published_dir, fixture)
            return 0

        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-AU,en;q=0.9"})
        args.published_dir.mkdir(parents=True, exist_ok=True)
        if args.include_core_events:
            args.working_dir.mkdir(parents=True, exist_ok=True)
        successes = failures = 0
        for number, item in enumerate(selected, start=1):
            match_id = safe_match_id(item)
            print(f"[{number}/{len(selected)}] {match_id}: {item.get('match_name', '')}")
            outcome = process_match(item, series_id, args.working_dir, session,
                                    args.timeout, args.retries, args.include_core_events and not args.dry_run)
            if outcome["ok"]:
                record = outcome["record"]
                if not args.dry_run:
                    write_json(args.published_dir / f"match_{match_id}.json", record)
                    item.setdefault("downloads", {})["espncricinfo"] = True
                    item["match_status"] = record.get("match_status") or item.get("match_status")
                successes += 1
                print(f"  SUCCESS: {len(record['batting'])} batting rows, {len(record['bowling'])} bowling rows")
            else:
                if not args.dry_run:
                    item.setdefault("downloads", {})["espncricinfo"] = False
                failures += 1
                print(f"  FAILED: {outcome['error']}", file=sys.stderr)
            if number < len(selected) and args.delay:
                time.sleep(args.delay)

        if not args.dry_run:
            write_json(args.fixture, fixture)
            build_season_files(args.published_dir, fixture)
        print(f"\nSummary: {successes} successful, {failures} failed, {len(matches)-len(selected)} skipped")
        if args.dry_run:
            print("DRY RUN: no files or fixture flags were changed.")
        return 0 if failures == 0 else 1
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
