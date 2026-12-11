"""Write the filtered results into a Google Sheet (the sheet Serendipity reads through the API).

The sheet is one fixed spreadsheet, so its ID never changes from week to week. Each run replaces
the contents of each tab (one tab per processed tab, e.g. CANCELED). Access is through a Google
service account whose key is in the GOOGLE_SERVICE_ACCOUNT_JSON environment variable. That
account is shared on the output sheet ONLY, so it cannot touch the source spreadsheets at all.
"""
import json
import os

from .output import cell_values, money_columns
from .process import TabResult

CREDENTIALS_ENV = "GOOGLE_SERVICE_ACCOUNT_JSON"
MONEY_FORMAT = {"numberFormat": {"type": "CURRENCY", "pattern": '"$"#,##0.00'}}


class SheetWriteRefused(Exception):
    pass


def check_not_a_source(output_id: str, source_ids: set[str]) -> None:
    """Never write into a spreadsheet the program reads from."""
    if output_id in source_ids:
        raise SheetWriteRefused(
            f"output_sheet_id {output_id} is also a source spreadsheet. Refusing to write to it."
        )


def table_values(res: TabResult) -> list[list]:
    """Header + rows as plain cell values (numbers for dollar columns, '' for blanks)."""
    money = money_columns(res.header)
    rows = [[("" if v is None else v) for v in cell_values(r, money)] for r in res.kept]
    return [list(res.header)] + rows


def credentials() -> dict | None:
    raw = os.environ.get(CREDENTIALS_ENV, "").strip()
    return json.loads(raw) if raw else None


def write_google_sheet(results: list[TabResult], sheet_id: str, creds: dict, client=None) -> str:
    """Replace each tab's contents in the output sheet. Returns the sheet URL."""
    if client is None:
        import gspread
        client = gspread.service_account_from_dict(creds)
    sh = client.open_by_key(sheet_id)
    existing = {ws.title: ws for ws in sh.worksheets()}

    for res in results:
        values = table_values(res)
        n_rows, n_cols = max(len(values), 2), len(res.header)
        ws = existing.get(res.name)
        if ws is None:
            ws = sh.add_worksheet(title=res.name, rows=n_rows, cols=n_cols)
        else:
            # Grow first so the new data fits, write, then trim leftovers from last week.
            # The tab is never left empty part-way through.
            ws.resize(rows=max(ws.row_count, n_rows), cols=max(ws.col_count, n_cols))
        ws.update(values, "A1", value_input_option="RAW")
        ws.resize(rows=n_rows, cols=n_cols)
        ws.freeze(rows=1)
        ws.format("1:1", {"textFormat": {"bold": True}})
        for i in sorted(money_columns(res.header)):
            col = _col_letter(i + 1)
            ws.format(f"{col}2:{col}{n_rows}", MONEY_FORMAT)

    # A brand-new spreadsheet starts with an empty "Sheet1"; drop it once our tabs exist.
    blank = existing.get("Sheet1")
    if blank is not None and "Sheet1" not in {r.name for r in results}:
        if not any(any(c for c in row) for row in blank.get_all_values()):
            sh.del_worksheet(blank)
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}"


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s
