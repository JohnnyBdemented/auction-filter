from datetime import datetime, time

import pytest
from openpyxl import Workbook, load_workbook

from auction_filter import __main__ as cli
from auction_filter import fetch
from auction_filter.fetch import DriveFile, TabNotFound

FOLDER_HTML = """<div class="flip-entries">
<div class="flip-entry" id="entry-SHEET1" tabindex="0" role="link"><div class="flip-entry-info">
<a href="https://docs.google.com/spreadsheets/d/SHEET1/edit"><div class="flip-entry-list-icon">
<img src="https://drive-thirdparty.googleusercontent.com/16/type/application/vnd.google-apps.spreadsheet" alt=""/></div>
<div class="flip-entry-title">Copy of Auction List - Oregon / SW Washington</div></a></div></div>
<div class="flip-entry" id="entry-XLSX1" tabindex="0" role="link"><div class="flip-entry-info">
<a href="x"><div class="flip-entry-list-icon"><img src="https://drive-thirdparty.googleusercontent.com/16/type/application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" alt=""/></div>
<div class="flip-entry-title">Copy of Auction List &amp; more.xlsx</div></a></div></div>
<div class="flip-entry" id="entry-SUB1" tabindex="0" role="link"><div class="flip-entry-info">
<a href="x"><div class="flip-entry-list-icon"><img src="https://drive-thirdparty.googleusercontent.com/16/type/application/vnd.google-apps.folder" alt=""/></div>
<div class="flip-entry-title">old stuff</div></a></div></div>
</div>"""

TABS_HTML = ('items.push({name: "ACTIVE", pageUrl: "https:\\/\\/docs.google.com\\/x\\/htmlview\\/sheet?headers\\x3dtrue&gid=111", id: "111"});'
             'items.push({name: "PENDING\\/UNKNOWN", pageUrl: "https:\\/\\/x?headers\\x3dtrue&gid=222", id: "222"});'
             'items.push({name: "CANCELED", pageUrl: "https:\\/\\/x?headers\\x3dtrue&gid=333", id: "333"});')


def test_parse_folder_html():
    files = fetch.parse_folder_html(FOLDER_HTML)
    assert [(f.id, f.name) for f in files] == [
        ("SHEET1", "Copy of Auction List - Oregon / SW Washington"),
        ("XLSX1", "Copy of Auction List & more.xlsx"),
        ("SUB1", "old stuff"),
    ]
    assert files[0].mime == fetch.GOOGLE_SHEET and files[1].mime == fetch.XLSX


def test_list_folder_skips_subfolders_and_errors_when_private(monkeypatch):
    monkeypatch.setattr(fetch, "_get", lambda url: FOLDER_HTML.encode())
    assert [f.id for f in fetch.list_folder("F")] == ["SHEET1", "XLSX1"]
    monkeypatch.setattr(fetch, "_get", lambda url: b"<html>Sign in</html>")
    with pytest.raises(RuntimeError, match="Anyone with the link"):
        fetch.list_folder("F")


def test_parse_tab_list_unescapes_names():
    assert fetch.parse_tab_list(TABS_HTML) == {"ACTIVE": "111", "PENDING/UNKNOWN": "222", "CANCELED": "333"}


def test_fetch_tab_uses_gid_and_rejects_unknown_tab(monkeypatch):
    calls = []

    def fake_get(url):
        calls.append(url)
        return TABS_HTML.encode() if "htmlview" in url else b'"ADDRESS","DEBT"\n"1 A ST","5"\n'

    monkeypatch.setattr(fetch, "_get", fake_get)
    monkeypatch.setattr(fetch, "_xlsx_cache", {})
    # (the .xlsx download here isn't a real workbook, so it falls back to the CSV alone)
    assert fetch.fetch_tab("S", "canceled") == [["ADDRESS", "DEBT"], ["1 A ST", "5"]]
    assert any(c.endswith("gid=333") for c in calls)
    # Google would silently return the first tab for this; we must refuse instead.
    with pytest.raises(TabNotFound, match="ACTIVE, PENDING/UNKNOWN, CANCELED"):
        fetch.fetch_tab("S", "SOLD")


def test_read_xlsx_missing_tab_and_time_cells(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "CANCELED"
    ws.append(["SALE DATE", "SALE TIME"])
    ws.append([datetime(2026, 6, 26), time(11, 0)])
    p = tmp_path / "w.xlsx"
    wb.save(p)
    assert fetch.read_file(str(p), "canceled") == [["SALE DATE", "SALE TIME"], ["26-Jun-26", "11:00 AM"]]
    with pytest.raises(TabNotFound):
        fetch.read_file(str(p), "SOLD")


def test_cell_text_formats():
    assert fetch._cell_text(224700, '"$"#,##0.00') == "$224,700.00"
    assert fetch._cell_text(-5, '"$"#,##0.00') == "-$5.00"
    assert fetch._cell_text(6381, "000000") == "006381"
    assert fetch._cell_text(datetime(2026, 11, 5)) == "5-Nov-26"
    assert fetch._cell_text(datetime(1899, 12, 30, 14, 0)) == "2:00 PM"
    assert fetch._cell_text(97426.0) == "97426"
    assert fetch._cell_text("$44-ISH", '"$"#,##0.00') == "$44-ISH"


def test_fill_blanks_recovers_text_the_csv_dropped():
    csv_rows = [["ADDRESS", "DEBT", "ZILLOW"],
                ["1 A ST", "", "$500,000.00"],
                ["2 B ST", "$100,000.00", ""]]
    xlsx_rows = [["ADDRESS", "ZILLOW", "DEBT"],          # different column order is fine
                 ["", "", ""],                          # blank rows are skipped
                 ["1 A ST", "$500,000.00", "$44-ISH"],
                 ["2 B ST", "NO EST", "$100,000.00"]]
    rows, filled, problem = fetch.fill_blanks(csv_rows, xlsx_rows)
    assert problem is None and filled == 2
    assert rows == [["ADDRESS", "DEBT", "ZILLOW"],
                    ["1 A ST", "$44-ISH", "$500,000.00"],
                    ["2 B ST", "$100,000.00", "NO EST"]]


def test_fill_blanks_refuses_when_rows_dont_line_up():
    csv_rows = [["ADDRESS", "DEBT"], ["1 A ST", ""], ["2 B ST", ""]]
    shifted = [["ADDRESS", "DEBT"], ["2 B ST", "$9"], ["1 A ST", "$1"]]
    rows, filled, problem = fetch.fill_blanks(csv_rows, shifted)
    assert rows == csv_rows and filled == 0 and "line up" in problem
    short = [["ADDRESS", "DEBT"], ["1 A ST", "$1"]]
    rows, filled, problem = fetch.fill_blanks(csv_rows, short)
    assert rows == csv_rows and filled == 0 and "row counts" in problem


def test_fill_blanks_skips_error_cells():
    rows, filled, _ = fetch.fill_blanks([["ADDRESS", "TS"], ["1 A ST", ""]],
                                        [["ADDRESS", "TS"], ["1 A ST", "#VALUE!"]])
    assert filled == 0 and rows[1] == ["1 A ST", ""]
    # An error cell in the .xlsx where the CSV has a value is not a misalignment.
    rows, filled, problem = fetch.fill_blanks([["ADDRESS", "TS", "DEBT"], ["1 A ST", "1831630095", ""]],
                                              [["ADDRESS", "TS", "DEBT"], ["1 A ST", "#VALUE!", "$44-ISH"]])
    assert problem is None and filled == 1 and rows[1] == ["1 A ST", "1831630095", "$44-ISH"]


def test_fetch_tab_recovers_from_real_xlsx(monkeypatch, tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "CANCELED"
    ws.append(["ADDRESS", "DEBT"])
    ws.append(["1 A ST", "$44-ISH"])
    xp = tmp_path / "s.xlsx"
    wb.save(xp)

    def fake_get(url):
        if "htmlview" in url:
            return TABS_HTML.encode()
        if "format=xlsx" in url:
            return xp.read_bytes()
        return b'"ADDRESS","DEBT"\n"1 A ST",""\n'

    monkeypatch.setattr(fetch, "_get", fake_get)
    monkeypatch.setattr(fetch, "_xlsx_cache", {})
    assert fetch.fetch_tab("S2", "CANCELED") == [["ADDRESS", "DEBT"], ["1 A ST", "$44-ISH"]]


H = ["ADDRESS", "ZIP", "SALE DATE", "DEBT", "ARV LOW", "ARV HIGH", "ZILLOW"]


def _config(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'''
drive_folder_id = "FOLDER"
output = "{(tmp_path / 'out.xlsx').as_posix()}"
data_dir = "{(tmp_path / 'data').as_posix()}"
[[tabs]]
name = "CANCELED"
debt_column = "DEBT"
arv_column = "ARV HIGH"
min_spread = 150000
missing_data = "include"
''')
    return str(cfg)


def _out(tmp_path):
    ws = load_workbook(tmp_path / "out.xlsx")["CANCELED"]
    hdr = [c.value for c in ws[1]]
    return {r[0]: dict(zip(hdr, r)) for r in ws.iter_rows(min_row=2, values_only=True)}


def test_folder_run_newer_file_wins_and_bad_files_skipped(monkeypatch, tmp_path):
    week1 = DriveFile("W1", "Copy of Auction List", fetch.GOOGLE_SHEET)
    week2 = DriveFile("W2", "Copy of Auction List", fetch.GOOGLE_SHEET)  # same name, different file
    notes = DriveFile("PDF", "notes.pdf", "application/pdf")
    data = {
        "W1": [H, ["1 A ST", "97001", "1-Oct-26", "$100,000", "", "", ""]],           # no ARV yet
        "W2": [H, ["1 A ST", "97001", "1-Oct-26", "$100,000", "", "$400,000", ""],    # same filing, ARV added
               ["2 B ST", "97002", "1-Oct-26", "$100,000", "", "$400,000", ""]],
    }

    def fake_read(f, tab):
        if f.id not in data:
            raise TabNotFound(f"'{f.name}' is not a spreadsheet")
        return data[f.id]

    monkeypatch.setattr(cli, "read_drive_file", fake_read)

    # Run 1: only week 1 is in the folder.
    monkeypatch.setattr(cli, "list_folder", lambda fid: [week1, notes])
    assert cli.main(["--config", _config(tmp_path), "--today", "2026-11-04"]) == 0
    assert _out(tmp_path)["1 A ST"]["SPREAD CHECK"] == "NEEDS DATA"

    # Run 2: week 2 added. Drive lists it FIRST, but it arrived later, so its row must win.
    monkeypatch.setattr(cli, "list_folder", lambda fid: [week2, week1, notes])
    assert cli.main(["--config", _config(tmp_path), "--today", "2026-11-04"]) == 0
    out = _out(tmp_path)
    assert sorted(out) == ["1 A ST", "2 B ST"]
    assert out["1 A ST"]["SPREAD CHECK"] == "QUALIFIED"
    assert out["1 A ST"]["ARV HIGH"] == 400000


def test_excel_tab_name_matches_slash_tabs():
    # Google's .xlsx download drops '/' from tab names: PENDING/UNKNOWN -> PENDINGUNKNOWN.
    assert fetch.excel_tab_name("PENDING/UNKNOWN") == fetch.excel_tab_name("PendingUnknown ")
    assert fetch.excel_tab_name("CANCELED") == "CANCELED"


def test_slash_tab_name_runs_end_to_end(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'''
drive_folder_id = "FOLDER"
output = "{(tmp_path / 'out.xlsx').as_posix()}"
data_dir = "{(tmp_path / 'data').as_posix()}"
[[tabs]]
name = "PENDING/UNKNOWN"
debt_column = "DEBT"
arv_column = "ARV HIGH"
min_spread = 60000
missing_data = "include"
''')
    monkeypatch.setattr(cli, "list_folder", lambda fid: [DriveFile("W1", "Auction List - 2026-12-10", fetch.GOOGLE_SHEET)])
    monkeypatch.setattr(cli, "read_drive_file", lambda f, tab: [H, ["1 A ST", "97001", "1-Dec-26", "$100,000", "", "$170,000", ""]])
    assert cli.main(["--config", str(cfg), "--today", "2026-12-10"]) == 0
    ws = load_workbook(tmp_path / "out.xlsx")["PENDING-UNKNOWN"]  # Excel can't hold '/' in a tab name
    assert ws["A2"].value == "1 A ST"
    assert (tmp_path / "data" / "PENDING_UNKNOWN_history.csv").exists()


def test_folder_order_uses_date_in_name_with_no_saved_state(monkeypatch, tmp_path):
    files = [DriveFile("NEW", "Auction List - 2026-12-17", fetch.GOOGLE_SHEET),
             DriveFile("OLD", "Auction List - 2026-12-10", fetch.GOOGLE_SHEET),
             DriveFile("MANUAL", "Copy of Auction List", fetch.GOOGLE_SHEET)]
    monkeypatch.setattr(cli, "list_folder", lambda fid: files)
    ordered = cli.folder_files_oldest_first("FOLDER", tmp_path / "fresh")
    assert [f.id for f in ordered] == ["MANUAL", "OLD", "NEW"]


def test_folder_with_no_usable_files_fails_clearly(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "list_folder", lambda fid: [DriveFile("PDF", "notes.pdf", "application/pdf")])
    monkeypatch.setattr(cli, "read_drive_file", lambda f, tab: (_ for _ in ()).throw(TabNotFound("nope")))
    with pytest.raises(SystemExit, match="No data found"):
        cli.main(["--config", _config(tmp_path)])
