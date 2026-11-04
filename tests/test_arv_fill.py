import pytest
from openpyxl import load_workbook

from auction_filter.arv_fill import ArvFill
from auction_filter.output import write_workbook
from auction_filter.process import process_tab
from auction_filter.rules import FAILED, NEEDS_DATA, QUALIFIED

CFG = {"debt_column": "DEBT", "arv_column": "ARV HIGH", "min_spread": 150000, "missing_data": "include"}

HEADER = ["ADDRESS", "DEBT", "ZILLOW", "ARV LOW", "ARV HIGH", "NOTES"]
ROWS = [
    HEADER,
    ["1 HasHigh", "$100,000.00", "$900,000.00", "$200,000.00", "$300,000.00", "a"],  # keep ARV HIGH, WP
    ["2 LowOnly", "$100,000.00", "$900,000.00", "$250,000.00", "", "b"],             # HIGH = 255,000
    ["3 Zillow", "$50,000.00", "$240,000.00", "", "", "c"],                          # LOW = 240k, HIGH = 244,800
    ["4 Nothing", "$100,000.00", "", "", "", "d"],                                   # needs data
    ["5 LowFails", "$200,000.00", "", "$300,000.00", "", "e"],                       # HIGH 306k, spread 106k -> fail
    ["6 ZillowFails", "$100,000.00", "$240,000.00", "", "", "f"],                    # HIGH 244,800, spread 144,800 -> fail
]


def by_addr(res):
    return {r[0]: dict(zip(res.header, r)) for r in res.kept}


def test_fill_rules():
    f = ArvFill.from_config("ARV HIGH", {})
    assert f.apply({"ARV HIGH": "$300,000", "ARV LOW": "1", "ZILLOW": "2"}) == {"ARV SOURCE": "WP"}
    assert f.apply({"ARV HIGH": "", "ARV LOW": "$250,000", "ZILLOW": "9"}) == {
        "ARV HIGH": 255000.0, "ARV SOURCE": "ARV LOW +2%"}
    assert f.apply({"ARV HIGH": "", "ARV LOW": "", "ZILLOW": "$240,000"}) == {
        "ARV LOW": 240000.0, "ARV HIGH": 244800.0, "ARV SOURCE": "ZILLOW"}
    assert f.apply({"ARV HIGH": "", "ARV LOW": "", "ZILLOW": ""}) == {"ARV SOURCE": ""}


def test_process_fills_and_places_source_after_arv_high():
    res = process_tab("T", ROWS, CFG)
    assert res.header == HEADER[:5] + ["ARV SOURCE", "NOTES", "SPREAD", "SPREAD CHECK"]
    rows = by_addr(res)

    assert rows["1 HasHigh"]["ARV HIGH"] == "$300,000.00"
    assert rows["1 HasHigh"]["ARV SOURCE"] == "WP"
    assert rows["1 HasHigh"]["SPREAD CHECK"] == QUALIFIED

    assert rows["2 LowOnly"]["ARV HIGH"] == 255000.0
    assert rows["2 LowOnly"]["ARV SOURCE"] == "ARV LOW +2%"
    assert rows["2 LowOnly"]["SPREAD"] == 155000.0
    assert rows["2 LowOnly"]["SPREAD CHECK"] == QUALIFIED

    assert rows["3 Zillow"]["ARV LOW"] == 240000.0
    assert rows["3 Zillow"]["ARV HIGH"] == 244800.0
    assert rows["3 Zillow"]["ARV SOURCE"] == "ZILLOW"
    assert rows["3 Zillow"]["SPREAD"] == pytest.approx(194800.0)
    assert rows["3 Zillow"]["SPREAD CHECK"] == QUALIFIED

    assert rows["4 Nothing"]["ARV SOURCE"] == ""
    assert rows["4 Nothing"]["SPREAD CHECK"] == NEEDS_DATA
    assert rows["4 Nothing"]["NOTES"] == "d"  # columns after the insert stay aligned

    assert "5 LowFails" not in rows
    assert "6 ZillowFails" not in rows
    assert res.counts == {QUALIFIED: 3, FAILED: 2, NEEDS_DATA: 1}
    assert res.arv_sources == {"WP": 1, "ARV LOW +2%": 2, "ZILLOW": 2, "(none)": 1}


def test_missing_fill_column_fails_clearly():
    with pytest.raises(KeyError, match="ZILLOW"):
        process_tab("T", [["DEBT", "ARV LOW", "ARV HIGH"], ["1", "2", ""]], CFG)


def test_filled_values_written_as_money(tmp_path):
    res = process_tab("T", ROWS, CFG)
    ws = load_workbook(write_workbook([res], str(tmp_path / "o.xlsx")))["T"]
    hdr = [c.value for c in ws[1]]
    row2 = {h: c.value for h, c in zip(hdr, ws[3])}  # 2 LowOnly
    assert row2["ARV HIGH"] == 255000
    assert ws.cell(3, hdr.index("ARV HIGH") + 1).number_format == '"$"#,##0.00'
    assert row2["ARV SOURCE"] == "ARV LOW +2%"
