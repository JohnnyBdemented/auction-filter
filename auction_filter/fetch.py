"""Read data from link-shared Google Drive folders and Sheets, and from local files.

Everything here works without a Google login, as long as the folder/sheet is shared as
"Anyone with the link can view".
"""
import atexit
import csv
import html
import io
import re
import tempfile
import urllib.request
import warnings
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

FOLDER_URL = "https://drive.google.com/embeddedfolderview?id={folder_id}"
SHEET_TABS_URL = "https://docs.google.com/spreadsheets/d/{sheet_id}/htmlview"
TAB_CSV_URL = "https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&gid={gid}"
SHEET_XLSX_URL = "https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
FILE_DOWNLOAD_URL = "https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"

_tmp = tempfile.TemporaryDirectory(prefix="auction-filter-")
atexit.register(_tmp.cleanup)
_xlsx_cache: dict[str, Path] = {}

GOOGLE_SHEET = "application/vnd.google-apps.spreadsheet"
FOLDER = "application/vnd.google-apps.folder"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV = "text/csv"


class TabNotFound(KeyError):
    pass


@dataclass
class DriveFile:
    id: str
    name: str
    mime: str


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "auction-filter"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


# ---------- Drive folders ----------

def list_folder(folder_id: str) -> list[DriveFile]:
    """List the files in a link-shared Drive folder (subfolders are not included)."""
    page = _get(FOLDER_URL.format(folder_id=folder_id)).decode("utf-8")
    if "flip-entries" not in page:
        raise RuntimeError(
            f"Could not read Drive folder {folder_id}. Make sure it is shared as "
            "'Anyone with the link can view'."
        )
    return [f for f in parse_folder_html(page) if f.mime != FOLDER]


def parse_folder_html(page: str) -> list[DriveFile]:
    files = []
    for entry in re.split(r'<div class="flip-entry" ', page)[1:]:
        fid = re.search(r'id="entry-([^"]+)"', entry)
        name = re.search(r'<div class="flip-entry-title">(.*?)</div>', entry, re.S)
        mime = re.search(r'/type/([^"]+)"', entry)
        if fid and name:
            files.append(DriveFile(fid.group(1), html.unescape(name.group(1)).strip(),
                                   mime.group(1) if mime else ""))
    return files


def read_drive_file(f: DriveFile, tab: str) -> list[list[str]]:
    """Read one tab from a Drive file: a Google Sheet, an uploaded .xlsx, or a .csv."""
    if f.mime == GOOGLE_SHEET:
        return fetch_tab(f.id, tab)
    if f.mime in (XLSX, CSV) or f.name.lower().endswith((".xlsx", ".csv")):
        suffix = ".csv" if (f.mime == CSV or f.name.lower().endswith(".csv")) else ".xlsx"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / f"download{suffix}"
            p.write_bytes(_get(FILE_DOWNLOAD_URL.format(file_id=f.id)))
            return read_file(str(p), tab)
    raise TabNotFound(f"'{f.name}' is not a spreadsheet (type {f.mime or 'unknown'})")


# ---------- Google Sheets ----------

def sheet_tabs(sheet_id: str) -> dict[str, str]:
    """Return {tab name: gid} for a link-shared Google Sheet."""
    page = _get(SHEET_TABS_URL.format(sheet_id=sheet_id)).decode("utf-8")
    tabs = parse_tab_list(page)
    if not tabs:
        raise RuntimeError(
            f"Could not read Google Sheet {sheet_id}. Make sure it is shared as "
            "'Anyone with the link can view'."
        )
    return tabs


def parse_tab_list(page: str) -> dict[str, str]:
    tabs = {}
    for m in re.finditer(r'\{name: "((?:[^"\\]|\\.)*)", pageUrl: "[^"]*?gid=(\d+)', page):
        tabs[_js_unescape(m.group(1))] = m.group(2)
    return tabs


def _js_unescape(s: str) -> str:
    """Undo JavaScript string escapes (\\/, \\x26, \\u00e9, \\") without mangling other text."""
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), s)
    return re.sub(r"\\(.)", r"\1", s)


def fetch_tab(sheet_id: str, tab: str) -> list[list[str]]:
    """Download one tab as rows of strings. Raises TabNotFound if the tab doesn't exist.

    Two Google quirks are handled here:
    * The CSV export silently returns the FIRST tab for an unknown tab name, so the tab is
      looked up by exact name first and downloaded by its internal id (gid).
    * The CSV export blanks any cell whose type doesn't match the rest of its column, e.g.
      text notes like "$44-ISH" or "NO EST" in a money column. The CSV is still the main
      source (it formats numbers/dates exactly as displayed), but those blanks are filled
      from the full .xlsx download of the same sheet.
    """
    tabs = sheet_tabs(sheet_id)
    match = next(((name, gid) for name, gid in tabs.items()
                  if name.strip().upper() == tab.strip().upper()), None)
    if match is None:
        raise TabNotFound(f"No tab named '{tab}'. Tabs in this sheet: {', '.join(tabs)}")
    real_name, gid = match
    text = _get(TAB_CSV_URL.format(sheet_id=sheet_id, gid=gid)).decode("utf-8")
    if text.lstrip().startswith("<"):
        raise RuntimeError(f"Google returned a web page instead of data for tab '{tab}'.")
    csv_rows = parse_csv(text)

    try:
        xlsx_rows = read_file(str(_sheet_xlsx(sheet_id)), real_name)
    except Exception as e:  # network trouble etc.: the CSV alone is still usable
        print(f"  WARNING: could not download the full .xlsx to recover dropped cells ({e}); "
              "some text notes may be missing")
        return csv_rows
    rows, filled, problem = fill_blanks(csv_rows, xlsx_rows)
    if problem:
        print(f"  WARNING: {problem}; using the CSV export only, so some text notes may be missing")
    elif filled:
        print(f"  recovered {filled} cells that Google's CSV export dropped")
    return rows


def _sheet_xlsx(sheet_id: str) -> Path:
    """Download a Google Sheet as .xlsx once per run (shared by all tabs)."""
    if sheet_id not in _xlsx_cache:
        p = Path(_tmp.name) / f"{sheet_id}.xlsx"
        p.write_bytes(_get(SHEET_XLSX_URL.format(sheet_id=sheet_id)))
        _xlsx_cache[sheet_id] = p
    return _xlsx_cache[sheet_id]


ERROR_VALUES = {"#VALUE!", "#N/A", "#REF!", "#DIV/0!", "#NAME?", "#NUM!", "#NULL!", "#ERROR!"}


def fill_blanks(csv_rows: list[list[str]], xlsx_rows: list[list[str]]) -> tuple[list[list[str]], int, str | None]:
    """Fill cells that are blank in csv_rows from the same cell in xlsx_rows.

    Rows are paired in order after skipping fully blank rows; columns are paired by header name.
    Returns (rows, cells filled, problem). If the two don't line up row-for-row, nothing is
    filled and problem explains why, so data from different rows can never be mixed.
    """
    norm = lambda h: " ".join(h.split()).upper()
    if not csv_rows or not xlsx_rows:
        return csv_rows, 0, None
    ch, xh = [norm(h) for h in csv_rows[0]], [norm(h) for h in xlsx_rows[0]]
    xpos: dict[str, int] = {}
    for i, h in enumerate(xh):
        if h and h not in xpos:
            xpos[h] = i
    cols = [(i, xpos[h]) for i, h in enumerate(ch) if h in xpos and ch.index(h) == i]

    nonblank = lambda r: any(c.strip() for c in r)
    cdata = [r for r in csv_rows[1:] if nonblank(r)]
    xdata = [r for r in xlsx_rows[1:] if nonblank(r)]
    if len(cdata) != len(xdata):
        return csv_rows, 0, f"CSV and .xlsx downloads have different row counts ({len(cdata)} vs {len(xdata)})"

    # Text cells must be identical in both downloads; if not, the rows don't line up.
    get = lambda r, i: r[i] if i < len(r) else ""
    for n, (cr, xr) in enumerate(zip(cdata, xdata), start=1):
        for ci, xi in cols:
            cv, xv = get(cr, ci).strip(), get(xr, xi).strip()
            if (cv and xv and xv not in ERROR_VALUES and not _looks_numeric(xv)
                    and " ".join(cv.split()) != " ".join(xv.split())):
                return csv_rows, 0, f"CSV and .xlsx downloads don't line up (data row {n}, column {ch[ci]})"

    filled = 0
    out = [list(csv_rows[0])]
    for cr, xr in zip(cdata, xdata):
        row = list(cr) + [""] * (len(ch) - len(cr))
        for ci, xi in cols:
            xv = get(xr, xi)
            if not row[ci].strip() and xv.strip() and xv.strip() not in ERROR_VALUES:
                row[ci] = xv
                filled += 1
        out.append(row)
    return out, filled, None


def _looks_numeric(v: str) -> bool:
    """Numbers, dates and times: their formatting can legitimately differ between downloads."""
    return bool(re.fullmatch(
        r"[-$(]*[\d,.]+%?\)?|\d{1,2}[-/][A-Za-z\d]{1,3}[-/]\d{2,4}|\d{1,2}:\d{2}( ?[AaPp][Mm])?", v))


# ---------- Local files ----------

EXCEL_BAD_TAB_CHARS = re.compile(r"[\\/?*\[\]:]")


def excel_tab_name(name: str) -> str:
    """Tab name as Excel stores it, for matching: Excel can't hold \\ / ? * [ ] : in a tab name,
    so Google's .xlsx download turns 'PENDING/UNKNOWN' into 'PENDINGUNKNOWN'."""
    return EXCEL_BAD_TAB_CHARS.sub("", name).strip().upper()


def read_file(path: str, sheet: str | None = None) -> list[list[str]]:
    """Read a local .csv or .xlsx file (optionally a named sheet) as rows of strings."""
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig") as f:
            return parse_csv(f.read())
    from openpyxl import load_workbook

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # openpyxl complains about odd cell formats; harmless
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            if sheet:
                names = {excel_tab_name(n): n for n in wb.sheetnames}
                if excel_tab_name(sheet) not in names:
                    raise TabNotFound(f"No tab named '{sheet}'. Tabs in this file: {', '.join(wb.sheetnames)}")
                ws = wb[names[excel_tab_name(sheet)]]
            else:
                ws = wb.worksheets[0]
            rows = [[_cell_text(c.value, getattr(c, "number_format", "General")) for c in r]
                    for r in ws.iter_rows()]
        finally:
            wb.close()
    return _trim(rows)


def _cell_text(v, fmt: str = "General") -> str:
    """Render an .xlsx cell value roughly the way Google Sheets displays it."""
    fmt = fmt or "General"
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, str):
        return v
    if isinstance(v, time):
        return v.strftime("%I:%M %p").lstrip("0")
    if isinstance(v, datetime) and v.date() == date(1899, 12, 30):
        return v.strftime("%I:%M %p").lstrip("0")  # Excel time-only value
    if isinstance(v, (datetime, date)):
        return f"{v.day}-{v:%b-%y}"  # 5-Nov-26, matching Google's display
    if isinstance(v, (int, float)):
        if "$" in fmt:
            return f"-${-v:,.2f}" if v < 0 else f"${v:,.2f}"
        if "%" in fmt:
            return f"{v * 100:g}%"
        if re.fullmatch(r"0+", fmt) and float(v).is_integer():
            return str(int(v)).zfill(len(fmt))  # e.g. ID 006381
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
