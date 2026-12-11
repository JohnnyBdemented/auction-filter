"""Command line entry point:  python -m auction_filter [--config config.toml] [--output file.xlsx]"""
import argparse
import json
import re
import tomllib
from datetime import date, datetime
from pathlib import Path

from . import merge, sheets
from .fetch import DriveFile, TabNotFound, fetch_tab, list_folder, read_drive_file, read_file
from .output import write_workbook
from .process import process_tab
from .rules import FAILED, NEEDS_DATA, QUALIFIED


NAME_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def name_date(name: str) -> date:
    """The YYYY-MM-DD date in a file name (the weekly copies are named 'Auction List - 2026-12-15').
    Files without one count as oldest."""
    m = NAME_DATE.search(name)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            pass
    return date.min


def folder_files_oldest_first(folder_id: str, data_dir: Path) -> list[DriveFile]:
    """List the Drive folder, oldest first. Files added later win duplicate ties.

    Order is decided by the date in the file name first (set by the weekly copy script), so a
    fresh run with no saved state (such as on GitHub) still gets it right. Files with the same
    name date (or none) fall back to when this program first saw them, tracked in
    data/folder_files.json, because Drive's public folder view has no reliable dates.
    """
    files = list_folder(folder_id)
    seen_path = data_dir / "folder_files.json"
    seen = json.loads(seen_path.read_text(encoding="utf-8")) if seen_path.exists() else {}
    now = datetime.now().isoformat(timespec="seconds")
    next_order = max((v["order"] for v in seen.values()), default=0) + 1
    for f in files:  # files new on this run share one arrival number; Drive's listing order breaks the tie
        if f.id not in seen:
            seen[f.id] = {"order": next_order, "first_seen": now, "name": f.name}
    seen_path.parent.mkdir(parents=True, exist_ok=True)
    seen_path.write_text(json.dumps(seen, indent=2), encoding="utf-8")
    index = {f.id: i for i, f in enumerate(files)}
    return sorted(files, key=lambda f: (name_date(f.name), seen[f.id]["order"], index[f.id]))


def load_sources(cfg: dict, tab: dict, folder_files: list[DriveFile]) -> list[list[list[str]]]:
    """This week's data for one tab, oldest source first: Drive folder files, main sheet, extras."""
    tables = []
    for f in folder_files:
        try:
            t = read_drive_file(f, tab["name"])
        except TabNotFound as e:
            print(f"  WARNING: skipped '{f.name}': {e}")
            continue
        print(f"  folder file '{f.name}': {len(t) - 1} rows")
        tables.append(t)
    if cfg.get("sheet_id"):
        t = fetch_tab(cfg["sheet_id"], tab["name"])
        print(f"  main sheet: {len(t) - 1} rows")
        tables.append(t)
    for src in tab.get("extra_sources", []):
        if "file" in src:
            t = read_file(src["file"], src.get("sheet"))
            label = src["file"]
        else:
            t = fetch_tab(src["sheet_id"], src.get("tab", tab["name"]))
            label = f"sheet {src['sheet_id'][:10]}..."
        print(f"  {label}: {len(t) - 1} rows")
        tables.append(t)
    if not tables:
        raise SystemExit(f"No data found for tab '{tab['name']}' in any source. Check config.toml.")
    return tables


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Filter auction-list tabs into an investor spreadsheet.")
    p.add_argument("--config", default="config.toml")
    p.add_argument("--output", help="Override the output path from the config")
    p.add_argument("--today", type=date.fromisoformat, default=date.today(),
                   help="Pretend today is YYYY-MM-DD (for the sale-date age cutoff)")
    p.add_argument("--require-sheet", action="store_true",
                   help="Fail unless the Google Sheet output is configured and updated (used on GitHub)")
    args = p.parse_args(argv)
    today = args.today

    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    data_dir = Path(cfg.get("data_dir", "data"))

    folder_files = []
    if cfg.get("drive_folder_id"):
        folder_files = folder_files_oldest_first(cfg["drive_folder_id"], data_dir)
        print(f"Drive folder: {len(folder_files)} file(s)")

    results = []
    for tab in cfg["tabs"]:
        print(f"Fetching '{tab['name']}'...")
        tables = load_sources(cfg, tab, folder_files)

        dd = tab.get("dedupe", {})
        history_path = data_dir / f"{tab['name']}_history.csv"
        keep_history = dd.get("enabled", True) and dd.get("keep_history", True)
        if keep_history:
            history = merge.load_history(history_path)
            if history:
                print(f"  history: {len(history) - 1} rows from earlier runs")
                tables.insert(0, history)  # first, so this week's data wins ties

        header, rows = merge.combine(tables)
        if dd.get("enabled", True):
            rows, removed = merge.dedupe(rows, dd.get("key_columns", ["ADDRESS", "ZIP"]),
                                         dd.get("date_column", "SALE DATE"))
            print(f"  {removed} duplicate rows removed -> {len(rows)} unique properties")
        max_age = tab.get("max_sale_age_months")
        if max_age:
            cutoff = merge.months_before(today, int(max_age))
            rows, dropped, undated = merge.drop_old(rows, dd.get("date_column", "SALE DATE"), cutoff)
            print(f"  {dropped} properties with sale date before {cutoff:%d-%b-%y} dropped -> {len(rows)} remain"
                  + (f" ({undated} with no readable sale date kept)" if undated else ""))
        table = merge.to_table(header, rows)
        if keep_history:
            merge.save_history(history_path, table)

        res = process_tab(tab["name"], table, tab)
        c = res.counts
        print(f"  {sum(c.values())} rows: {c[QUALIFIED]} qualified, {c[FAILED]} failed "
              f"(dropped), {c[NEEDS_DATA]} missing data ({tab.get('missing_data', 'include')})")
        if res.arv_sources:
            print("  ARV source: " + ", ".join(f"{k} {v}" for k, v in res.arv_sources.most_common()))
        results.append(res)

    out = write_workbook(results, args.output or cfg["output"])
    print(f"Wrote {out}")

    sheet_id = cfg.get("output_sheet_id", "").strip()
    if sheet_id:
        source_ids = {f.id for f in folder_files} | set(cfg.get("protected_sheet_ids", []))
        if cfg.get("sheet_id"):
            source_ids.add(cfg["sheet_id"])
        for tab in cfg["tabs"]:
            source_ids |= {s["sheet_id"] for s in tab.get("extra_sources", []) if "sheet_id" in s}
        sheets.check_not_a_source(sheet_id, source_ids)
        creds = sheets.credentials()
        if creds is None:
            msg = f"Google Sheet not updated: {sheets.CREDENTIALS_ENV} is not set."
            if args.require_sheet:
                raise SystemExit(msg)
            print(msg)
        else:
            url = sheets.write_google_sheet(results, sheet_id, creds)
            print(f"Updated Google Sheet {url}")
    elif args.require_sheet:
        raise SystemExit("--require-sheet given but output_sheet_id is not set in the config.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
