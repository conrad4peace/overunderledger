# Over Under Ledger ESPN downloader + cricket T20 schema

Copy the contents of this bundle into the repository root, preserving paths. The bundle updates:

- `scripts/downloaders/download_espn_bbl_matches.py`
- `schemas/cricket-T20.yaml`
- `tests/downloaders/test_download_espn_bbl_matches.py`
- `tests/__init__.py`
- `tests/downloaders/__init__.py`
- `docs/data_pipeline.md`
- `requirements.txt`
- `README.md`

The downloader uses only `requests`; `python-espncricinfo` is no longer required because its HTML scorecard fetch is intercepted by the Akamai challenge encountered during testing. It instead downloads the ESPN Core API detail collection already successfully tested on the Raspberry Pi.

## Install/update dependencies

```bash
cd ~/Projects/overunderledger
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Run the unit tests

```bash
python -m unittest discover -s tests -v
```

## Preview the sweep

```bash
python scripts/downloaders/download_espn_bbl_matches.py --dry-run
```

At the time this bundle was prepared, the fixture contained 44 matches: 16 had `match_status: RESULT` and `downloads.espncricinfo: false`; the remaining 28 were not completed and are intentionally excluded.

## Run the downloader

```bash
python scripts/downloaders/download_espn_bbl_matches.py
```

For a single match diagnostic:

```bash
python scripts/downloaders/download_espn_bbl_matches.py --match-id 1545505
```

Optional tuning:

```bash
python scripts/downloaders/download_espn_bbl_matches.py --timeout 60 --retries 5 --delay 0.3
```

## Output

Raw files are saved under:

`data/working/unverified/BBL/2026_27/espncricinfo/<match_id>/raw/`

The provider flag is set to `true` only after all Core collection references have been retrieved and saved. The supplementary Site API summary is saved when available but does not determine Core download success. The script does not create extracted or published scorecards.
