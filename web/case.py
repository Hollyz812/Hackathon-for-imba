"""§17.7 /case/{id}: a stored check shown as «Дело» (trace + x-ray card + questions + law).

Everything comes from the DB row: anonymized text, the prediction saved at check time, its trace. Nothing is
re-decided on view. A row without a stored trace (saved before §17.7, `db-import`) gets one only if re-running the
pipeline (rules only, the listing date, the current registry) gives exactly the stored prediction; otherwise the
case is shown without the trace and says so. The original screenshot is never stored, so the x-ray card is drawn
from the anonymized text.
"""
from __future__ import annotations

import base64
import datetime as dt
import io
from typing import Optional

from adal.law import law_for
from adal.models import Listing
from adal.pipeline import safe_check
from xray import render as render_mod
from xray.service import Checker, split_advice, verdict

from .passport import RISK, local_tz


def _valid_trace(trace: Optional[list], text: str) -> bool:
    return bool(trace) and all(q in text for q in (s.get("detail", {}).get("quote") for s in trace) if q)


def rebuild_trace(checker: Checker, item: dict) -> Optional[list]:
    """Trace for an older row, only when the re-run reproduces the stored prediction exactly."""
    p = item["prediction"]
    d = dt.date.fromisoformat(item["listing_date"]) if item.get("listing_date") else None
    try:
        lst = Listing.model_validate({"listing_id": p.get("listing_id") or "check", "text": item["text"],
                                      "date": d.isoformat() if d else None})
        pred, trace = safe_check(lst, checker.ctx)
    except Exception:  # noqa: BLE001
        return None
    if pred.to_json_dict() != p:
        return None
    steps = [s.model_dump() for s in trace]
    return steps if _valid_trace(steps, item["text"]) else None


def case_payload(checker: Checker, store, item: dict) -> dict:
    p, text = item["prediction"], item["text"]
    d = dt.date.fromisoformat(item["listing_date"]) if item.get("listing_date") else None
    trace, status = item.get("trace"), "stored"
    if not _valid_trace(trace, text):
        trace = rebuild_trace(checker, item)
        status = "rebuilt" if trace else "absent"
        if trace:
            try:
                store.set_trace(item["id"], trace)
            except Exception:  # noqa: BLE001
                pass
    label, note, caption = checker._meta(p, d or dt.date.today())
    caption = (label or "Объект не определён") + (f" · проверено на {d.strftime('%d.%m.%Y')}" if d else "")
    title = f"ДЕЛО № {item['id']}" + (f" · {d.strftime('%d.%m.%Y')}" if d else "")
    card, words = render_mod.text_card(text, title=title)
    img = render_mod.render(card, p, words, text=text, note=note, caption=caption)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    adv = {}
    for lang in ("ru", "kk"):
        head, qs = split_advice(p.get(f"advice_{lang}") or "")
        adv[lang] = {"head": head, "questions": qs}
    received = dt.datetime.strptime(item["received_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    return {
        "garbage": False, "source": "text", "text": text, "spans": render_mod.quote_spans(p, text), "boxes": [],
        "prediction": p, "verdict": {"ru": verdict(p["risk"], "ru"), "kk": verdict(p["risk"], "kk")},
        "advice": adv, "note": note, "complex_label": label, "date": d.isoformat() if d else None,
        "card": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
        "trace": trace or [], "trace_status": status, "law": law_for(p.get("flags") or []),
        "check_id": item["id"], "case_source": item["source"],
        "received": received.astimezone(local_tz()).strftime("%d.%m.%Y %H:%M"),
        "risk_l": RISK.get(p["risk"]),
    }
