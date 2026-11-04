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


def parse_csv(text: str) -> list[list[str]]:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return rows
    # Google pads exports with empty trailing columns; trim them off.
    width = max((max((i + 1 for i, c in enumerate(r) if c.strip()), default=0) for r in rows), default=0)
    return [(r + [""] * width)[:width] for r in rows]
