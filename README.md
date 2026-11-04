# Auction Filter

Pulls tabs from the auction-list Google Sheet and builds an investor spreadsheet
containing only properties with enough equity spread.

## Current rules

Every run downloads the live sheet, so it picks up each week's new rows automatically.

### Step 1: fill in missing ARV values

| Situation | What happens | `ARV SOURCE` |
|---|---|---|
| ARV HIGH already filled in | Left as-is | `WP` |
| ARV HIGH blank, ARV LOW filled in | ARV HIGH = ARV LOW + 2% | `ARV LOW +2%` |
| No ARV at all, ZILLOW filled in | ARV LOW = ZILLOW, then ARV HIGH = ARV LOW + 2% | `ZILLOW` |
| None of the above | Left blank | blank |

`ARV SOURCE` is inserted right after `ARV HIGH`. The markup and labels are set in `config.toml`
under `[tabs.arv_fill]`.

### Step 2: spread check

For each row: **SPREAD = ARV HIGH − DEBT** (using filled-in values from step 1). A row is:

| SPREAD CHECK | Meaning | In output? |
|---|---|---|
| `QUALIFIED` | SPREAD ≥ $150,000 | Yes (green) |
| `FAILED` | SPREAD < $150,000 | No, dropped |
| `NEEDS DATA` | DEBT or ARV HIGH is blank | Configurable (`missing_data`), currently yes (yellow) |

`SPREAD` and `SPREAD CHECK` are added to the end of each row.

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
