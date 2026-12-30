# Over Under Ledger

**Test the line. No opinions, just the numbers.**

Over Under Ledger is a sports statistics project focused on presenting match data and allowing visitors to explore over/under thresholds using published, verified statistics.

## Repository layout

- `assets/` — website stylesheets, JavaScript and images.
- `data/fixtures/` — competition fixture definitions and match identifiers.
- `data/published/` — processed datasets intended for website consumption.
- `data/working/` — local/intermediate downloads and verification stages; contents are excluded from Git.
- `reference/` — supporting venue, team and player reference data.
- `scripts/` — fixture creators, source-specific downloaders, competition verifiers and shared utilities.
- `tests/` — automated tests for the data pipeline.
- `.github/workflows/` — GitHub Actions workflow definitions.
- `docs/` — architecture, pipeline and data dictionary documentation.

## Website

The site is published using GitHub Pages from the `main` branch and repository root.

## Data principles

- Use UTC consistently for pipeline timestamps and date comparisons.
- Keep provider downloads and intermediate working files separate from published website data.
- Publish only data that has passed the relevant verification and licensing checks.
- Preserve source-specific downloads and verification outcomes during processing.

## Development

Python dependencies are listed in `requirements.txt`. Competition-specific scripts live under `scripts/`.
