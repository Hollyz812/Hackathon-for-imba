"""Specialist journal: predictions.jsonl + listings.jsonl → sorted rows, counters, map points, Excel."""
from __future__ import annotations

import io
from typing import Optional

from adal.models import RISKS
from adal.registry import Registry

RISK_ORDER = ["red", "yellow", "insufficient_data", "green", "not_applicable"]
RISK_RU = {"red": "Красный", "yellow": "Жёлтый", "insufficient_data": "Недостаточно данных",
           "green": "Зелёный", "not_applicable": "Дом введён"}
RISK_FILL = {"red": "F6D3D8", "yellow": "FBE7BF", "insufficient_data": "D5E1F0",
             "green": "CFE8DA", "not_applicable": "E4E4E4"}
SNIPPET = 70


def _rank(risk: str) -> int:
    return RISK_ORDER.index(risk) if risk in RISK_ORDER else len(RISK_ORDER)


def snippet(text: str, quote: Optional[str]) -> tuple[str, Optional[list[int]]]:
    """Context around the quote and the quote's [start, end) inside the snippet."""
    text = text or ""
    i = text.find(quote) if quote else -1
    if i < 0:
        s = text[: 2 * SNIPPET]
        return (s + ("…" if len(text) > len(s) else "")), None
    a, b = max(0, i - SNIPPET), min(len(text), i + len(quote) + SNIPPET)
    pre = "…" if a > 0 else ""
    s = pre + text[a:b] + ("…" if b < len(text) else "")
    st = len(pre) + i - a
    return s, [st, st + len(quote)]


def coords(reg: Registry, cid: Optional[str]) -> Optional[tuple[float, float]]:
    cx = reg.complexes.get(cid) if cid else None
    if not cx:
        return None
    for r in cx.rows:
        if r.lat is not None and r.lon is not None:
            return r.lat, r.lon
    return None


def build(preds: list[dict], listings: dict[str, dict], reg: Registry) -> dict:
    rows = []
    for n, p in enumerate(preds):
        lid = str(p.get("listing_id"))
        lst = listings.get(lid, {})
        evs = p.get("evidence") or []
        quote = next((e.get("quote") for e in evs if e.get("type") == "text"), None)
        src = next((e.get("source_ref") for e in evs if e.get("source_ref")), None)
        cid = p.get("complex_id")
        cx = reg.complexes.get(cid) if cid else None
        if src is None and cx is not None and cx.rows:
            src = cx.rows[-1].source_ref or None
        snip, mark = snippet(lst.get("text") or "", quote)
        if not lst.get("text") and quote:
            snip, mark = quote, [0, len(quote)]
        ll = coords(reg, cid)
        rows.append({
            "n": n, "listing_id": lid, "risk": p.get("risk"), "complex_id": cid,
            "complex_label": cx.label if cx else None, "match_status": p.get("match_status"),
            "flags": p.get("flags") or [], "quote": quote, "snippet": snip, "mark": mark,
            "source_ref": src, "date": lst.get("date"), "source": lst.get("source"),
            "lat": ll[0] if ll else None, "lon": ll[1] if ll else None,
        })
    rows.sort(key=lambda r: (_rank(r["risk"]), r["n"]))
    counts = {r: 0 for r in RISK_ORDER}
    for r in rows:
        counts[r["risk"]] = counts.get(r["risk"], 0) + 1
    points: dict[str, dict] = {}
    for r in rows:
        if r["lat"] is None:
            continue
        pt = points.setdefault(r["complex_id"], {"complex_id": r["complex_id"], "label": r["complex_label"],
                                                 "lat": r["lat"], "lon": r["lon"], "risk": r["risk"],
                                                 "counts": {}})
        pt["counts"][r["risk"]] = pt["counts"].get(r["risk"], 0) + 1
        if _rank(r["risk"]) < _rank(pt["risk"]):
            pt["risk"] = r["risk"]
    flags = sorted({f for r in rows for f in r["flags"]})
    return {"rows": rows, "counts": counts, "points": list(points.values()), "flags": flags}


def filter_rows(rows: list[dict], flags: list[str], risks: Optional[list[str]] = None) -> list[dict]:
    out = rows
    if flags:
        out = [r for r in out if set(flags) & set(r["flags"])]
    if risks:
        out = [r for r in out if r["risk"] in risks]
    return out


def to_xlsx(rows: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Журнал"
    head = ["Уровень", "ЖК / корпус", "Флаги", "Цитата", "source_ref", "Дата", "listing_id", "complex_id"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([RISK_RU.get(r["risk"], r["risk"]), r["complex_label"] or "—", ", ".join(r["flags"]),
                   r["quote"] or "", r["source_ref"] or "", r["date"] or "", r["listing_id"], r["complex_id"] or ""])
        fill = PatternFill("solid", fgColor=RISK_FILL.get(r["risk"], "FFFFFF"))
        for c in ws[ws.max_row]:
            c.fill = fill
            c.alignment = Alignment(vertical="top", wrap_text=True)
    for col, w in zip("ABCDEFGH", (20, 28, 34, 60, 14, 12, 16, 14)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


assert set(RISK_ORDER) == set(RISKS)
