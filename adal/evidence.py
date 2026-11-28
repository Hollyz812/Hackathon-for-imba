"""Evidence construction and verification (CLAUDE.md §10)."""
from __future__ import annotations

from typing import Iterable, Optional

from .models import FLAG_ORDER, FLAGS, MATCH_STATUSES, PRICE_KINDS, RISKS, SCHEMES, SCOPES


def text_ev(flag: str, quote: str) -> dict:
    return {"flag": flag, "type": "text", "quote": quote}


def registry_ev(flag: str, complex_id: str, source_ref: Optional[str], field: str, value: Optional[str]) -> dict:
    return {"flag": flag, "type": "registry", "complex_id": complex_id, "source_ref": source_ref or None,
            "field": field, "value": value}


def lookup_ev(keys: dict) -> dict:
    return {"flag": "unknown_object", "type": "lookup", "keys": keys, "match_status": "not_found"}


def calc_ev(a) -> dict:
    return {"flag": "price_anomaly", "type": "calculation", "price_kzt": a.price_kzt, "area_m2": a.area_m2,
            "price_per_m2": round(a.price_per_m2, 2), "median_kzt_m2": a.median_kzt_m2,
            "district_id": a.district_id, "month": a.month}


_TYPE_RANK = {"text": 0, "registry": 1, "lookup": 2, "calculation": 3}
_FLAG_RANK = {f: i for i, f in enumerate(FLAG_ORDER)}


def order(evs: Iterable[dict]) -> list[dict]:
    """Text quotes for the payment schemes first, then registry/lookup/calculation (DEMO-01 order)."""
    def key(e):
        grp = 0 if (e["flag"] in SCHEMES and e["type"] == "text") else 1
        return (grp, _FLAG_RANK.get(e["flag"], 99), _TYPE_RANK.get(e["type"], 9))
    return sorted(evs, key=key)


# ------------------------------------------------------------------ validation
REQUIRED_TYPES = {
    "no_permit": {"registry"}, "completed": {"registry"}, "unknown_object": {"lookup"},
    "price_anomaly": {"calculation"}, "developer_mismatch": {"registry", "text"},
    **{s: {"text"} for s in SCHEMES},
}


def check_prediction(pred: dict, text: Optional[str]) -> list[str]:
    errs = []
    lid = pred.get("listing_id")
    if pred.get("risk") not in RISKS:
        errs.append(f"{lid}: unknown risk {pred.get('risk')!r}")
    if pred.get("match_status") not in MATCH_STATUSES:
        errs.append(f"{lid}: unknown match_status {pred.get('match_status')!r}")
    if pred.get("construction_scope") not in SCOPES:
        errs.append(f"{lid}: unknown construction_scope {pred.get('construction_scope')!r}")
    if pred.get("price_kind") not in PRICE_KINDS:
        errs.append(f"{lid}: unknown price_kind {pred.get('price_kind')!r}")
    if pred.get("match_status") == "matched" and not pred.get("complex_id"):
        errs.append(f"{lid}: matched without complex_id")
    if pred.get("match_status") != "matched" and pred.get("complex_id"):
        errs.append(f"{lid}: complex_id set although match_status={pred.get('match_status')}")
    flags = pred.get("flags") or []
    for f in flags:
        if f not in FLAGS:
            errs.append(f"{lid}: unknown flag {f!r}")
    evs = pred.get("evidence") or []
    have: dict[str, set] = {}
    for e in evs:
        fl = e.get("flag")
        if fl not in FLAGS:
            errs.append(f"{lid}: evidence with unknown flag {fl!r}")
        if fl not in flags:
            errs.append(f"{lid}: evidence for flag {fl!r} that is not in flags")
        have.setdefault(fl, set()).add(e.get("type"))
        if e.get("type") == "text":
            q = e.get("quote")
            if not q or text is None or q not in text:
                errs.append(f"{lid}: quote is not an exact substring of text: {q!r}")
    for f in flags:
        need = REQUIRED_TYPES.get(f, set())
        if not need <= have.get(f, set()):
            errs.append(f"{lid}: flag {f!r} lacks evidence of type {sorted(need - have.get(f, set()))}")
    return errs
