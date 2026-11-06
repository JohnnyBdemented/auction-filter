from openpyxl import load_workbook

from auction_filter.fetch import parse_csv
from auction_filter.output import write_workbook
from auction_filter.process import process_tab
from auction_filter.rules import FAILED, NEEDS_DATA, QUALIFIED, SpreadRule, to_number

CFG = {"debt_column": "DEBT", "arv_column": "ARV HIGH", "min_spread": 150000,
       "arv_fill": {"enabled": False}}

ROWS = [
    ["ADDRESS", "DEBT", "ARV\nHIGH"],          # header with a line break, like the real sheet
    ["1 Exactly", "$100,000.00", "$250,000.00"],  # spread == 150k -> qualifies
    ["2 Short", "$100,000.00", "$249,999.99"],    # just under -> fails
    ["3 Big", "$224,700.00", "$500,000.00"],      # qualifies
    ["4 NoArv", "$404,065.00", ""],               # missing data
    ["5 NoDebt", "", "$300,000.00"],              # missing data
    ["", "", ""],                                 # blank row -> ignored
]


def test_to_number():
    assert to_number("$1,234.56") == 1234.56
    assert to_number("") is None
    assert to_number("N/A") is None
    assert to_number("($500)") == -500


def test_rule_boundary():
    r = SpreadRule("DEBT", "ARV", 150000)
    assert r.evaluate({"DEBT": "100000", "ARV": "250000"}) == (QUALIFIED, 150000)
    assert r.evaluate({"DEBT": "100000", "ARV": "249999"})[0] == FAILED
    assert r.evaluate({"DEBT": "", "ARV": "1"}) == (NEEDS_DATA, None)


def test_include_mode():
    res = process_tab("T", ROWS, {**CFG, "missing_data": "include"})
    assert [r[0] for r in res.kept] == ["1 Exactly", "3 Big", "4 NoArv", "5 NoDebt"]
    assert res.counts == {QUALIFIED: 2, FAILED: 1, NEEDS_DATA: 2}
    assert res.header[-2:] == ["SPREAD", "SPREAD CHECK"]


def test_exclude_and_separate_modes():
    ex = process_tab("T", ROWS, {**CFG, "missing_data": "exclude"})
    assert [r[0] for r in ex.kept] == ["1 Exactly", "3 Big"]
    sep = process_tab("T", ROWS, {**CFG, "missing_data": "separate"})
    assert [r[0] for r in sep.kept] == ["1 Exactly", "3 Big"]
    assert [r[0] for r in sep.needs_data] == ["4 NoArv", "5 NoDebt"]


def test_parse_csv_trims_padding():
    rows = parse_csv('"A","B","",""\n"1","2","",""\n')
    assert rows == [["A", "B"], ["1", "2"]]


def test_workbook_output(tmp_path):
    res = process_tab("CANCELED", ROWS, {**CFG, "missing_data": "include"})
    path = write_workbook([res], str(tmp_path / "out.xlsx"))
    ws = load_workbook(path)["CANCELED"]
    assert ws.max_row == 5
    assert ws["B2"].value == 100000  # money stored as numbers, not text
    assert ws["D2"].value == 150000
    assert ws["E2"].value == QUALIFIED


def test_money_columns_wide_enough_to_display(tmp_path):
    rows = [["ADDRESS", "DEBT", "ZILLOW", "ARV HIGH", "NOTES"],
            ["1 A ST", "$1,325,000.00", "$12,450,000.00", "$15,000,000.00", "x" * 200]]
    res = process_tab("T", rows, {**CFG, "missing_data": "include"})
    ws = load_workbook(write_workbook([res], str(tmp_path / "o.xlsx")))["T"]
    hdr = [c.value for c in ws[1]]
    width = lambda name: ws.column_dimensions[chr(ord("A") + hdr.index(name))].width
    for col, shown in [("DEBT", "$1,325,000.00"), ("ZILLOW", "$12,450,000.00"),
                       ("ARV HIGH", "$15,000,000.00"), ("SPREAD", "$13,675,000.00")]:
        assert width(col) > len(shown), col  # otherwise Excel shows #####
    assert width("NOTES") <= 45  # long notes are capped
