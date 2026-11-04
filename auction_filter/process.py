"""Apply a tab's rules to its rows and split them into output groups."""
from collections import Counter
from dataclasses import dataclass, field

from .arv_fill import ArvFill
from .rules import FAILED, NEEDS_DATA, QUALIFIED, SpreadRule, find_column


@dataclass
class TabResult:
    name: str
    header: list[str]
    kept: list[list] = field(default_factory=list)
    needs_data: list[list] = field(default_factory=list)  # only used when missing_data="separate"
    counts: dict[str, int] = field(default_factory=lambda: {QUALIFIED: 0, NEEDS_DATA: 0, FAILED: 0})
    arv_sources: Counter = field(default_factory=Counter)


def _norm(s: str) -> str:
    return " ".join(s.split()).upper()


def process_tab(name: str, rows: list[list[str]], tab_cfg: dict) -> TabResult:
    header = [_norm(h) for h in rows[0]]
    find_column(header, tab_cfg["debt_column"])  # fail early with a clear message
    arv_idx = find_column(header, tab_cfg["arv_column"])
    rule = SpreadRule(_norm(tab_cfg["debt_column"]), _norm(tab_cfg["arv_column"]), float(tab_cfg["min_spread"]))
    missing = tab_cfg.get("missing_data", "include")
    if missing not in ("include", "exclude", "separate"):
        raise ValueError(f"missing_data must be include/exclude/separate, got '{missing}'")

    fill_cfg = tab_cfg.get("arv_fill", {})
    filler = None
    if fill_cfg.get("enabled", True):
        filler = ArvFill.from_config(tab_cfg["arv_column"], fill_cfg)
        for col in (filler.low_column, filler.zillow_column):
            find_column(header, col)

    # Output layout: original columns, with ARV SOURCE inserted right after ARV HIGH,
    # then SPREAD and SPREAD CHECK at the end.
    out_header = list(header)
    if filler:
        out_header.insert(arv_idx + 1, filler.source_column)
    result = TabResult(name, out_header + ["SPREAD", "SPREAD CHECK"])
    col_pos = {h: i for i, h in enumerate(header) if h}

    for raw in rows[1:]:
        if not any(c.strip() for c in raw):
            continue  # skip fully blank rows
        out = list(raw)
        row = dict(zip(header, raw))
        source = None
        if filler:
            changes = filler.apply(row)
            source = changes.pop(filler.source_column)
            for col, value in changes.items():
                out[col_pos[col]] = value
                row[col] = str(value)
            result.arv_sources[source or "(none)"] += 1

        status, spread = rule.evaluate(row)
        result.counts[status] += 1
        if filler:
            out.insert(arv_idx + 1, source)
        out += [spread, status]

        if status == QUALIFIED:
            result.kept.append(out)
        elif status == NEEDS_DATA:
            if missing == "include":
                result.kept.append(out)
            elif missing == "separate":
                result.needs_data.append(out)
    return result
