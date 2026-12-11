# Auction Filter

Reads the weekly auction-list spreadsheets from a Google Drive folder and builds an investor
spreadsheet containing only properties with enough equity spread.

## Weekly workflow (automatic, all in Google)

The live weekly job is a Google Apps Script in John's account: `apps_script/weekly_job.gs`,
the standalone project "Auction Weekly Copy" at script.google.com. It is not attached to any
spreadsheet. Every Monday at about 6 AM Pacific, `weeklyJob` runs these steps:

1. **Copy.** It copies the Rain City Capital auction list into Auction-Folder as
   `Auction List - YYYY-MM-DD`. The original is only ever copied, never edited.
2. **Filter.** It reads the tabs in `TAB_NAMES` (CANCELED and PENDING/UNKNOWN) from every Google
   Sheet in Auction-Folder and applies the rules below (`RULES`, the same for every tab).
   Copies are ordered oldest first by the date in their names.
3. **Publish.** It replaces the contents of the output sheet **Auction Filter - Investor List**.
   The sheet ID never changes, and Serendipity reads this sheet through the API. The
   script refuses to write to the Rain City original or to any sheet it reads from. Keep the
   output sheet **outside** Auction-Folder.

To run it right away, open the project, pick `weeklyJob` (or only `runFilter`), and click **Run**.
The Execution log shows the counts.

The Apps Script has its own copy of the rules (`TABS` at the top of the file). The Python program
in this repo applies the same rules and is used to check the script:

```
python tools/dump_for_js_check.py %TEMP%\js_check.json
node tools/apps_script_check.js %TEMP%\js_check.json
```

The check must report every cell identical. Run it after changing a rule in either place, and keep
the dump file out of the repo because it holds real property data. To deploy a change, paste
the updated `weekly_job.gs` into the Apps Script project and save.

The Python program can still be run by hand (see **Run** below). It reads the folder through its
public link, so the folder must stay shared as **Anyone with the link can view**. Unlike the
Apps Script, it also reads `.xlsx` and `.csv` files and keeps a local history in `data/`.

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
| `QUALIFIED` | SPREAD ≥ $60,000 (`min_spread` in `config.toml`) | Yes (green) |
| `FAILED` | SPREAD < $60,000 | No, dropped |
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
