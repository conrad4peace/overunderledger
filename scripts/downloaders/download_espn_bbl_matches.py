#!/usr/bin/env python3
"""Download raw ESPN Core API data for BBL matches whose scheduled start has passed.

The fixture is the source of truth for match IDs, scheduled start times and
per-provider download flags. Match status is deliberately ignored. Matches
whose start_time_utc is in the past (or present) and whose ESPN download flag
is not true are selected. Raw ESPN responses are preserved under
data/working/unverified; this script does not extract a canonical scorecard
or publish website data.

Run from the repository root:
    python3 scripts/downloaders/download_espn_bbl_matches.py

Dependencies: requests (already listed in requirements.txt).
"""
from __future__ import annotations

import os
import argparse
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = REPOSITORY_ROOT / "data/fixtures/BBL/2026-2027_bbl_fixtures.json"
DEFAULT_WORKING = REPOSITORY_ROOT / "data/working/unverified/BBL/2026_27"
CORE_ROOT = "http://core.espnuk.org"
SITE_ROOT = "https://site.api.espn.com"
USER_AGENT = "Mozilla/5.0 (compatible; OverUnderLedger/1.0; +https://github.com/conrad4peace/overunderledger)"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
ALLOWED_CORE_HOSTS = {"core.espnuk.org", "core.espn.com"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Fixture not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid fixture JSON at line {exc.lineno}: {exc.msg}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("matches"), list):
        raise RuntimeError("Fixture must be an object containing a 'matches' array.")
    return data


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def safe_match_id(match: dict[str, Any]) -> str:
    match_id = str(match.get("match_id", "")).strip()
    if not match_id.isdigit():
        raise ValueError(f"Invalid fixture match_id: {match_id!r}")
    return match_id


def request_json(session: requests.Session, url: str, params: dict[str, Any] | None,
                 timeout: int, retries: int, delay: float) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = session.get(url, params=params, timeout=timeout)
            if response.status_code in RETRYABLE_STATUS:
                retry_after = response.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else min(2 ** attempt, 16)
                if attempt < retries:
                    time.sleep(max(delay, wait))
                    continue
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise RuntimeError(f"Expected a JSON object from {url}")
            return payload
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(max(delay, min(2 ** attempt, 16)))
    raise RuntimeError(f"Request failed after {retries + 1} attempt(s): {url}: {last_error}")


def validate_core_ref(ref: str) -> None:
    parsed = urlparse(ref)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in ALLOWED_CORE_HOSTS:
        raise RuntimeError(f"Unexpected ESPN Core API reference host: {ref}")


def analyse_core_refs(entries: list[tuple[str, int, int]]) -> tuple[list[str], list[dict[str, Any]]]:
    """Return first-seen unique refs and an audit of repeated collection entries."""
    unique_refs: list[str] = []
    occurrences: dict[str, list[dict[str, int]]] = {}
    seen: set[str] = set()
    for ref, page, item_index in entries:
        occurrences.setdefault(ref, []).append({"page": page, "item_index": item_index})
        if ref not in seen:
            seen.add(ref)
            unique_refs.append(ref)
    duplicates = [{"ref": ref, "occurrences": places} for ref, places in occurrences.items() if len(places) > 1]
    return unique_refs, duplicates

def fetch_match(match_id: str, series_id: str, session: requests.Session,
                staging_dir: Path, timeout: int, retries: int, delay: float) -> dict[str, Any]:
    """Fetch every Core detail record and save untouched provider payloads."""
    endpoint = (f"{CORE_ROOT}/v2/sports/cricket/leagues/{series_id}/events/{match_id}"
                f"/competitions/{match_id}/details")
    ref_entries: list[tuple[str, int, int]] = []
    pages: list[dict[str, Any]] = []
    page = 1
    while True:
        payload = request_json(session, endpoint, {"page_size": 25, "page": page}, timeout, retries, delay)
        items = payload.get("items")
        if not isinstance(items, list):
            raise RuntimeError(f"Unexpected Core collection response on page {page} for {match_id}")
        pages.append(payload)
        for item_index, item in enumerate(items, start=1):
            ref = item.get("$ref") if isinstance(item, dict) else None
            if not isinstance(ref, str):
                raise RuntimeError(f"Missing $ref in Core collection page {page} for {match_id}")
            validate_core_ref(ref)
            ref_entries.append((ref, page, item_index))
        page_count = int(payload.get("pageCount") or 1)
        print(f"  Core page {page}/{page_count}: {len(items)} references")
        if page >= page_count:
            break
        page += 1

    if not ref_entries:
        raise RuntimeError(f"ESPN Core API returned no detail references for match {match_id}")
    expected_count = pages[0].get("count")
    if expected_count is not None and int(expected_count) != len(ref_entries):
        raise RuntimeError(f"Core collection count mismatch for {match_id}: expected {expected_count}, found {len(ref_entries)} references")

    unique_refs, duplicate_refs = analyse_core_refs(ref_entries)
    if duplicate_refs:
        print(f"  WARNING: {len(ref_entries) - len(unique_refs)} repeated Core reference entr(y/ies); fetching unique refs once.", file=sys.stderr)
        for duplicate in duplicate_refs:
            print(f"    Duplicate {duplicate['ref']}: {duplicate['occurrences']}", file=sys.stderr)

    records: list[dict[str, Any]] = []
    for index, ref in enumerate(unique_refs, start=1):
        record = request_json(session, ref, None, timeout, retries, delay)
        if not isinstance(record.get("id"), (str, int)):
            raise RuntimeError(f"Core detail record {index} has no usable id for match {match_id}")
        records.append(record)
        if index % 25 == 0 or index == len(unique_refs):
            print(f"  Core detail records: {index}/{len(unique_refs)}")
        if delay and index < len(unique_refs):
            time.sleep(delay)

    record_ids = [str(record["id"]) for record in records]
    if len(set(record_ids)) != len(record_ids):
        raise RuntimeError(f"ESPN Core API returned duplicate detail record IDs for match {match_id}")

    # Preserve the original JSON payloads; the aggregate is convenient for extractors.
    pages_dir = staging_dir / "core_collection_pages"
    records_dir = staging_dir / "core_records"
    pages_dir.mkdir(parents=True, exist_ok=True)
    records_dir.mkdir(parents=True, exist_ok=True)
    for index, payload in enumerate(pages, start=1):
        atomic_write_json(pages_dir / f"page_{index:02d}.json", payload)
    for record in records:
        atomic_write_json(records_dir / f"detail_{record['id']}.json", record)

    ordered_records = sorted(records, key=lambda row: (int(row.get("sequence") or -1), str(row.get("id"))))
    atomic_write_json(staging_dir / "espn_core_events.json", {
        "match_id": match_id,
        "series_id": series_id,
        "retrieved_at_utc": utc_now(),
        "collection": {
            "count": pages[0].get("count"),
            "page_size": pages[0].get("pageSize"),
            "page_count": pages[0].get("pageCount"),
        },
        "retrieved_record_count": len(ordered_records),
        "events": ordered_records,
    })

    # Site summary is useful supplementary raw context. Core detail completeness
    # determines the provider flag; a summary outage must not discard valid events.
    summary_url = f"{SITE_ROOT}/apis/site/v2/sports/cricket/{series_id}/summary"
    try:
        summary = request_json(session, summary_url, {"event": match_id}, timeout, retries, delay)
        atomic_write_json(staging_dir / "espn_site_summary.json", summary)
        summary_status = "downloaded"
    except Exception as exc:
        summary_status = f"unavailable: {type(exc).__name__}: {exc}"
        print(f"  WARNING: supplementary Site summary unavailable: {exc}", file=sys.stderr)

    manifest = {
        "provider": "espncricinfo",
        "match_id": match_id,
        "series_id": series_id,
        "retrieved_at_utc": utc_now(),
        "core_collection_count": pages[0].get("count"),
        "core_page_count": len(pages),
        "core_reference_count": len(ref_entries),
        "core_unique_reference_count": len(unique_refs),
        "core_duplicate_reference_count": len(ref_entries) - len(unique_refs),
        "core_duplicate_references": duplicate_refs,
        "core_detail_record_count": len(records),
        "site_summary": summary_status,
        "raw_data_only": True,
    }
    atomic_write_json(staging_dir / "download_manifest.json", manifest)
    return manifest


def replace_directory(staging_dir: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup = destination.with_name(destination.name + ".previous")
    if backup.exists():
        shutil.rmtree(backup)
    if destination.exists():
        destination.rename(backup)
    try:
        staging_dir.rename(destination)
    except Exception:
        if backup.exists() and not destination.exists():
            backup.rename(destination)
        raise
    if backup.exists():
        shutil.rmtree(backup)


def parse_start_time(match: dict[str, Any]) -> datetime:
    """Parse a fixture start time and return an aware UTC datetime."""
    match_id = safe_match_id(match)
    value = match.get("start_time_utc")
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"Match {match_id} has no valid start_time_utc")
    try:
        start_time = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(f"Match {match_id} has invalid start_time_utc: {value!r}") from exc
    if start_time.tzinfo is None or start_time.utcoffset() is None:
        raise RuntimeError(f"Match {match_id} start_time_utc must include a timezone: {value!r}")
    return start_time.astimezone(timezone.utc)


def select_matches(
    fixture: dict[str, Any],
    match_id_filter: str | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Select started matches that do not yet have a successful ESPN download."""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current_time = current_time.astimezone(timezone.utc)
    selected: list[dict[str, Any]] = []
    known_ids: set[str] = set()
    for item in fixture.get("matches", []):
        if not isinstance(item, dict):
            continue
        match_id = safe_match_id(item)
        known_ids.add(match_id)
        if match_id_filter and match_id != match_id_filter:
            continue
        if parse_start_time(item) > current_time:
            continue
        if (item.get("downloads") or {}).get("espncricinfo") is True:
            continue
        selected.append(item)
    if match_id_filter and match_id_filter not in known_ids:
        raise RuntimeError(f"Match ID {match_id_filter} was not found in the fixture")
    return sorted(selected, key=parse_start_time)


def fixture_counts(fixture: dict[str, Any], now: datetime | None = None) -> tuple[int, int, int, int]:
    """Return total, downloaded, eligible-for-download and future-scheduled counts."""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current_time = current_time.astimezone(timezone.utc)
    matches = [item for item in fixture.get("matches", []) if isinstance(item, dict)]
    downloaded = sum((item.get("downloads") or {}).get("espncricinfo") is True for item in matches)
    scheduled = sum(parse_start_time(item) > current_time for item in matches)
    selected = len(select_matches(fixture, now=current_time))
    return len(fixture.get("matches", [])), downloaded, selected, scheduled


def print_match_lists(fixture: dict[str, Any]) -> None:
    """Print fixture matches grouped by their current ESPN download flag."""
    matches = [item for item in fixture.get("matches", []) if isinstance(item, dict)]
    downloaded = [item for item in matches if (item.get("downloads") or {}).get("espncricinfo") is True]
    not_downloaded = [item for item in matches if (item.get("downloads") or {}).get("espncricinfo") is not True]

    def describe(item: dict[str, Any]) -> str:
        return f"{safe_match_id(item)}: {item.get('match_name', '')}".rstrip()

    print("Matches downloaded:")
    for item in downloaded:
        print(f"  {describe(item)}")
    if not downloaded:
        print("  None")
    print("Matches not downloaded:")
    for item in not_downloaded:
        print(f"  {describe(item)}")
    if not not_downloaded:
        print("  None")


def main() -> int:
    parser = argparse.ArgumentParser(description="Download raw ESPN Core API data for BBL matches whose scheduled start has passed.")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--working-dir", type=Path, default=DEFAULT_WORKING)
    parser.add_argument("--match-id", help="Process only this fixture match ID.")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=4)
    parser.add_argument("--delay", type=float, default=0.2, help="Seconds between requests; default 0.2.")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and report without writing files or fixture flags.")
    args = parser.parse_args()
    if args.timeout <= 0 or args.retries < 0 or args.delay < 0:
        parser.error("--timeout must be positive; --retries and --delay cannot be negative.")

    try:
        fixture = read_json(args.fixture)
        series_id = str(fixture.get("series_id") or "").strip()
        if not series_id.isdigit():
            raise RuntimeError("Fixture series_id must be numeric.")
        selected = select_matches(fixture, args.match_id)

        if args.dry_run:
            total, downloaded, eligible, scheduled = fixture_counts(fixture)
            print(f"Total fixture matches: {total} | Matches downloaded: {downloaded} | Matches selected for ESPN download: {eligible}  | Matches scheduled to be played: {scheduled}")
            for item in selected:
                print(f"  WOULD DOWNLOAD {safe_match_id(item)}: {item.get('match_name', '')}")
            print("DRY RUN: no network requests, files or fixture flags were changed.")
            print_match_lists(fixture)
            return 0
        if not selected:
            total, downloaded, eligible, scheduled = fixture_counts(fixture)
            print(f"Total fixture matches: {total} | Matches downloaded: {downloaded} | Matches selected for ESPN download: {eligible}  | Matches scheduled to be played: {scheduled}")
            print_match_lists(fixture)
            return 0

        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Language": "en-AU,en;q=0.9"})
        successes = failures = 0
        for number, item in enumerate(selected, start=1):
            match_id = safe_match_id(item)
            destination = args.working_dir / "espncricinfo" / match_id / "raw"
            print(f"\n[{number}/{len(selected)}] {match_id}: {item.get('match_name', '')}")
            staging_parent = destination.parent
            staging_parent.mkdir(parents=True, exist_ok=True)
            staging_path: Path | None = None
            try:
                with tempfile.TemporaryDirectory(prefix=f".{match_id}.", dir=staging_parent) as temp_dir:
                    staging_path = Path(temp_dir) / "payload"
                    staging_path.mkdir()
                    manifest = fetch_match(match_id, series_id, session, staging_path,
                                           args.timeout, args.retries, args.delay)
                    if manifest["core_detail_record_count"] != manifest["core_unique_reference_count"]:
                        raise RuntimeError("Core detail record count does not match unique reference count")
                    replace_directory(staging_path, destination)
                item.setdefault("downloads", {})["espncricinfo"] = True
                atomic_write_json(args.fixture, fixture)
                successes += 1
                print(f"  SUCCESS: {manifest['core_detail_record_count']} unique Core records saved from {manifest['core_reference_count']} collection references to {destination}")
            except Exception as exc:
                item.setdefault("downloads", {})["espncricinfo"] = False
                atomic_write_json(args.fixture, fixture)
                failures += 1
                print(f"  FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            if number < len(selected) and args.delay:
                time.sleep(args.delay)

        atomic_write_json(args.fixture, fixture)
        total, downloaded, eligible, scheduled = fixture_counts(fixture)
        print(f"\nTotal fixture matches: {total} | Matches downloaded: {downloaded} | Matches selected for ESPN download: {eligible}  | Matches scheduled to be played: {scheduled}")
        print_match_lists(fixture)
        print("Provider flag semantics: true means the complete raw ESPN Core event feed was retrieved; it does not mean extracted or verified.")
        return 0 if failures == 0 else 1
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
