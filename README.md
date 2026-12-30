# Over Under Ledger

**Test the line. No opinions, just the numbers.**

Over Under Ledger is a sports statistics project focused on presenting match data and allowing visitors to explore over/under thresholds using published, verified statistics.

## Repository layout

- `assets/` — website stylesheets, JavaScript and images.
- `data/fixtures/` — competition fixture definitions and match identifiers.
- `data/published/` — verified datasets intended for website consumption.
- `data/working/` — raw downloads and intermediate data; contents are excluded from Git.
- `reference/` — supporting venue, team and player reference data.
- `schemas/` — canonical provider-independent schemas for extractor output.
- `scripts/` — fixture creators, source-specific downloaders, extractors, verifiers and shared utilities.
- `tests/` — automated tests for the data pipeline.
- `.github/workflows/` — pipeline automation.
- `docs/` — architecture, pipeline and data dictionary documentation.

## Data principles

- Use UTC consistently for pipeline timestamps and date comparisons.
- Preserve provider-native downloads unchanged in the working area.
- Extractors produce canonical data conforming to the appropriate schema in `schemas/`.
- Download flags record provider retrieval only; they do not imply extraction or verification.
- Publish only data that has passed the relevant verification and licensing checks.

## Development

Python dependencies are listed in `requirements.txt`. Competition-specific scripts live under `scripts/`.
