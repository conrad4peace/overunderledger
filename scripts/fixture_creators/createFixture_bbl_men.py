#!/usr/bin/env python3
"""
=======================================================================
createFixture_bbl_men.py: Create the Men's BBL Game Schedule Fixture.
=======================================================================
Scrape and extract men's Big Bash League fixtures from ESPNcricinfo.

The fixture records track downloads independently for each source and maintain
a match-level verification outcome for the competition verifier.

Dependencies:
    python3 -m pip install requests beautifulsoup4

Examples:
    python3 createFixture_bbl_men
    python3 createFixture_bbl_men --input-html espn-bbl-fixtures.html
    python3 createFixture_bbl_men --output my_bbl_fixtures.json

The --input-html option accepts a normal HTML file or Chrome's saved
"View Page Source" HTML file.

-----------------------------------------------------------------------
Revision History
-----------------------------------------------------------------------
Date          Version  Change log
30-Dec-2026   1.0      Initial Release.

=======================================================================
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup


DEFAULT_URL = (
    "https://www.cricinfo.com/series/"
    "big-bash-league-2026-27-1545470/"
    "match-schedule-fixtures-and-results"
)

# ESPN's match URL contains the full team slugs. This mapping converts
# those known BBL team slugs into the display names used by the site.
BBL_TEAMS = {
    "adelaide-strikers": "Adelaide Strikers",
    "brisbane-heat": "Brisbane Heat",
    "hobart-hurricanes": "Hobart Hurricanes",
    "melbourne-renegades": "Melbourne Renegades",
    "melbourne-stars": "Melbourne Stars",
    "perth-scorchers": "Perth Scorchers",
    "sydney-sixers": "Sydney Sixers",
    "sydney-thunder": "Sydney Thunder",
}

MATCH_ID_RE = re.compile(r"-(\d+)(?:/live-cricket-score)?/?$")
MATCH_SUFFIX_RE = re.compile(
    r"-\d+(?:st|nd|rd|th)-match-\d+$", re.IGNORECASE
)


def get_page(url: str, timeout: int = 30) -> str:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-AU,en;q=0.9",
    }
    response = requests.get(url, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.text


def normalise_saved_view_source(html: str) -> str:
    """Unwrap Chrome's saved View Page Source document, if applicable."""
    if 'class="line-content"' not in html:
        return html

    wrapper = BeautifulSoup(html, "html.parser")
    rows = wrapper.select("td.line-content")
    if rows:
        return "\n".join(row.get_text() for row in rows)
    return html


def find_broadcast_events(value):
    """Yield BroadcastEvent dictionaries from JSON-LD objects/graphs."""
    if isinstance(value, dict):
        if value.get("@type") == "BroadcastEvent":
            yield value
        for child in value.values():
            yield from find_broadcast_events(child)
    elif isinstance(value, list):
        for child in value:
            yield from find_broadcast_events(child)


def teams_from_match_url(match_url: str) -> list[str]:
    path_parts = [part for part in urlparse(match_url).path.split("/") if part]
    path = path_parts[-2] if len(path_parts) >= 2 else (path_parts[-1] if path_parts else "")
    path = MATCH_SUFFIX_RE.sub("", path)
    path = re.sub(r"-\d+$", "", path)
    path = re.sub(r"-(?:final|qualifier|knockout|challenger)$", "", path, flags=re.IGNORECASE)

    parts = path.split("-vs-")
    if len(parts) != 2:
        return []

    return [BBL_TEAMS.get(part, "TBA" if part.lower() == "tba" else part.replace("-", " ").title()) for part in parts]


def parse_event(event: dict, page_url: str) -> dict | None:
    sport_event = event.get("broadcastOfEvent") or {}
    match_url = sport_event.get("url") or event.get("url")
    if not match_url:
        return None

    match_url = urljoin(page_url, match_url)
    match_id_match = MATCH_ID_RE.search(match_url)
    if not match_id_match:
        return None

    match_id = match_id_match.group(1)
    start_date = sport_event.get("startDate") or event.get("startDate")
    if not start_date:
        return None

    try:
        parsed_date = datetime.fromisoformat(start_date.replace("Z", "+00:00"))
        # ESPN timestamps may include a non-UTC offset. Normalise them so
        # every *_utc field is genuinely UTC, regardless of source format.
        if parsed_date.tzinfo is None:
            return None  # Do not guess the timezone of a naive timestamp.
        parsed_date_utc = parsed_date.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None

    teams = teams_from_match_url(match_url)
    if len(teams) != 2:
        competitors = sport_event.get("competitor") or []
        teams = [x.get("name", "") for x in competitors if isinstance(x, dict)]

    location = sport_event.get("location") or {}
    address = location.get("address") or {}
    venue = address.get("addressLocality", "")
    city = location.get("name", "")

    # ESPN's addressLocality contains the ground name and city/country.
    # Keep the original supplied value as well as the city to avoid
    # losing information or guessing a corrected venue.
    venue_name = venue.split(",")[0].strip() if venue else ""

    return {
        "match_id": match_id,
        "match_date_utc": parsed_date_utc.date().isoformat(),
        "start_time_utc": parsed_date_utc.isoformat().replace("+00:00", "Z"),
        "downloads": {
            "espncricinfo": False,
            "cricsheet": False,
        },
        "verification_outcome": "notrun",
        "teams": teams,
        "venue": venue_name,
        "venue_location": venue,
        "city": city,
        "match_name": sport_event.get("name") or event.get("name", ""),
        "match_status": replace_placeholder(sport_event.get("eventStatus")),
        "match_url": match_url,
        "source": "espncricinfo",
    }


def extract_matches(html: str, page_url: str) -> list[dict]:
    html = normalise_saved_view_source(html)
    soup = BeautifulSoup(html, "html.parser")
    matches_by_id: dict[str, dict] = {}

    for script_tag in soup.find_all("script", type="application/ld+json"):
        raw_json = script_tag.string or script_tag.get_text()
        if not raw_json:
            continue
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError:
            continue

        for event in find_broadcast_events(data):
            match = parse_event(event, page_url)
            if match:
                matches_by_id[match["match_id"]] = match

    return sorted(
        matches_by_id.values(),
        key=lambda m: (m["start_time_utc"], m["match_id"]),
    )


def replace_placeholder(value_to_check: str | None) -> str | None:
    if value_to_check is None:
        return None

    cleaned_value = value_to_check.strip()

    if cleaned_value.startswith("{{") and cleaned_value.endswith("}}"):
        return None

    return value_to_check


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract BBL fixtures from ESPNcricinfo JSON-LD."
    )
    parser.add_argument("--url", default=DEFAULT_URL, help="ESPN fixtures page URL")
    parser.add_argument(
        "--input-html",
        help="Parse a previously saved HTML page instead of downloading it",
    )
    parser.add_argument(
        "--output",
        default="bbl_men_2026_27_fixtures.json",
        help="Output JSON filename",
    )
    args = parser.parse_args()

    try:
        if args.input_html:
            html = Path(args.input_html).read_text(encoding="utf-8", errors="replace")
        else:
            print(f"Downloading: {args.url}")
            html = get_page(args.url)

        matches = extract_matches(html, args.url)
        if not matches:
            print(
                "ERROR: No BBL match records were found in the JSON-LD data.",
                file=sys.stderr,
            )
            return 1

        output = {
            "series": "Big Bash League 2026/27",
            "series_id": "1545470",
            "source": "espncricinfo",
            "source_url": args.url,
            "retrieved_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "match_count": len(matches),
            "matches": matches,
        }

        output_path = Path(args.output)
        output_path.write_text(
            json.dumps(output, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        print(f"Extracted {len(matches)} matches.")
        print(f"Saved: {output_path.resolve()}")

        incomplete = [
            m for m in matches
            if not m["match_date_utc"] or len(m["teams"]) != 2 or not m["venue"]
        ]
        if incomplete:
            print(f"WARNING: {len(incomplete)} matches have incomplete fields:")
            for match in incomplete:
                print(f"  {match['match_id']}: {match}")

        print("\nFirst three matches:")
        for match in matches[:3]:
            print(
                f"  {match['match_id']} | {match['match_date_utc']} | "
                f"{' vs '.join(match['teams'])} | {match['venue']}"
            )

        return 0

    except requests.RequestException as exc:
        print(f"ERROR downloading ESPN page: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"ERROR reading/writing file: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
