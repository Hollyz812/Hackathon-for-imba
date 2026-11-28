"""§17.2: house passport (/complex/{id}) and developer page (/developer/{bin}) – data only, rendered by templates.

Only legal-entity data is shown (developer name from the registry, BIN). Listing texts come from the DB,
already anonymized.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from adal.config import env
from adal.db import Store
from adal.registry import Registry

from .journal import RISK_ORDER, snippet

# TODO(kk-review)
STATUS = {"building": ("строится", "салынып жатыр"), "problem": ("проблемный объект", "проблемалы нысан"),
          "completed": ("дом введён", "үй пайдалануға берілген"), "unknown": ("статус неизвестен", "мәртебесі белгісіз")}
BASIS = {"permit": ("разрешение на привлечение денег дольщиков", "үлескерлердің ақшасын тартуға рұқсат"),
         "guarantee": ("гарантия Единого оператора", "Бірыңғай оператордың кепілдігі"),
         "confirmed_absent": ("основание отсутствует", "негіз жоқ"), "unknown": ("основание неизвестно", "негізі белгісіз")}
RISK = {"red": ("Высокий риск", "Жоғары тәуекел"), "yellow": ("Нужна проверка", "Тексеру қажет"),
        "green": ("Основание подтверждено", "Негіз расталды"),
        "insufficient_data": ("Недостаточно данных", "Деректер жеткіліксіз"),
        "not_applicable": ("Дом введён", "Үй пайдалануға берілді")}
FLAG = {"no_permit": ("Нет разрешения", "Рұқсат жоқ"), "completed": ("Дом введён", "Үй берілген"),
        "unknown_object": ("Нет в реестре", "Тізілімде жоқ"),
        "preliminary_contract": ("Предварительный договор", "Алдын ала шарт"),
        "early_booking": ("Платная бронь", "Ақылы бронь"),
        "direct_installment": ("Рассрочка застройщику", "Құрылыс салушыға бөліп төлеу"),
        "share_scheme": ("Долевая / паевая схема", "Үлестік / пайлық схема"),
        "developer_mismatch": ("Другой застройщик", "Басқа құрылыс салушы"),
        "price_anomaly": ("Цена ниже рынка", "Баға нарықтан төмен")}


def local_tz() -> dt.timezone:
    return dt.timezone(dt.timedelta(hours=float(env("ADAL_UTC_OFFSET") or 5)))  # Aktau: UTC+5


def is_url(s: Optional[str]) -> bool:
    return bool(s) and s.startswith(("http://", "https://"))


def _d(x: Optional[dt.date]) -> str:
    return x.strftime("%d.%m.%Y") if x else "—"


def listing_rows(items: list[dict]) -> list[dict]:
    out = []
    tz = local_tz()
    for it in items:
        evs = it["prediction"].get("evidence") or []
        quote = next((e.get("quote") for e in evs if e.get("type") == "text"), None)
        snip, mark = snippet(it["text"], quote)
        received = dt.datetime.strptime(it["received_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        out.append({"id": it["id"], "risk": it["risk"], "flags": it["flags"], "snippet": snip, "mark": mark,
                    "received": received.astimezone(tz).strftime("%d.%m.%Y %H:%M"),
                    "listing_date": it["listing_date"], "source": it["source"], "complex_id": it["complex_id"]})
    return out


def complex_passport(reg: Registry, store: Store, cid: str, today: dt.date) -> Optional[dict]:
    cx = reg.complexes.get(cid)
    if cx is None:
        return None
    rows = sorted(cx.rows, key=lambda r: (r.valid_from or dt.date.min, r.valid_to or dt.date.max))
    active = reg.active(cid, today)
    starts = [r.valid_from for r in rows if r.valid_from]
    ends = [r.valid_to for r in rows if r.valid_to]
    t0 = min(starts) if starts else today - dt.timedelta(days=365)
    t1 = max([today, *ends]) + dt.timedelta(days=1)
    span = max(1, (t1 - t0).days)
    timeline = []
    for r in rows:
        a = r.valid_from or t0
        b = r.valid_to or t1
        timeline.append({
            "from": _d(r.valid_from), "to": _d(r.valid_to) if r.valid_to else None,
            "left": (a - t0).days / span * 100, "width": max(1.2, (b - a).days / span * 100),
            "status": r.construction_status, "basis": r.basis_status,
            "status_l": STATUS.get(r.construction_status), "basis_l": BASIS.get(r.basis_status),
            "source_ref": r.source_ref or None, "document_ref": r.document_ref or None,
            "source_is_url": is_url(r.source_ref), "document_is_url": is_url(r.document_ref),
            "active": r is active, "developer": r.developer, "address": r.address,
        })
    ref = active or (rows[-1] if rows else None)
    return {
        "complex_id": cid, "label": cx.label, "names": cx.names, "group": cx.group,
        "address": next((r.address for r in reversed(rows) if r.address), None),
        "developer": ref.developer if ref else None, "developer_bin": ref.developer_bin if ref else None,
        "today": _d(today), "active": next((t for t in timeline if t["active"]), None),
        "timeline": timeline, "axis": {"from": _d(t0), "to": _d(t1 - dt.timedelta(days=1)),
                                       "today": (today - t0).days / span * 100},
        "listings": listing_rows(store.by_complex(cid)),
    }


def developer_page(reg: Registry, store: Store, bin_: str, now: dt.datetime) -> Optional[dict]:
    cxs = [c for c in reg.complexes.values() if any(r.developer_bin == bin_ for r in c.rows)]
    if not cxs:
        return None
    today = now.astimezone(local_tz()).date()
    names = sorted({r.developer for c in cxs for r in c.rows if r.developer_bin == bin_ and r.developer})
    corpus = []
    for c in sorted(cxs, key=lambda c: c.label):
        row = reg.active(c.complex_id, today)
        corpus.append({"complex_id": c.complex_id, "label": c.label,
                       "status_l": STATUS.get(row.construction_status) if row else None,
                       "basis_l": BASIS.get(row.basis_status) if row else None,
                       "basis": row.basis_status if row else "unknown",
                       "source_ref": row.source_ref if row else None})
    items = store.by_complexes([c.complex_id for c in cxs], now - dt.timedelta(days=30))
    windows = {}
    for days in (7, 30):
        since = now - dt.timedelta(days=days)
        sel = [it for it in items
               if dt.datetime.strptime(it["received_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc) >= since]
        risks = {r: 0 for r in RISK_ORDER}
        flags: dict[str, int] = {}
        for it in sel:
            risks[it["risk"]] = risks.get(it["risk"], 0) + 1
            for f in it["flags"]:
                flags[f] = flags.get(f, 0) + 1
        windows[days] = {"total": len(sel), "risks": risks,
                         "flags": sorted(flags.items(), key=lambda kv: (-kv[1], kv[0]))}
    rows = listing_rows(items[:100])
    labels = {c.complex_id: c.label for c in cxs}
    for r in rows:
        r["complex_label"] = labels.get(r["complex_id"], r["complex_id"])
    return {"bin": bin_, "names": names, "corpus": corpus, "windows": windows, "listings": rows,
            "today": _d(today)}
