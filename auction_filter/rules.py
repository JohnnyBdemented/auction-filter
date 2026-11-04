"""Filtering rules applied to each row of a tab."""
import re
from dataclasses import dataclass

QUALIFIED = "QUALIFIED"
NEEDS_DATA = "NEEDS DATA"
FAILED = "FAILED"


def to_number(value: str) -> float | None:
    """Turn '$1,234.56' into 1234.56. Blank or non-numeric -> None."""
    cleaned = re.sub(r"[$,\s]", "", value or "")
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        return float(cleaned)
    except ValueError:
        return None


@dataclass
class SpreadRule:
    debt_column: str
    arv_column: str
    min_spread: float

    def evaluate(self, row: dict[str, str]) -> tuple[str, float | None]:
        """Return (status, spread). Spread = ARV - DEBT, or None if either is missing."""
        debt = to_number(row.get(self.debt_column, ""))
        arv = to_number(row.get(self.arv_column, ""))
        if debt is None or arv is None:
            return NEEDS_DATA, None
        spread = arv - debt
        return (QUALIFIED if spread >= self.min_spread else FAILED), spread


def find_column(header: list[str], name: str) -> int:
    """Case/whitespace-insensitive header lookup."""
    norm = lambda s: " ".join(s.split()).upper()
    for i, h in enumerate(header):
        if norm(h) == norm(name):
            return i
    raise KeyError(f"Column '{name}' not found. Available: {[h for h in header if h.strip()]}")
