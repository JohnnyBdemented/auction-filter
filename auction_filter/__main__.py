"""Command line entry point:  python -m auction_filter [--config config.toml] [--output file.xlsx]"""
import argparse
import tomllib

from .fetch import fetch_tab
from .output import write_workbook
from .process import process_tab
from .rules import FAILED, NEEDS_DATA, QUALIFIED


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Filter auction-list tabs into an investor spreadsheet.")
    p.add_argument("--config", default="config.toml")
    p.add_argument("--output", help="Override the output path from the config")
    args = p.parse_args(argv)

    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)

    results = []
    for tab in cfg["tabs"]:
        print(f"Fetching '{tab['name']}'...")
        rows = fetch_tab(cfg["sheet_id"], tab["name"])
        res = process_tab(tab["name"], rows, tab)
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
