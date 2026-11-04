"""Fill in missing ARV values before the spread rule runs.

Order of checks for each row:
  1. ARV HIGH already filled in  -> keep it, source = existing label ("WP")
  2. ARV HIGH blank, ARV LOW set -> ARV HIGH = ARV LOW * (1 + markup), source = from_low label
  3. No ARV at all, ZILLOW set   -> ARV LOW = ZILLOW, then ARV HIGH = ARV LOW * (1 + markup),
                                    source = zillow label ("ZILLOW")
  4. Nothing usable              -> left blank, source blank (row becomes NEEDS DATA)
"""
from dataclasses import dataclass

from .rules import to_number

DEFAULTS = {
    "low_column": "ARV LOW",
    "zillow_column": "ZILLOW",
    "markup": 0.02,
    "source_column": "ARV SOURCE",
    "label_existing": "WP",
    "label_from_low": "ARV LOW +2%",
    "label_zillow": "ZILLOW",
}


@dataclass
class ArvFill:
    high_column: str
    low_column: str
    zillow_column: str
    markup: float
    source_column: str
    label_existing: str
    label_from_low: str
    label_zillow: str

    @classmethod
    def from_config(cls, high_column: str, cfg: dict) -> "ArvFill":
        merged = {**DEFAULTS, **cfg}
        norm = lambda s: " ".join(str(s).split())
        return cls(
            high_column=norm(high_column),
            low_column=norm(merged["low_column"]),
            zillow_column=norm(merged["zillow_column"]),
            markup=float(merged["markup"]),
            source_column=norm(merged["source_column"]),
            label_existing=merged["label_existing"],
            label_from_low=merged["label_from_low"],
            label_zillow=merged["label_zillow"],
        )

    def apply(self, row: dict[str, str]) -> dict:
        """Return {column: new value} for cells to overwrite, plus the source label under source_column."""
        high = to_number(row.get(self.high_column, ""))
        low = to_number(row.get(self.low_column, ""))
        zillow = to_number(row.get(self.zillow_column, ""))

        if high is not None:
            return {self.source_column: self.label_existing}
        if low is not None:
            return {self.high_column: self._mark_up(low), self.source_column: self.label_from_low}
        if zillow is not None:
            return {
                self.low_column: zillow,
                self.high_column: self._mark_up(zillow),
                self.source_column: self.label_zillow,
            }
        return {self.source_column: ""}

    def _mark_up(self, value: float) -> float:
        return round(value * (1 + self.markup), 2)
