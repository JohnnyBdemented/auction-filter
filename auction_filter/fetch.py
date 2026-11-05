"""Read data from link-shared Google Drive folders and Sheets, and from local files.

Everything here works without a Google login, as long as the folder/sheet is shared as
"Anyone with the link can view".
"""
import csv
import html
import io
import re
import tempfile
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

FOLDER_URL = "https://drive.google.com/embeddedfolderview?id={folder_id}"
SHEET_TABS_URL = "https://docs.google.com/spreadsheets/d/{sheet_id}/htmlview"
TAB_CSV_URL = "https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&gid={gid}"
FILE_DOWNLOAD_URL = "https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"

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

    (Google's CSV export silently returns the FIRST tab for an unknown tab name, so the tab
    is looked up by its exact name first and then downloaded by its internal id.)
    """
    tabs = sheet_tabs(sheet_id)
    match = next((gid for name, gid in tabs.items() if name.strip().upper() == tab.strip().upper()), None)
    if match is None:
        raise TabNotFound(f"No tab named '{tab}'. Tabs in this sheet: {', '.join(tabs)}")
    text = _get(TAB_CSV_URL.format(sheet_id=sheet_id, gid=match)).decode("utf-8")
    if text.lstrip().startswith("<"):
        raise RuntimeError(f"Google returned a web page instead of data for tab '{tab}'.")
    return parse_csv(text)


# ---------- Local files ----------

def read_file(path: str, sheet: str | None = None) -> list[list[str]]:
    """Read a local .csv or .xlsx file (optionally a named sheet) as rows of strings."""
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig") as f:
            return parse_csv(f.read())
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet:
            names = {n.strip().upper(): n for n in wb.sheetnames}
            if sheet.strip().upper() not in names:
                raise TabNotFound(f"No tab named '{sheet}'. Tabs in this file: {', '.join(wb.sheetnames)}")
            ws = wb[names[sheet.strip().upper()]]
        else:
            ws = wb.worksheets[0]
        rows = [[_cell_text(v) for v in r] for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
    return _trim(rows)


def _cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, time):
        return v.strftime("%I:%M %p").lstrip("0")
    if isinstance(v, datetime) and v.time() != time(0) and v.date() == date(1899, 12, 30):
        return v.strftime("%I:%M %p").lstrip("0")  # Excel time-only value
    if isinstance(v, (datetime, date)):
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
