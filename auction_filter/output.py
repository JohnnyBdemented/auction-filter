"""Write processed tabs to an Excel workbook."""
import re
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


def money_columns(header: list[str]) -> set[int]:
    """Indexes of the dollar-amount columns (DEBT, ARV HIGH, SPREAD, ...)."""
    return {
        i for i, h in enumerate(header)
        if any(k in h.upper() for k in MONEY_HINTS) and "SOURCE" not in h.upper()
    }


def cell_values(row: list, money_cols: set[int]) -> list:
    """A row as cell values: dollar text like '$100,000' becomes the number 100000."""
    return [
        (to_number(v) if i in money_cols and isinstance(v, str) and to_number(v) is not None else v)
        for i, v in enumerate(row)
    ]


def _write_sheet(wb, title: str, header: list[str], rows: list[list]) -> None:
    # Excel tab names can't contain \ / ? * [ ] : (e.g. PENDING/UNKNOWN -> PENDING-UNKNOWN).
    ws = wb.create_sheet(re.sub(r"[\\/?*\[\]:]", "-", title)[:31])
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
    money_cols = money_columns(header)
    status_col = len(header) - 1
    widest = [len(h) for h in header]  # widest displayed text per column
    for row in rows:
        values = cell_values(row, money_cols)
        for i, v in enumerate(values[:len(header)]):
            widest[i] = max(widest[i], _display_len(v, i in money_cols))
        ws.append(values)
        r = ws.max_row
        for i in money_cols:
            ws.cell(r, i + 1).number_format = '"$"#,##0.00'
        fill = GREEN if row[status_col] == QUALIFIED else YELLOW if row[status_col] == NEEDS_DATA else None
        if fill:
            ws.cell(r, status_col + 1).fill = fill
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    # Fit each column to its widest value so numbers never show as ##### (Excel's
    # "too narrow" marker). Very long notes are capped so the sheet stays usable.
    for i, w in enumerate(widest, start=1):
        ws.column_dimensions[get_column_letter(i)].width = min(MAX_WIDTH, max(8, w + 3))


MAX_WIDTH = 45


def _display_len(v, money: bool) -> int:
    """Length of the value as Excel will display it."""
    if v is None:
        return 0
    if money and isinstance(v, (int, float)):
        return len(f"${v:,.2f}") + (1 if v < 0 else 0)
    return max((len(line) for line in str(v).splitlines()), default=0)
