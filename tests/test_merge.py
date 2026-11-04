from datetime import date

from openpyxl import Workbook, load_workbook

from auction_filter import __main__ as cli
from auction_filter import merge
from auction_filter.fetch import read_file

H = ["ADDRESS", "ZIP", "SALE DATE", "DEBT", "ARV LOW", "ARV HIGH", "ZILLOW"]


def test_parse_date():
    assert merge.parse_date("26-Jun-26") == date(2026, 6, 26)
    assert merge.parse_date("6/26/2026") == date(2026, 6, 26)
    assert merge.parse_date("") is None
    assert merge.parse_date("TBD") is None


def test_key_normalizes_address_and_zip():
    assert merge.key_part("ADDRESS", " 123 n. Main  St.") == merge.key_part("ADDRESS", "123 N MAIN ST")
    assert merge.key_part("ZIP", "97230-1234") == "97230"


def test_dedupe_keeps_latest_sale_date():
    rows = [
        {"ADDRESS": "1 A ST", "ZIP": "97001", "SALE DATE": "26-Jun-26", "DEBT": "new"},
        {"ADDRESS": "1 a st.", "ZIP": "97001", "SALE DATE": "16-May-25", "DEBT": "old"},
        {"ADDRESS": "2 B ST", "ZIP": "97002", "SALE DATE": "1-Jan-25", "DEBT": "x"},
    ]
    unique, removed = merge.dedupe(rows, ["ADDRESS", "ZIP"], "SALE DATE")
    assert removed == 1
    assert [r["DEBT"] for r in unique] == ["new", "x"]


def test_dedupe_tie_goes_to_later_row_and_same_address_other_zip_is_distinct():
    rows = [
        {"ADDRESS": "1 A ST", "ZIP": "97001", "SALE DATE": "1-Jan-26", "ARV HIGH": ""},
        {"ADDRESS": "1 A ST", "ZIP": "97001", "SALE DATE": "1-Jan-26", "ARV HIGH": "500000"},
        {"ADDRESS": "1 A ST", "ZIP": "98001", "SALE DATE": "1-Jan-20", "ARV HIGH": "1"},
    ]
    unique, removed = merge.dedupe(rows, ["ADDRESS", "ZIP"], "SALE DATE")
    assert removed == 1
    assert [r["ARV HIGH"] for r in unique] == ["500000", "1"]


def test_dedupe_dated_row_beats_undated_and_blank_address_kept():
    rows = [
        {"ADDRESS": "1 A ST", "ZIP": "97001", "SALE DATE": "1-Jan-26", "DEBT": "dated"},
        {"ADDRESS": "1 A ST", "ZIP": "97001", "SALE DATE": "", "DEBT": "undated"},
        {"ADDRESS": "", "ZIP": "", "SALE DATE": "", "DEBT": "a"},
        {"ADDRESS": "", "ZIP": "", "SALE DATE": "", "DEBT": "b"},
        {"ADDRESS": "", "ZIP": "", "SALE DATE": "", "DEBT": "a"},  # exact copy -> removed
    ]
    unique, removed = merge.dedupe(rows, ["ADDRESS", "ZIP"], "SALE DATE")
    assert [r["DEBT"] for r in unique] == ["dated", "a", "b"]
    assert removed == 2


def test_combine_aligns_reordered_columns_and_drops_unnamed():
    t1 = [["ADDRESS", "DEBT", ""], ["1 A ST", "100", "junk"]]
    t2 = [["debt", "Address", "NEW COL"], ["200", "2 B ST", "z"]]
    header, rows = merge.combine([t1, t2])
    assert header == ["ADDRESS", "DEBT", "NEW COL"]
    assert merge.to_table(header, rows) == [header, ["1 A ST", "100", ""], ["2 B ST", "200", "z"]]


def test_read_xlsx_file(tmp_path):
    from datetime import datetime
    wb = Workbook()
    ws = wb.active
    ws.append(["ADDRESS", "ZIP", "SALE DATE", "DEBT"])
    ws.append(["1 A ST", 97001, datetime(2026, 6, 26), 100000.0])
    p = tmp_path / "w.xlsx"
    wb.save(p)
    assert read_file(str(p)) == [["ADDRESS", "ZIP", "SALE DATE", "DEBT"], ["1 A ST", "97001", "26-Jun-26", "100000"]]


def _write_config(tmp_path, extra=""):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'''
sheet_id = "TEST"
output = "{(tmp_path / 'out.xlsx').as_posix()}"
data_dir = "{(tmp_path / 'data').as_posix()}"
[[tabs]]
name = "CANCELED"
debt_column = "DEBT"
arv_column = "ARV HIGH"
min_spread = 150000
missing_data = "include"
{extra}
''')
    return cfg


def _run(monkeypatch, tmp_path, sheet_rows, extra=""):
    monkeypatch.setattr(cli, "fetch_tab", lambda sheet_id, tab: [H] + sheet_rows)
    assert cli.main(["--config", str(_write_config(tmp_path, extra))]) == 0
    ws = load_workbook(tmp_path / "out.xlsx")["CANCELED"]
    hdr = [c.value for c in ws[1]]
    return [dict(zip(hdr, r)) for r in ws.iter_rows(min_row=2, values_only=True)]


def test_week_over_week(monkeypatch, tmp_path):
    week1 = [
        ["1 A ST", "97001", "1-Jan-26", "$100,000", "", "$400,000", ""],   # qualifies
        ["2 B ST", "97002", "1-Jan-26", "$100,000", "", "$200,000", ""],   # fails
        ["2 B ST", "97002", "1-Jan-25", "$10,000", "", "$900,000", ""],    # older dup of 2 (would pass) -> removed
    ]
    out1 = _run(monkeypatch, tmp_path, week1)
    assert [r["ADDRESS"] for r in out1] == ["1 A ST"]

    # Week 2: 1 A ST vanished from the sheet (kept via history), 2 B ST refiled with
    # a later sale date and now qualifies, 3 C ST is new and qualifies via Zillow.
    week2 = [
        ["2 B ST", "97002", "1-Mar-26", "$100,000", "", "$500,000", ""],
        ["3 C ST", "97003", "1-Mar-26", "$50,000", "", "", "$300,000"],
    ]
    out2 = _run(monkeypatch, tmp_path, week2)
    by = {r["ADDRESS"]: r for r in out2}
    assert sorted(by) == ["1 A ST", "2 B ST", "3 C ST"]
    assert by["2 B ST"]["SALE DATE"] == "1-Mar-26"
    assert by["3 C ST"]["ARV SOURCE"] == "ZILLOW"

    # History holds raw (unfilled) data, one row per property.
    hist = merge.load_history(tmp_path / "data" / "CANCELED_history.csv")
    assert len(hist) - 1 == 3
    assert hist[0] == H

    # Running week 2 again changes nothing (idempotent).
    assert _run(monkeypatch, tmp_path, week2) == out2


def test_extra_file_source_merged(monkeypatch, tmp_path):
    extra_csv = tmp_path / "extra.csv"
    extra_csv.write_text("ADDRESS,ZIP,SALE DATE,DEBT,ARV HIGH\n9 Z ST,97009,1-Feb-26,1000,400000\n"
                         "1 A ST,97001,1-Feb-26,500000,1000000\n")
    rows = [["1 A ST", "97001", "1-Jan-26", "$100,000", "", "$400,000", ""]]
    out = _run(monkeypatch, tmp_path, rows,
               extra=f'extra_sources = [{{ file = "{extra_csv.as_posix()}" }}]')
    by = {r["ADDRESS"]: r for r in out}
    assert sorted(by) == ["1 A ST", "9 Z ST"]
    assert by["1 A ST"]["DEBT"] == 500000  # later sale date from the extra file won


def test_months_before():
    assert merge.months_before(date(2026, 11, 4), 8) == date(2026, 3, 4)
    assert merge.months_before(date(2026, 10, 31), 8) == date(2026, 2, 28)   # clamps to month end
    assert merge.months_before(date(2028, 10, 31), 8) == date(2028, 2, 29)   # leap year
    assert merge.months_before(date(2026, 3, 15), 8) == date(2025, 7, 15)    # crosses a year


def test_drop_old():
    rows = [
        {"SALE DATE": "3-Mar-26"},   # one day before cutoff -> dropped
        {"SALE DATE": "4-Mar-26"},   # exactly on cutoff -> kept
        {"SALE DATE": "15-Dec-26"},  # future sale -> kept
        {"SALE DATE": ""},           # unknown -> kept
        {"SALE DATE": "TBD"},        # unreadable -> kept
    ]
    kept, dropped, undated = merge.drop_old(rows, "SALE DATE", date(2026, 3, 4))
    assert [r["SALE DATE"] for r in kept] == ["4-Mar-26", "15-Dec-26", "", "TBD"]
    assert (dropped, undated) == (1, 2)


def test_age_cutoff_end_to_end_and_prunes_history(monkeypatch, tmp_path):
    rows = [
        ["1 NEW ST", "97001", "1-Oct-26", "$100,000", "", "$400,000", ""],  # recent -> kept
        ["2 OLD ST", "97002", "1-Jan-26", "$100,000", "", "$400,000", ""],  # > 8 months old -> dropped
        ["3 REF ST", "97003", "1-Jan-26", "$100,000", "", "$400,000", ""],  # old filing...
        ["3 REF ST", "97003", "1-Sep-26", "$100,000", "", "$400,000", ""],  # ...but refiled recently -> kept
    ]
    monkeypatch.setattr(cli, "fetch_tab", lambda sheet_id, tab: [H] + rows)
    cfg = _write_config(tmp_path, "max_sale_age_months = 8")
    assert cli.main(["--config", str(cfg), "--today", "2026-11-04"]) == 0
    ws = load_workbook(tmp_path / "out.xlsx")["CANCELED"]
    assert sorted(r[0] for r in ws.iter_rows(min_row=2, values_only=True)) == ["1 NEW ST", "3 REF ST"]
    hist = merge.load_history(tmp_path / "data" / "CANCELED_history.csv")
    assert sorted(r[0] for r in hist[1:]) == ["1 NEW ST", "3 REF ST"]
