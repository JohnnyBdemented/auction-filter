"""Download a tab of a link-shared Google Sheet as rows of strings."""
import csv
import io
import urllib.parse
import urllib.request

EXPORT_URL = "https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&sheet={tab}"


def fetch_tab(sheet_id: str, tab: str) -> list[list[str]]:
    url = EXPORT_URL.format(sheet_id=sheet_id, tab=urllib.parse.quote(tab))
    with urllib.request.urlopen(url, timeout=60) as resp:
        text = resp.read().decode("utf-8")
    if text.lstrip().startswith("<"):
        raise RuntimeError(
            f"Google returned a web page instead of data for tab '{tab}'. "
            "Make sure the sheet is shared as 'Anyone with the link can view'."
        )
    return parse_csv(text)


def read_file(path: str, sheet: str | None = None) -> list[list[str]]:
    """Read a local .csv or .xlsx file (optionally a named sheet) as rows of strings."""
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig") as f:
            return parse_csv(f.read())
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    rows = [[_cell_text(v) for v in r] for r in ws.iter_rows(values_only=True)]
    wb.close()
    return _trim(rows)


def _cell_text(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%d-%b-%y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def parse_csv(text: str) -> list[list[str]]:
    return _trim(list(csv.reader(io.StringIO(text))))


def _trim(rows: list[list[str]]) -> list[list[str]]:
    if not rows:
        return rows
    # Exports are often padded with empty trailing columns; trim them off.
    width = max((max((i + 1 for i, c in enumerate(r) if c.strip()), default=0) for r in rows), default=0)
    return [(r + [""] * width)[:width] for r in rows]
