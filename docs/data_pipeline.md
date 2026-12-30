# Data pipeline

## Pipeline stages

1. **Fixture creators** create or update the canonical competition fixture and match IDs.
2. **Downloaders** retrieve and preserve source-native data from each independent provider. They update only their own provider's download flag.
3. **Extractors** parse one provider's raw files and produce provider-independent JSON conforming to the relevant sport/game-type schema.
4. **Verifiers** compare extracted datasets from independent providers and apply competition-specific consistency checks.
5. **Publisher** promotes only verified data into `data/published/` for website consumption.

## Working stages

- `unverified/`: raw downloads and extracted data awaiting verification.
- `validated/`: data that passed verification.
- `validation_failed/`: data that did not pass verification.

Raw provider files must be retained unchanged. Extractors write to a separate `extracted/` location; they do not overwrite raw downloads. Download success is not evidence of extraction or verification success.

## ESPN Men's BBL downloader

`scripts/downloaders/download_espn_bbl_matches.py` sweeps the Men's BBL 2026/27 fixture and selects matches where `match_status` is `RESULT` and `downloads.espncricinfo` is not `true`. Upcoming or otherwise incomplete fixtures are left alone. A successful download means every ESPN Core API detail reference in the match collection was retrieved and saved. The flag is then set to `true`; failures leave it `false` and can be retried on the next run.

Raw files are saved under:

`data/working/unverified/BBL/2026_27/espncricinfo/<match_id>/raw/`

Each `raw/` folder contains the paginated Core collection responses, individual Core detail records, an ordered aggregate `espn_core_events.json`, a download manifest, and (when available) the supplementary ESPN Site API summary. The Site summary is supplementary: its temporary unavailability does not invalidate a complete Core event download.

The downloader does not create canonical scorecards, modify published files, or mark data as verified. It uses the ESPN Core API rather than the ESPNcricinfo HTML scorecard page, which is protected by an Akamai challenge in the tested environment.

## Schema naming

Canonical extractor schemas live in `schemas/` and use `<sport>-<game_type>.yaml`. Use `standard` when the sport has no meaningful game-type distinction. The initial schema is `schemas/cricket-T20.yaml`, expressed as JSON Schema Draft 2020-12 in YAML syntax. It defines canonical match, team, innings, batting, bowling, extras, dismissal, and provenance structures. Raw ESPN and Cricsheet files do not need to conform to this canonical schema.

## Conventions

- Pipeline timestamps use UTC and ISO 8601.
- Raw provider data is preserved unchanged.
- Provider-specific IDs are retained as source identifiers; canonical entity IDs are resolved through project reference data where possible.
- Cricket overs are represented authoritatively as integer legal-ball counts. Display notation such as `19.2` is derived and must never be treated as a decimal number.
- Missing values use JSON `null`, not the string `"null"`.
- Download flags are provider-specific and mean raw retrieval completed, not that extraction or verification passed.
