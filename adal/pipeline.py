"""One listing → Prediction."""
from __future__ import annotations

import datetime as dt
import traceback
from dataclasses import dataclass, field
from typing import Optional

from . import advice, engine, evidence, flags_rules
from .io import warn
from .matching import Matcher
from .models import SCHEMES, Listing, Prediction
from .price import MarketPrices, price_anomaly, price_kind
from .registry import Registry, scope_of


@dataclass
class Context:
    registry: Registry
    prices: MarketPrices
    matcher: Optional[Matcher] = None
    # listing_id → LLM hits (list of flags_rules.Hit) or None when the LLM was not used / failed
    llm_hits: dict = field(default_factory=dict)
    today: dt.date = field(default_factory=dt.date.today)

    def __post_init__(self):
        if self.matcher is None:
            self.matcher = Matcher(self.registry)


def scheme_hits(listing: Listing, ctx: Context) -> list[flags_rules.Hit]:
    """Final scheme hits: high-confidence rules ∪ LLM (if it answered) – else rules with RULE_ACCEPT."""
    rule = flags_rules.detect(listing.text)
    llm = ctx.llm_hits.get(listing.listing_id)
    if llm is None:
        return flags_rules.accepted(rule)
    out = {h.flag: h for h in rule if h.rejected is None and h.confidence >= flags_rules.HIGH_CONF}
    for h in llm:
        if h.flag in SCHEMES and h.flag not in out:
            out[h.flag] = h
    return list(out.values())


@dataclass
class State:
    """Everything `predict` computed for one listing; used to build the trace (§17.1), never written out."""
    text: str
    date: dt.date
    match: object
    row: object
    construction_status: str
    basis_status: str
    scope: str
    price_kind: str
    anomaly: object
    dev: object
    missing: list
    listing: object = None


def predict(listing: Listing, ctx: Context, hits: Optional[list] = None, match=None) -> Prediction:
    return _run(listing, ctx, hits, match)[0]


def check(listing: Listing, ctx: Context, hits: Optional[list] = None, match=None):
    """(Prediction, Trace). The prediction is identical to `predict`; the trace is built only from it."""
    from .trace import build_trace
    pred, st = _run(listing, ctx, hits, match)
    return pred, build_trace(pred, st, ctx)


def _run(listing: Listing, ctx: Context, hits: Optional[list] = None, match=None) -> tuple[Prediction, State]:
    text = listing.text or ""
    date = listing.date or ctx.today
    search_text = text + ("\n" + listing.address_raw if listing.address_raw else "")

    m = match if match is not None else ctx.matcher.match(search_text)
    row = ctx.registry.active(m.complex_id, date) if m.status == "matched" else None
    cstatus = row.construction_status if row else "unknown"
    basis = row.basis_status if row else "unknown"
    scope = scope_of(cstatus) if m.status == "matched" else "unknown"

    flags: set[str] = set()
    evs: list[dict] = []

    for h in (hits if hits is not None else scheme_hits(listing, ctx)):
        flags.add(h.flag)
        evs.append(evidence.text_ev(h.flag, h.quote))

    if m.status == "matched" and row is not None and basis == "confirmed_absent":
        flags.add("no_permit")
        evs.append(evidence.registry_ev("no_permit", m.complex_id, row.source_ref, "basis_status", basis))
    if m.status == "not_found":
        flags.add("unknown_object")
        evs.append(evidence.lookup_ev(m.lookup_keys()))

    dev = None
    if m.status == "matched" and row is not None and row.developer:
        dev = flags_rules.detect_developer_mismatch(text, row.developer, ctx.registry.developers)
        if dev is not None:
            flags.add("developer_mismatch")
            evs.append(evidence.registry_ev("developer_mismatch", m.complex_id, row.source_ref, "developer", row.developer))
            evs.append(evidence.text_ev("developer_mismatch", dev.quote))

    pk = price_kind(text, listing.price_kzt, listing.area_m2)
    anomaly = price_anomaly(pk, listing.price_kzt, listing.area_m2, listing.district_id, date, ctx.prices)
    if anomaly is not None:
        flags.add("price_anomaly")
        evs.append(evidence.calc_ev(anomaly))

    risk, flag_list = engine.decide(m.status, scope, cstatus, basis, flags)
    if "completed" in flag_list:
        evs.append(evidence.registry_ev("completed", m.complex_id, row.source_ref if row else None,
                                        "construction_status", cstatus))

    missing = []
    if risk == "insufficient_data":
        k = m.keys
        if not (k.names or m.name_hit):
            missing.append("name")
        if m.building_missing or (not k.designators and m.status != "matched"):
            missing.append("building")
        if not k.full_address:
            missing.append("address")
        if pk != "full":
            missing.append("price")
        if not listing.area_m2:
            missing.append("area")
    cx = ctx.registry.complexes.get(m.complex_id) if m.complex_id else None
    actx = advice.AdviceCtx(
        risk=risk, flags=flag_list, match_status=m.status, complex_id=m.complex_id,
        complex_label=cx.label if cx else None, source_ref=row.source_ref if row else None,
        construction_status=cstatus, basis_status=basis, date=date, registry_date=ctx.registry.snapshot_date(),
        price_kind=pk, area_m2=listing.area_m2, anomaly=anomaly,
        dev_text=dev.quote if dev else None, dev_registry=row.developer if row else None,
        lookup_keys=m.lookup_keys(), missing=missing,
        building_missing=m.building_missing and m.status == "matched",
        candidate_label=(ctx.registry.complexes[m.candidates[0]].label
                         if m.status != "matched" and m.building_missing and len(m.candidates) == 1
                         and m.candidates[0] in ctx.registry.complexes else None),
    )
    ru, kk = advice.build(actx)
    st = State(text, date, m, row, cstatus, basis, scope, pk, anomaly, dev, missing, listing)
    return Prediction(
        listing_id=listing.listing_id,
        complex_id=m.complex_id if m.status == "matched" else None,
        match_status=m.status,
        match_confidence=m.confidence if m.status == "matched" else 0.0,
        construction_scope=scope,
        price_kind=pk,
        flags=flag_list,
        risk=risk,
        evidence=evidence.order(evs),
        advice_ru=ru,
        advice_kk=kk,
    ), st


def safe_predict(listing: Listing, ctx: Context, **kw) -> Prediction:
    """Never raises: an internal error yields an insufficient_data prediction."""
    try:
        return predict(listing, ctx, **kw)
    except Exception as e:  # noqa: BLE001
        warn(f"{listing.listing_id}: internal error {e!r}; emitting insufficient_data\n{traceback.format_exc()}")
        return Prediction(
            listing_id=listing.listing_id, match_status="insufficient_data", risk="insufficient_data",
            advice_ru="Не удалось обработать объявление автоматически. Уточните ЖК, корпус, адрес и цену.",
            advice_kk="Хабарландыруды автоматты түрде өңдеу мүмкін болмады. ТҮК, корпус, мекенжай мен бағаны нақтылаңыз.",
        )


def _fallback(listing: Listing) -> Prediction:
    return Prediction(
        listing_id=listing.listing_id, match_status="insufficient_data", risk="insufficient_data",
        advice_ru="Не удалось обработать объявление автоматически. Уточните ЖК, корпус, адрес и цену.",
        advice_kk="Хабарландыруды автоматты түрде өңдеу мүмкін болмады. ТҮК, корпус, мекенжай мен бағаны нақтылаңыз.",
    )


def safe_check(listing: Listing, ctx: Context, **kw):
    """Never raises: on an internal error → the safe_predict fallback and a one-step trace."""
    try:
        return check(listing, ctx, **kw)
    except Exception as e:  # noqa: BLE001
        warn(f"{listing.listing_id}: internal error in check {e!r}\n{traceback.format_exc()}")
        from .trace import fallback_trace
        pred = _fallback(listing)
        return pred, fallback_trace(pred)
