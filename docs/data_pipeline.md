# Data pipeline

## Intended stages

1. Create or update competition fixtures.
2. Download match data independently from each configured provider.
3. Verify the available source data using competition-specific rules.
4. Retain intermediate data in the working area and record verification outcomes.
5. Publish only the final data approved for website consumption.

## Working stages

- `unverified`: downloaded data awaiting verification.
- `validated`: data that passed verification.
- `validation_failed`: data that did not pass verification.

The local working directory is excluded from Git. Workflow and storage arrangements will be defined as automation is implemented.
