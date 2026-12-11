# Auction Filter

Reads the weekly auction-list spreadsheets from a Google Drive folder and builds an investor
spreadsheet containing only properties with enough equity spread.

## Weekly workflow (automatic)

Every Monday, with no PC involved:

1. **~6 AM Pacific: copy.** A Google Apps Script in John's account (`apps_script/weekly_copy.gs`,
   project "Auction Weekly Copy" at script.google.com) copies the Rain City Capital auction list
   into the Drive folder as `Auction List - YYYY-MM-DD`. The original is only ever copied, never edited.
2. **~7 AM Pacific: filter.** The GitHub Actions workflow `.github/workflows/weekly.yml` runs the
   tests, then the program. It reads every spreadsheet in the folder, applies the rules below, and
   replaces the contents of the output Google Sheet (`output_sheet_id`). That sheet keeps the same
   ID every week, and that is the sheet Serendipity reads through the API. The `.xlsx` is also kept
   for 30 days as a download on the workflow run.

To run it right away, open the repo's **Actions** tab, pick **Weekly auction filter**, and click
**Run workflow**.

Files can also be added to the folder by hand. Any name works; Google Sheets, `.xlsx` and `.csv`
are read, other files are skipped with a warning. The folder must be shared as **Anyone with the
link can view** (no Google login is needed to read it).

### Google Sheet output and the service account

The program writes the output sheet as a Google **service account**. The account is shared
(Editor) on the output sheet **only**, so it cannot touch the source spreadsheets. Its key goes in
the GitHub repository secret `GOOGLE_SERVICE_ACCOUNT_JSON` (Settings → Secrets and variables →
Actions). The program also refuses to write to any spreadsheet it reads from, or to anything listed
in `protected_sheet_ids`. Keep the output sheet **outside** the Drive folder.

Running locally without that environment variable still works: the `.xlsx` is written and the
Google Sheet step is skipped with a message.

## Current rules

### Step 1: merge with history and remove duplicates

Each run combines, oldest first:
1. `data/<TAB>_history.csv`: every property kept on earlier runs
2. The tab (e.g. `CANCELED`) from every spreadsheet in the Drive folder. Files the program saw
   for the first time on a later run count as newer (tracked in `data/folder_files.json`).
   A file without that tab is skipped with a warning.
3. Optional `sheet_id` and any `extra_sources` in `config.toml` (other Google Sheets or local files)

Rows for the same property (same **ADDRESS + ZIP**, ignoring case, spacing and punctuation)
are collapsed to the one with the **latest SALE DATE**. On a tie, the most recently imported data
wins. The result is saved back as the new history, so next week's data is compared against
everything seen so far. Rows without an address are only removed if they are exact copies.

After duplicates are removed, properties whose sale date is more than `max_sale_age_months`
(currently **8**) months before today are dropped, from the output and from the history.
Rows with a blank or unreadable sale date are kept. `--today YYYY-MM-DD` overrides today's date.

To start fresh, delete the `data` folder. To use only the current sheet, set
`keep_history = false` under `[tabs.dedupe]`.

### Step 2: fill in missing ARV values

| Situation | What happens | `ARV SOURCE` |
|---|---|---|
| ARV HIGH already filled in | Left as-is | `WP` |
| ARV HIGH blank, ARV LOW filled in | ARV HIGH = ARV LOW + 2% | `WP` |
| No ARV at all, ZILLOW filled in | ARV LOW = ZILLOW, then ARV HIGH = ARV LOW + 2% | `ZILLOW` |
| None of the above | Left blank | blank |

`ARV SOURCE` is inserted right after `ARV HIGH`. The markup and labels are set in `config.toml`
under `[tabs.arv_fill]`.

### Step 3: spread check

For each row: **SPREAD = ARV HIGH − DEBT** (using filled-in values from step 2). A row is:

| SPREAD CHECK | Meaning | In output? |
|---|---|---|
| `QUALIFIED` | SPREAD ≥ $80,000 (`min_spread` in `config.toml`) | Yes (green) |
| `FAILED` | SPREAD < $80,000 | No, dropped |
| `NEEDS DATA` | DEBT or ARV HIGH is blank | Configurable (`missing_data`), currently yes (yellow) |

`SPREAD` and `SPREAD CHECK` are added to the end of each row.

## Setup (once)

```
python -m venv .venv
.venv\Scripts\activate        # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

## Run

```
python -m auction_filter
```

Writes `output/investor_list.xlsx`. Options: `--config other.toml`, `--output path.xlsx`.

## Changing the rules

Edit `config.toml`: the Drive folder, the minimum spread, which columns to compare, and how to
handle rows with missing data. To process another tab, copy the `[[tabs]]` block and change
`name`. Each tab becomes its own tab in the output.

## Tests

```
pytest
```
