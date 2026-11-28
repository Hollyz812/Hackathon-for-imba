"""Input/output models (CLAUDE.md §4) and the flag/risk taxonomy."""
from __future__ import annotations

import datetime as dt
import re
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------- taxonomy
SCHEMES = ("preliminary_contract", "early_booking", "direct_installment", "share_scheme")
INDEPENDENT = ("developer_mismatch", "price_anomaly")
REGISTRY_FLAGS = ("no_permit", "completed", "unknown_object")

# Canonical order of flags in the output (matches DEMO-01: no_permit before early_booking).
FLAG_ORDER = ("no_permit", "completed", "unknown_object") + SCHEMES + INDEPENDENT
FLAGS = frozenset(FLAG_ORDER)

RISKS = ("red", "yellow", "green", "insufficient_data", "not_applicable")
MATCH_STATUSES = ("matched", "not_found", "insufficient_data")
SCOPES = ("pre_completion", "completed", "unknown")
PRICE_KINDS = ("full", "deposit", "monthly", "unknown")
CONSTRUCTION_STATUSES = ("building", "problem", "completed", "unknown")
BASIS_STATUSES = ("permit", "guarantee", "confirmed_absent", "unknown")


def sort_flags(flags) -> list[str]:
    s = set(flags)
    return [f for f in FLAG_ORDER if f in s]


# ---------------------------------------------------------------- helpers
_NUM_JUNK = re.compile(r"[\s  ₸]|тг|тенге|kzt|м2|м²|кв\.?м", re.I)


def parse_number(v: Any) -> Optional[float]:
    """Lenient number parsing: 15 000 000, '15,5', '1.5 млн' are all accepted."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower()
    if not s or s in {"null", "none", "nan", "-"}:
        return None
    mult = 1.0
    if "млрд" in s:
        mult = 1e9
    elif "млн" in s:
        mult = 1e6
    elif "тыс" in s:
        mult = 1e3
    s = re.sub(r"млрд|млн|тыс\.?", "", s)
    s = _NUM_JUNK.sub("", s)
    if s.count(",") == 1 and "." not in s:
        s = s.replace(",", ".")
    s = s.replace(",", "")
    try:
        return float(s) * mult
    except ValueError:
        return None


def parse_date(v: Any) -> Optional[dt.date]:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    try:
        return dt.datetime.fromisoformat(s).date()
    except ValueError:
        return None


# ---------------------------------------------------------------- input
class Listing(BaseModel):
    model_config = ConfigDict(extra="allow")

    listing_id: str
    source: Optional[str] = None
    date: Optional[dt.date] = None
    text: str = ""
    price_kzt: Optional[float] = None
    area_m2: Optional[float] = None
    address_raw: Optional[str] = None
    district_id: Optional[str] = None

    @field_validator("listing_id", mode="before")
    @classmethod
    def _id(cls, v):
        if v is None:
            raise ValueError("listing_id is required")
        return str(v)

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, v):
        return "" if v is None else str(v)

    @field_validator("date", mode="before")
    @classmethod
    def _date(cls, v):
        return parse_date(v)

    @field_validator("price_kzt", "area_m2", mode="before")
    @classmethod
    def _num(cls, v):
        return parse_number(v)

    @field_validator("source", "address_raw", "district_id", mode="before")
    @classmethod
    def _str(cls, v):
        if v is None:
            return None
        s = str(v).strip()
        return s or None


# ---------------------------------------------------------------- evidence
class TextEvidence(BaseModel):
    flag: str
    type: Literal["text"] = "text"
    quote: str


class RegistryEvidence(BaseModel):
    flag: str
    type: Literal["registry"] = "registry"
    complex_id: str
    source_ref: Optional[str]
    field: str
    value: Optional[str]


class LookupEvidence(BaseModel):
    flag: str
    type: Literal["lookup"] = "lookup"
    keys: dict[str, Any]
    match_status: Literal["not_found"] = "not_found"


class CalculationEvidence(BaseModel):
    flag: str
    type: Literal["calculation"] = "calculation"
    price_kzt: float
    area_m2: float
    price_per_m2: float
    median_kzt_m2: float
    district_id: str
    month: str


Evidence = Annotated[
    Union[TextEvidence, RegistryEvidence, LookupEvidence, CalculationEvidence],
    Field(discriminator="type"),
]


# ---------------------------------------------------------------- output
class Prediction(BaseModel):
    listing_id: str
    complex_id: Optional[str] = None
    match_status: Literal["matched", "not_found", "insufficient_data"]
    match_confidence: float = 0.0
    construction_scope: Literal["pre_completion", "completed", "unknown"] = "unknown"
    price_kind: Literal["full", "deposit", "monthly", "unknown"] = "unknown"
    flags: list[str] = Field(default_factory=list)
    risk: Literal["red", "yellow", "green", "insufficient_data", "not_applicable"]
    evidence: list[Evidence] = Field(default_factory=list)
    advice_ru: str = ""
    advice_kk: str = ""

    def to_json_dict(self) -> dict:
        d = self.model_dump(mode="json")
        c = d["match_confidence"]
        if float(c).is_integer():
            d["match_confidence"] = int(c)
        return d


class Label(BaseModel):
    model_config = ConfigDict(extra="allow")

    listing_id: str
    match_status: Optional[str] = None
    complex_id: Optional[str] = None
    flags: list[str] = Field(default_factory=list)
    risk: Optional[str] = None
    lang: Optional[str] = None
    source: Optional[str] = None

    @field_validator("listing_id", mode="before")
    @classmethod
    def _id(cls, v):
        return str(v)

    @field_validator("flags", mode="before")
    @classmethod
    def _flags(cls, v):
        if v is None:
            return []
        if isinstance(v, str):
            return [x.strip() for x in re.split(r"[|,;]", v) if x.strip()]
        return list(v)


def write_schemas(out_dir: str = "schemas") -> None:
    import json
    import os

    os.makedirs(out_dir, exist_ok=True)
    for name, model in (("listing", Listing), ("prediction", Prediction), ("label", Label)):
        with open(os.path.join(out_dir, f"{name}.schema.json"), "w", encoding="utf-8") as f:
            json.dump(model.model_json_schema(), f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    write_schemas()
