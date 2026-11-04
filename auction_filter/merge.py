"""Combine this week's data with everything seen before, and remove duplicate properties.

A "table" here is a header row plus data rows (lists of strings), the same shape fetch.py returns.

Duplicates are rows whose key columns (default ADDRESS + ZIP) match after normalizing case,
spacing and punctuation. The row with the latest SALE DATE wins; on a tie (or when dates are
missing), the row from the later table wins, so freshly imported data beats the history file.
"""
import csv
import re
from datetime import date, datetime
from pathlib import Path

DATE_FORMATS = ("%d-%b-%y", "%d-%b-%Y", "%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S")


def norm_header(h: str) -> str:
    return " ".join(str(h).split()).upper()


def parse_date(value: str) -> date | None:
    v = " ".join(str(value or "").split())
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def months_before(day: date, months: int) -> date:
    """Same calendar day N months earlier (clamped to month end, e.g. Oct 31 - 8 months = Feb 28/29)."""
    y, m = divmod(day.year * 12 + (day.month - 1) - months, 12)
    m += 1
    for d in (day.day, 30, 29, 28):
        try:
            return date(y, m, d)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def drop_old(rows: list[dict], date_column: str, cutoff: date) -> tuple[list[dict], int, int]:
    """Drop rows whose date is before cutoff. Rows with a blank/unreadable date are kept.
    Returns (kept rows, number dropped, number kept without a readable date)."""
    date_column = norm_header(date_column)
    kept, dropped, undated = [], 0, 0
    for row in rows:
        d = parse_date(row.get(date_column, ""))
        if d is None:
            undated += 1
            kept.append(row)
        elif d < cutoff:
            dropped += 1
        else:
            kept.append(row)
    return kept, dropped, undated


def key_part(column: str, value: str) -> str:
    v = str(value or "").upper()
    if "ZIP" in column:
        m = re.search(r"\d{5}", v)
        return m.group(0) if m else ""
    v = re.sub(r"[^\w\s]", " ", v)  # "123 N. Main St." == "123 N MAIN ST"
    return " ".join(v.split())


def combine(tables: list[list[list[str]]]) -> tuple[list[str], list[dict]]:
    """Merge tables that may have different/reordered columns. Unnamed columns are dropped."""
    header: list[str] = []
    rows: list[dict] = []
    for table in tables:
        if not table:
            continue
        names = [norm_header(h) for h in table[0]]
        for n in names:
            if n and n not in header:
                header.append(n)
        for raw in table[1:]:
            if not any(str(c).strip() for c in raw):
                continue
            rows.append({n: v for n, v in zip(names, raw) if n})
    return header, rows


def dedupe(rows: list[dict], key_columns: list[str], date_column: str) -> tuple[list[dict], int]:
    """Return (unique rows in first-seen order, number of duplicates removed)."""
    key_columns = [norm_header(c) for c in key_columns]
    date_column = norm_header(date_column)
    winners: dict[tuple, dict] = {}
    order: list = []
    for row in rows:
        key = tuple(key_part(c, row.get(c, "")) for c in key_columns)
        if not key[0]:
            # No address: only an exact copy of the whole row counts as a duplicate.
            key = ("__exact__",) + tuple(sorted((k, str(v).strip()) for k, v in row.items() if str(v).strip()))
        current = winners.get(key)
        if current is None:
            winners[key] = row
            order.append(key)
            continue
        new_d, cur_d = parse_date(row.get(date_column, "")), parse_date(current.get(date_column, ""))
        if cur_d is None or (new_d is not None and new_d >= cur_d):
            winners[key] = row
    unique = [winners[k] for k in order]
    return unique, len(rows) - len(unique)


def to_table(header: list[str], rows: list[dict]) -> list[list[str]]:
    return [header] + [[r.get(h, "") for h in header] for r in rows]


def load_history(path: str | Path) -> list[list[str]]:
    p = Path(path)
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


def save_history(path: str | Path, table: list[list[str]]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(table)
    tmp.replace(p)  # atomic swap so a crash never leaves a half-written history
