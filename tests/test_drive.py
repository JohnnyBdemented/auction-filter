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
    assert fetch.fetch_tab("S", "canceled") == [["ADDRESS", "DEBT"], ["1 A ST", "5"]]
    assert calls[-1].endswith("gid=333")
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


def test_folder_with_no_usable_files_fails_clearly(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "list_folder", lambda fid: [DriveFile("PDF", "notes.pdf", "application/pdf")])
    monkeypatch.setattr(cli, "read_drive_file", lambda f, tab: (_ for _ in ()).throw(TabNotFound("nope")))
    with pytest.raises(SystemExit, match="No data found"):
        cli.main(["--config", _config(tmp_path)])
