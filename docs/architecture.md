# Architecture

## High-level structure

The repository separates the public GitHub Pages website from the Python data pipeline, reference data, and published datasets.

## Main components

- **Website:** static HTML, CSS and JavaScript in the repository root and `assets/`.
- **Fixture creators:** create and maintain competition schedules and canonical match identifiers.
- **Downloaders:** retrieve match data from individual providers.
- **Verifiers:** compare source data and record verification outcomes.
- **Published data:** contains the appropriately verified and publishable data consumed by the website.

## Design principles

- Keep provider-specific acquisition logic separate.
- Share common utilities rather than duplicating file, date and logging logic.
- Use UTC for pipeline timestamps and comparisons.
- Do not publish raw provider data without checking applicable terms and permissions.
