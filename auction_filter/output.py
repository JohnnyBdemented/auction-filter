"""Write processed tabs to an Excel workbook."""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .process import TabResult
from .rules import NEEDS_DATA, QUALIFIED, to_number

GREEN = PatternFill("solid", fgColor="C6EFCE")
YELLOW = PatternFill("solid", fgColor="FFEB9C")
MONEY_HINTS = ("DEBT", "BID", "PRICE", "ZILLOW", "ARV", "SPREAD")


def write_workbook(results: list[TabResult], path: str) -> Path:
    wb = Workbook()
    wb.remove(wb.active)
    for res in results:
        _write_sheet(wb, res.name, res.header, res.kept)
        if res.needs_data:
            _write_sheet(wb, f"{res.name} - Needs Data"[:31], res.header, res.needs_data)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def _write_sheet(wb, title: str, header: list[str], rows: list[list]) -> None:
    ws = wb.create_sheet(title[:31])
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
    money_cols = {
        i for i, h in enumerate(header)
        if any(k in h.upper() for k in MONEY_HINTS) and "SOURCE" not in h.upper()
    }
    status_col = len(header) - 1
    for row in rows:
        values = [
            (to_number(v) if i in money_cols and isinstance(v, str) and to_number(v) is not None else v)
            for i, v in enumerate(row)
        ]
        ws.append(values)
        r = ws.max_row
        for i in money_cols:
            ws.cell(r, i + 1).number_format = '"$"#,##0.00'
        fill = GREEN if row[status_col] == QUALIFIED else YELLOW if row[status_col] == NEEDS_DATA else None
        if fill:
            ws.cell(r, status_col + 1).fill = fill
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(header, start=1):
        ws.column_dimensions[get_column_letter(i)].width = max(10, min(30, len(h) + 4))
