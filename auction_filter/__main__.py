"""Command line entry point:  python -m auction_filter [--config config.toml] [--output file.xlsx]"""
import argparse
import tomllib
from datetime import date
from pathlib import Path

from . import merge
from .fetch import fetch_tab, read_file
from .output import write_workbook
from .process import process_tab
from .rules import FAILED, NEEDS_DATA, QUALIFIED


def load_sources(cfg: dict, tab: dict) -> list[list[list[str]]]:
    """This week's data: the main sheet's tab, then any extra sources listed for the tab."""
    tables = [fetch_tab(cfg["sheet_id"], tab["name"])]
    print(f"  main sheet: {len(tables[0]) - 1} rows")
    for src in tab.get("extra_sources", []):
        if "file" in src:
            t = read_file(src["file"], src.get("sheet"))
            label = src["file"]
        else:
            t = fetch_tab(src["sheet_id"], src.get("tab", tab["name"]))
            label = f"sheet {src['sheet_id'][:10]}..."
        print(f"  {label}: {len(t) - 1} rows")
        tables.append(t)
    return tables


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Filter auction-list tabs into an investor spreadsheet.")
    p.add_argument("--config", default="config.toml")
    p.add_argument("--output", help="Override the output path from the config")
    p.add_argument("--today", type=date.fromisoformat, default=date.today(),
                   help="Pretend today is YYYY-MM-DD (for the sale-date age cutoff)")
    args = p.parse_args(argv)
    today = args.today

    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    data_dir = Path(cfg.get("data_dir", "data"))

    results = []
    for tab in cfg["tabs"]:
        print(f"Fetching '{tab['name']}'...")
        tables = load_sources(cfg, tab)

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
