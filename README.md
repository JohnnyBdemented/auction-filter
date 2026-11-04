# Auction Filter

Pulls tabs from the auction-list Google Sheet and builds an investor spreadsheet
containing only properties with enough equity spread.

## Current rule

For each row: **SPREAD = ARV HIGH − DEBT**. A row is:

| SPREAD CHECK | Meaning | In output? |
|---|---|---|
| `QUALIFIED` | SPREAD ≥ $150,000 | Yes (green) |
| `FAILED` | SPREAD < $150,000 | No, dropped |
| `NEEDS DATA` | DEBT or ARV HIGH is blank | Configurable (`missing_data`), currently yes (yellow) |

Two columns, `SPREAD` and `SPREAD CHECK`, are added to the end of each row.

## Setup (once)

```
python -m venv .venv
.venv\Scripts\activate        # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

The Google Sheet must be shared as **Anyone with the link can view**. No Google login is needed.

## Run

```
python -m auction_filter
```

Writes `output/investor_list.xlsx`. Options: `--config other.toml`, `--output path.xlsx`.

## Changing the rules

Edit `config.toml`: the sheet ID, the minimum spread, which columns to compare, and how to
handle rows with missing data. To process another tab, copy the `[[tabs]]` block and change
`name`. Each tab becomes its own tab in the output.

## Tests

```
pytest
```
