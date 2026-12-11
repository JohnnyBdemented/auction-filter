"""Dump the folder data and the Python result for tools/apps_script_check.js.

    python tools/dump_for_js_check.py OUT.json [--today YYYY-MM-DD]

Reads Auction-Folder exactly as the Python program does (no saved history), runs the same rules
as config.toml, and writes {today, tabs, sources, expected} to OUT.json. The Node check then runs
apps_script/weekly_job.gs on the same rows and must produce identical output, cell for cell.
OUT.json contains real property data: keep it out of the repo.
"""
import argparse
import json
import sys
import tomllib
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from auction_filter import merge  # noqa: E402
from auction_filter.__main__ import name_date  # noqa: E402
from auction_filter.fetch import TabNotFound, list_folder, read_drive_file  # noqa: E402
from auction_filter.output import cell_values, money_columns  # noqa: E402
from auction_filter.process import process_tab  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--config", default="config.toml")
    p.add_argument("--today", type=date.fromisoformat, default=date.today())
    a = p.parse_args()
    cfg = tomllib.loads(Path(a.config).read_text(encoding="utf-8"))

    files = list_folder(cfg["drive_folder_id"])
    files = sorted(enumerate(files), key=lambda x: (name_date(x[1].name), x[0]))
    files = [f for _, f in files]

    dump = {"today": a.today.isoformat(), "tabs": [], "sources": {}, "expected": {}}
    for tab in cfg["tabs"]:
        tables = []
        for f in files:
            try:
                tables.append({"name": f.name, "rows": read_drive_file(f, tab["name"])})
            except TabNotFound:
                continue
        dump["sources"][tab["name"]] = tables

        dd = tab.get("dedupe", {})
        header, rows = merge.combine([t["rows"] for t in tables])
        rows, _ = merge.dedupe(rows, dd.get("key_columns", ["ADDRESS", "ZIP"]), dd.get("date_column", "SALE DATE"))
        if tab.get("max_sale_age_months"):
            cutoff = merge.months_before(a.today, int(tab["max_sale_age_months"]))
            rows, _, _ = merge.drop_old(rows, dd.get("date_column", "SALE DATE"), cutoff)
        res = process_tab(tab["name"], merge.to_table(header, rows), tab)
        money = money_columns(res.header)
        values = [list(res.header)] + [
            [("" if v is None else v) for v in cell_values(r, money)] for r in res.kept
        ]
        dump["expected"][tab["name"]] = {"values": values, "counts": res.counts}
        fill = tab.get("arv_fill", {})
        dump["tabs"].append({
            "name": tab["name"],
            "debtColumn": tab["debt_column"],
            "arvColumn": tab["arv_column"],
            "minSpread": tab["min_spread"],
            "missingData": tab.get("missing_data", "include"),
            "maxSaleAgeMonths": tab.get("max_sale_age_months"),
            "dedupe": {"enabled": dd.get("enabled", True),
                       "keyColumns": dd.get("key_columns", ["ADDRESS", "ZIP"]),
                       "dateColumn": dd.get("date_column", "SALE DATE")},
            "arvFill": {"enabled": fill.get("enabled", True),
                        "lowColumn": fill.get("low_column", "ARV LOW"),
                        "zillowColumn": fill.get("zillow_column", "ZILLOW"),
                        "markup": fill.get("markup", 0.02),
                        "sourceColumn": fill.get("source_column", "ARV SOURCE"),
                        "labelExisting": fill.get("label_existing", "WP"),
                        "labelFromLow": fill.get("label_from_low", "WP"),
                        "labelZillow": fill.get("label_zillow", "ZILLOW")},
        })
        print(f"{tab['name']}: {len(tables)} source(s), {len(res.kept)} output rows, counts {res.counts}")
    Path(a.out).write_text(json.dumps(dump), encoding="utf-8")


if __name__ == "__main__":
    main()
