"""Google Sheet output: values, safety guard, and the CLI wiring, with a fake gspread client."""
import pytest

import auction_filter.__main__ as cli
from auction_filter import sheets
from auction_filter.fetch import GOOGLE_SHEET, DriveFile
from auction_filter.process import TabResult

H = ["ADDRESS", "ZIP", "SALE DATE", "DEBT", "ARV LOW", "ARV HIGH", "ZILLOW"]


class FakeWorksheet:
    def __init__(self, title, rows=1000, cols=26, values=None):
        self.title, self.row_count, self.col_count = title, rows, cols
        self.values = values or []
        self.calls = []

    def resize(self, rows, cols):
        self.row_count, self.col_count = rows, cols
        self.values = [r[:cols] for r in self.values[:rows]]
        self.calls.append(("resize", rows, cols))

    def update(self, values, start, value_input_option):
        assert start == "A1" and value_input_option == "RAW"
        assert len(values) <= self.row_count and all(len(r) <= self.col_count for r in values)
        for i, row in enumerate(values):
            while len(self.values) <= i:
                self.values.append([])
            self.values[i] = list(row) + self.values[i][len(row):]
        self.calls.append(("update", len(values)))

    def freeze(self, rows):
        self.frozen_rows = rows
        self.calls.append(("freeze", rows))

    def format(self, rng, fmt):
        self.calls.append(("format", rng))

    def get_all_values(self):
        return self.values


class FakeSpreadsheet:
    def __init__(self, tabs):
        self.tabs = {t.title: t for t in tabs}

    def worksheets(self):
        return list(self.tabs.values())

    def add_worksheet(self, title, rows, cols):
        ws = FakeWorksheet(title, rows, cols)
        self.tabs[title] = ws
        return ws

    def del_worksheet(self, ws):
        del self.tabs[ws.title]


class FakeClient:
    def __init__(self, sheet):
        self.sheet, self.opened = sheet, []

    def open_by_key(self, key):
        self.opened.append(key)
        return self.sheet


def _result():
    res = TabResult("CANCELED", ["ADDRESS", "DEBT", "ARV HIGH", "ARV SOURCE", "SPREAD", "SPREAD CHECK"])
    res.kept = [["1 A ST", "$100,000", 400000, "WP", 300000, "QUALIFIED"],
                ["2 B ST", "", None, None, None, "NEEDS DATA"]]
    return res


def test_table_values_converts_money_and_blanks():
    v = sheets.table_values(_result())
    assert v[0][0] == "ADDRESS"
    assert v[1] == ["1 A ST", 100000, 400000, "WP", 300000, "QUALIFIED"]
    assert v[2] == ["2 B ST", "", "", "", "", "NEEDS DATA"]


def test_new_sheet_gets_tab_and_blank_sheet1_removed():
    sh = FakeSpreadsheet([FakeWorksheet("Sheet1")])
    url = sheets.write_google_sheet([_result()], "OUT", {}, client=FakeClient(sh))
    assert url.endswith("/OUT")
    assert list(sh.tabs) == ["CANCELED"]
    ws = sh.tabs["CANCELED"]
    assert ws.values[1][:2] == ["1 A ST", 100000]
    assert (ws.row_count, ws.col_count) == (3, 6)
    assert ws.frozen_rows == 1  # header row stays visible
    assert ("format", "B2:B3") in ws.calls and ("format", "E2:E3") in ws.calls  # DEBT, SPREAD as $


def test_rerun_replaces_old_rows_without_emptying_first():
    old = FakeWorksheet("CANCELED", rows=50, cols=8,
                        values=[["OLD"] * 8 for _ in range(50)])
    sh = FakeSpreadsheet([old])
    sheets.write_google_sheet([_result()], "OUT", {}, client=FakeClient(sh))
    assert old.values == sheets.table_values(_result())  # last week's extra rows/cols are gone
    kinds = [c[0] for c in old.calls]
    assert kinds.index("update") < kinds.index("resize", kinds.index("update"))  # write, then trim
    assert not any(c[0] == "clear" for c in old.calls)


def test_refuses_to_write_to_a_source():
    with pytest.raises(sheets.SheetWriteRefused):
        sheets.check_not_a_source("SRC", {"SRC", "X"})


def _config(tmp_path, output_sheet_id, folder_extra=""):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'''
drive_folder_id = "FOLDER"
output = "{(tmp_path / 'out.xlsx').as_posix()}"
data_dir = "{(tmp_path / 'data').as_posix()}"
output_sheet_id = "{output_sheet_id}"
protected_sheet_ids = ["ORIGINAL"]
[[tabs]]
name = "CANCELED"
debt_column = "DEBT"
arv_column = "ARV HIGH"
min_spread = 80000
missing_data = "include"
''')
    return str(cfg)


ROWS = [H, ["1 A ST", "97001", "1-Nov-26", "$100,000", "", "$200,000", ""],   # spread 100K: in
        ["2 B ST", "97002", "1-Nov-26", "$100,000", "", "$170,000", ""],      # spread 70K: out
        ["3 C ST", "97003", "1-Nov-26", "", "", "", ""]]                      # no data: in, flagged


def _fake_folder(monkeypatch, files):
    monkeypatch.setattr(cli, "list_folder", lambda fid: files)
    monkeypatch.setattr(cli, "read_drive_file", lambda f, tab: ROWS)


def test_cli_writes_sheet_with_80k_rule(monkeypatch, tmp_path):
    _fake_folder(monkeypatch, [DriveFile("W1", "Auction List - 2026-12-10", GOOGLE_SHEET)])
    sh = FakeSpreadsheet([FakeWorksheet("Sheet1")])
    written = {}
    real_write = sheets.write_google_sheet

    def fake_write(results, sid, creds, client=None):
        written["sid"] = sid
        return real_write(results, sid, creds, client=FakeClient(sh))

    monkeypatch.setattr(sheets, "write_google_sheet", fake_write)
    monkeypatch.setenv(sheets.CREDENTIALS_ENV, '{"type": "service_account"}')
    assert cli.main(["--config", _config(tmp_path, "OUT"), "--today", "2026-12-10", "--require-sheet"]) == 0
    assert written["sid"] == "OUT"
    vals = sh.tabs["CANCELED"].values
    addresses = [r[0] for r in vals[1:]]
    assert addresses == ["1 A ST", "3 C ST"]
    assert vals[0][-1] == "SPREAD CHECK" and vals[1][-1] == "QUALIFIED" and vals[2][-1] == "NEEDS DATA"


@pytest.mark.parametrize("bad", ["W1", "ORIGINAL"])
def test_cli_refuses_output_that_is_a_source(monkeypatch, tmp_path, bad):
    _fake_folder(monkeypatch, [DriveFile("W1", "Auction List - 2026-12-10", GOOGLE_SHEET)])
    monkeypatch.setenv(sheets.CREDENTIALS_ENV, '{"type": "service_account"}')
    monkeypatch.setattr(sheets, "write_google_sheet",
                        lambda *a, **k: pytest.fail("must not write to a source sheet"))
    with pytest.raises(sheets.SheetWriteRefused):
        cli.main(["--config", _config(tmp_path, bad), "--today", "2026-12-10"])


def test_require_sheet_fails_without_credentials(monkeypatch, tmp_path):
    _fake_folder(monkeypatch, [DriveFile("W1", "Auction List - 2026-12-10", GOOGLE_SHEET)])
    monkeypatch.delenv(sheets.CREDENTIALS_ENV, raising=False)
    with pytest.raises(SystemExit, match="not set"):
        cli.main(["--config", _config(tmp_path, "OUT"), "--today", "2026-12-10", "--require-sheet"])
    # Without --require-sheet it still finishes (local runs without a key).
    assert cli.main(["--config", _config(tmp_path, "OUT"), "--today", "2026-12-10"]) == 0


def test_folder_order_uses_date_in_name_with_no_saved_state(monkeypatch, tmp_path):
    files = [DriveFile("NEW", "Auction List - 2026-12-17", GOOGLE_SHEET),
             DriveFile("OLD", "Auction List - 2026-12-10", GOOGLE_SHEET),
             DriveFile("MANUAL", "Copy of Auction List", GOOGLE_SHEET)]
    monkeypatch.setattr(cli, "list_folder", lambda fid: files)
    ordered = cli.folder_files_oldest_first("FOLDER", tmp_path / "fresh")
    assert [f.id for f in ordered] == ["MANUAL", "OLD", "NEW"]
