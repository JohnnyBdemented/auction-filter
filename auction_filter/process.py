"""Apply a tab's rule to its rows and split them into output groups."""
from dataclasses import dataclass, field

from .rules import FAILED, NEEDS_DATA, QUALIFIED, SpreadRule, find_column


@dataclass
class TabResult:
    name: str
    header: list[str]
    kept: list[list] = field(default_factory=list)
    needs_data: list[list] = field(default_factory=list)  # only used when missing_data="separate"
    counts: dict[str, int] = field(default_factory=lambda: {QUALIFIED: 0, NEEDS_DATA: 0, FAILED: 0})


def process_tab(name: str, rows: list[list[str]], tab_cfg: dict) -> TabResult:
    header = rows[0]
    find_column(header, tab_cfg["debt_column"])  # fail early with a clear message
    find_column(header, tab_cfg["arv_column"])
    rule = SpreadRule(tab_cfg["debt_column"], tab_cfg["arv_column"], float(tab_cfg["min_spread"]))
    missing = tab_cfg.get("missing_data", "include")
    if missing not in ("include", "exclude", "separate"):
        raise ValueError(f"missing_data must be include/exclude/separate, got '{missing}'")

    norm_header = [" ".join(h.split()) for h in header]
    result = TabResult(name, norm_header + ["SPREAD", "SPREAD CHECK"])
    keys = {k: " ".join(k.split()) for k in (rule.debt_column, rule.arv_column)}
    rule.debt_column, rule.arv_column = keys[rule.debt_column], keys[rule.arv_column]

    for raw in rows[1:]:
        if not any(c.strip() for c in raw):
            continue  # skip fully blank rows
        row = dict(zip(norm_header, raw))
        status, spread = rule.evaluate(row)
        result.counts[status] += 1
        out = list(raw) + [spread, status]
        if status == QUALIFIED:
            result.kept.append(out)
        elif status == NEEDS_DATA:
            if missing == "include":
                result.kept.append(out)
            elif missing == "separate":
                result.needs_data.append(out)
    return result
