"""§17.6 «Сформировать справку»: certificate for one checked listing or one developer (BIN) → PDF (WeasyPrint).

Only facts already computed and stored: requisites, exact quotes with the marker, registry records with source_ref
and dates, the calculation. Every certificate carries «Предварительная проверка, не является юридическим
заключением». No legal conclusions. Without WeasyPrint (or its system libraries) the same certificate is served as
an HTML page for printing.
"""
from __future__ import annotations

import datetime as dt
import os
from typing import Optional

from adal.law import law_for
from adal.registry import Registry
from xray.render import STAMPS

from .journal import RISK_ORDER
from .passport import BASIS, FLAG, RISK, STATUS, _d, developer_page, is_url, local_tz

HERE = os.path.dirname(os.path.abspath(__file__))
NOTE = ("Предварительная проверка, не является юридическим заключением.",
        "Алдын ала тексеру, заңгерлік қорытынды болып табылмайды.")   # TODO(kk-review)
FIELD = {"basis_status": ("основание", "негіз"), "construction_status": ("стадия", "кезеңі"),
         "developer": ("застройщик", "құрылыс салушы"), "developer_bin": ("БИН", "БСН")}
MATCH = {"matched": ("сопоставлено с реестром", "тізіліммен сәйкестендірілді"),
         "not_found": ("в реестре не найдено", "тізілімнен табылмады"),
         "insufficient_data": ("недостаточно данных для сопоставления", "сәйкестендіруге деректер жеткіліксіз")}
SOURCE = {"web": ("сайт", "сайт"), "bot": ("бот", "бот"), "import": ("импорт файла", "файл импорты"),
          "radar": ("открытый Telegram-канал", "ашық Telegram-арна")}


def _value_label(field: str, v) -> tuple[str, str]:
    if field == "basis_status" and v in BASIS:
        return BASIS[v]
    if field == "construction_status" and v in STATUS:
        return STATUS[v]
    return (str(v), str(v))


def segments(text: str, quotes: list[str]) -> list[tuple[str, bool]]:
    """Text split into (piece, marked) by the exact quotes (first occurrence of each)."""
    spans = []
    for q in quotes:
        i = text.find(q) if q else -1
        if i >= 0:
            spans.append((i, i + len(q)))
    spans.sort()
    out, pos = [], 0
    for a, b in spans:
        if a < pos:
            continue
        out += [(text[pos:a], False), (text[a:b], True)]
        pos = b
    out.append((text[pos:], False))
    return [s for s in out if s[0]]


def registry_rows(reg: Registry, cid: Optional[str], on: Optional[dt.date]) -> list[dict]:
    cx = reg.complexes.get(cid) if cid else None
    if cx is None:
        return []
    active = reg.active(cid, on) if on else None
    rows = sorted(cx.rows, key=lambda r: (r.valid_from or dt.date.min, r.valid_to or dt.date.max))
    return [{"from": _d(r.valid_from), "to": _d(r.valid_to) if r.valid_to else None,
             "status_l": STATUS.get(r.construction_status), "basis_l": BASIS.get(r.basis_status),
             "developer": r.developer, "developer_bin": r.developer_bin,
             "source_ref": r.source_ref or None, "source_is_url": is_url(r.source_ref),
             "document_ref": r.document_ref or None, "document_is_url": is_url(r.document_ref),
             "active": r is active} for r in rows]


def _stamp(risk: str) -> dict:
    color, ru, kk = STAMPS.get(risk, STAMPS["insufficient_data"])
    return {"color": "#%02X%02X%02X" % tuple(color), "ru": ru, "kk": kk}


def listing_cert(reg: Registry, item: dict, now: dt.datetime) -> dict:
    p = item["prediction"]
    text = item["text"]
    on = dt.date.fromisoformat(item["listing_date"]) if item.get("listing_date") else None
    cid = p.get("complex_id")
    cx = reg.complexes.get(cid) if cid else None
    active = reg.active(cid, on) if cx and on else None
    rows = registry_rows(reg, cid, on)
    by_ref = {r["source_ref"]: r for r in rows if r["source_ref"]}
    evs, quotes = [], []
    for e in p.get("evidence") or []:
        kind = e.get("type")
        d = {"flag": e.get("flag"), "flag_l": FLAG.get(e.get("flag")), "kind": kind}
        if kind == "text":
            if not e.get("quote") or e["quote"] not in text:
                continue                         # only quotes that are exact substrings of the stored text
            d["quote"] = e["quote"]
            quotes.append(e["quote"])
        elif kind == "registry":
            d.update({"complex_id": e.get("complex_id"), "field_l": FIELD.get(e.get("field"), (e.get("field"),) * 2),
                      "value_l": _value_label(e.get("field"), e.get("value")), "source_ref": e.get("source_ref"),
                      "row": by_ref.get(e.get("source_ref"))})
        elif kind == "calculation":
            d.update({k: e.get(k) for k in ("price_kzt", "area_m2", "price_per_m2", "median_kzt_m2",
                                            "district_id", "month")})
            if e.get("price_per_m2") and e.get("median_kzt_m2"):
                d["ratio"] = e["price_per_m2"] / e["median_kzt_m2"] * 100
        elif kind == "lookup":
            d["keys"] = {k: v for k, v in (e.get("keys") or {}).items() if v not in (None, "", [])}
        evs.append(d)
    t = dt.datetime.strptime(item["received_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    tz = local_tz()
    return {
        "kind": "listing", "no": item["id"], "listing_id": p.get("listing_id"),
        "source_l": SOURCE.get(item["source"], (item["source"],) * 2),
        "listing_date": _d(on), "received": t.astimezone(tz).strftime("%d.%m.%Y %H:%M"),
        "complex_id": cid, "complex_label": cx.label if cx else None,
        "match_l": MATCH.get(p.get("match_status")), "match_confidence": p.get("match_confidence"),
        "developer": active.developer if active else None, "developer_bin": active.developer_bin if active else None,
        "risk": p.get("risk"), "risk_l": RISK.get(p.get("risk")), "stamp": _stamp(p.get("risk")),
        "flags": [(f, FLAG.get(f, (f, f))) for f in p.get("flags") or []],
        "segments": segments(text, quotes), "evidence": evs, "registry": rows,
        "law": law_for(p.get("flags") or []),
        "generated": now.astimezone(tz).strftime("%d.%m.%Y %H:%M"), "note": NOTE,
    }


def developer_cert(reg: Registry, store, bin_: str, now: dt.datetime) -> Optional[dict]:
    d = developer_page(reg, store, bin_, now)
    if d is None:
        return None
    today = now.astimezone(local_tz()).date()
    corpus = []
    for c in d["corpus"]:
        corpus.append({**c, "rows": registry_rows(reg, c["complex_id"], today)})
    risky = [r for r in d["listings"] if r["risk"] in ("red", "yellow")]
    risky.sort(key=lambda r: RISK_ORDER.index(r["risk"]))
    return {"kind": "developer", "bin": bin_, "names": d["names"], "corpus": corpus, "windows": d["windows"],
            "listings": risky[:50], "listings_more": max(0, len(risky) - 50), "today": d["today"],
            "generated": now.astimezone(local_tz()).strftime("%d.%m.%Y %H:%M"), "note": NOTE,
            "stamp": None}   # no verdict about a developer: only its records and the counted listings


_PDF: Optional[bool] = None


def pdf_available() -> bool:
    global _PDF
    if _PDF is None:
        try:
            import weasyprint  # noqa: F401
            _PDF = True
        except Exception:  # noqa: BLE001  (ImportError, or OSError when pango/cairo libraries are missing)
            _PDF = False
    return _PDF


def to_pdf(html: str) -> Optional[bytes]:
    if not pdf_available():
        return None
    from weasyprint import HTML
    return HTML(string=html, base_url=HERE).write_pdf()
