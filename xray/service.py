"""One entry point for the bot and the web page: text / image / voice → prediction + rendered picture.

Registry and prices come from `ADAL_REGISTRY` / `ADAL_PRICES` (default `data/…`) and are reloaded when the
files change. The check date is today unless the caller passes one.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import io
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Optional

from PIL import Image

from adal import contract as contract_mod
from adal import flags_llm, flags_rules
from adal.config import env
from adal.models import Listing
from adal.pipeline import Context, safe_check
from adal.price import load_prices
from adal.registry import load_registry

from . import ocr as ocr_mod
from . import render as render_mod

_Q_HEADERS = ("Вопросы продавцу:", "Сатушыға сұрақтар:")
_Q_LINE = re.compile(r"^\s*\d+\.\s+")


def split_advice(advice: str) -> tuple[str, list[str]]:
    """(conclusion, [questions]) from an advice text built by adal.advice."""
    head, qs, in_q = [], [], False
    for line in (advice or "").splitlines():
        if line.strip() in _Q_HEADERS:
            in_q = True
            continue
        if in_q and _Q_LINE.match(line):
            qs.append(_Q_LINE.sub("", line).strip())
        elif not in_q:
            head.append(line)
    return "\n".join(head).strip(), qs


@dataclass
class CheckResult:
    source: str                         # text | image | voice
    text: str
    prediction: dict
    words: list[dict] = field(default_factory=list)
    image: Optional[Image.Image] = None
    ocr_quality: Optional[float] = None
    garbage: bool = False
    caption: str = ""
    note: Optional[str] = None
    complex_label: Optional[str] = None
    date: Optional[dt.date] = None
    image_size: Optional[tuple[int, int]] = None     # source image (after EXIF transpose), for web overlays
    trace: list[dict] = field(default_factory=list)  # §17.1 check steps

    def png(self) -> bytes:
        buf = io.BytesIO()
        self.image.save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    def spans(self) -> list[tuple[int, int]]:
        return render_mod.quote_spans(self.prediction, self.text)


# ---------------------------------------------------------------------------------------------- §17.4 contracts
@dataclass
class ContractResult:
    source: str                         # text | image | pdf
    text: str
    check: dict                         # ContractCheck as dict
    pages: list = field(default_factory=list)          # rendered page images (first page carries the stamp band)
    words: list = field(default_factory=list)          # per page
    garbage: bool = False
    ocr_quality: Optional[float] = None
    date: Optional[dt.date] = None
    page_count: int = 0
    caption: str = ""
    note: Optional[str] = None

    def png(self, i: int = 0) -> bytes:
        buf = io.BytesIO()
        self.pages[i].save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    def spans(self) -> list[tuple[int, int]]:
        """Quote spans, only if every quote is verified against the text."""
        cc = contract_mod.ContractCheck.model_validate(self.check)
        if contract_mod.validate_contract(cc, self.text):
            return []
        return sorted({(q.start, q.end) for q in cc.quotes})

    def marked_pages(self) -> list[int]:
        sp = self.spans()
        return [i for i, ws in enumerate(self.words) if render_mod.marked_boxes(ws, sp)]


def _contract_meta(cc: dict, date: dt.date) -> tuple[Optional[str], str]:
    reg = cc.get("registry") or {}
    note = None
    if reg.get("source_ref"):
        rec = dt.date.fromisoformat(reg["valid_from"]).strftime("%d.%m.%Y") if reg.get("valid_from") else None
        note = " · ".join(x for x in (reg["source_ref"], rec) if x)
    when = dt.date.fromisoformat(cc["check_date"])
    caption = (f"Договор от {when:%d.%m.%Y}" if cc.get("contract_date") else "Дата договора не найдена") + \
        " · " + (f"реестр: {reg['label']}" if reg else "объект в реестре не найден")
    return note, caption


class ContractChecker:
    """Mixin for Checker: contract text / photo / PDF → ContractResult."""

    def check_contract(self, text: str, date: Optional[dt.date] = None) -> dict:
        cc = contract_mod.check_contract(text, self.ctx.registry, today=date or dt.date.today(), use_llm=self.use_llm)
        return cc.model_dump()

    def _render_contract(self, res: ContractResult, images: list) -> None:
        cc = res.check
        res.note, res.caption = _contract_meta(cc, res.date)
        spec = render_mod.CONTRACT_STAMPS.get(cc["contract_type"], render_mod.CONTRACT_STAMPS["unknown"])
        spans = res.spans()
        out = []
        for i, (img, ws) in enumerate(zip(images, res.words)):
            if i == 0:
                out.append(render_mod.render(img, {}, ws, text=res.text, note=res.note, caption=res.caption,
                                             spans=spans, stamp_spec=spec))
            else:
                out.append(render_mod.draw_markers(img.convert("RGB"), render_mod.marked_boxes(ws, spans)))
        res.pages = out

    def check_contract_text(self, text: str, date: Optional[dt.date] = None) -> ContractResult:
        date = date or dt.date.today()
        res = ContractResult("text", text, self.check_contract(text, date), date=date, page_count=1)
        card, words = render_mod.text_card(text, title=f"ТЕКСТ ДОГОВОРА · {date:%d.%m.%Y}")
        res.words = [words]
        self._render_contract(res, [card])
        return res

    def check_contract_file(self, data: bytes, date: Optional[dt.date] = None) -> ContractResult:
        date = date or dt.date.today()
        if ocr_mod.is_pdf(data):
            source, images = "pdf", ocr_mod.pdf_pages(data)
        else:
            source, images = "image", [ocr_mod.load_image(data)]
        text, per_page = ocr_mod.ocr_pages(images)
        flat = [w for ws in per_page for w in ws]
        q = ocr_mod.quality(text, flat)
        if ocr_mod.is_garbage(text, flat):
            return ContractResult(source, text, {}, words=per_page, garbage=True, ocr_quality=q, date=date,
                                  page_count=len(images))
        res = ContractResult(source, text, self.check_contract(text, date), words=per_page, ocr_quality=q, date=date,
                             page_count=len(images))
        self._render_contract(res, images)
        return res


class Checker(ContractChecker):
    def __init__(self, registry: Optional[str] = None, prices: Optional[str] = None, use_llm: bool = True):
        self.registry_path = registry or env("ADAL_REGISTRY") or "data/registry.csv"
        self.prices_path = prices or env("ADAL_PRICES") or "data/market_prices.csv"
        self.use_llm = use_llm
        self._lock = threading.Lock()
        self._stamp: tuple = ()
        self._ctx: Optional[Context] = None

    # -- data ---------------------------------------------------------------------------------
    def _mtimes(self) -> tuple:
        return tuple(os.path.getmtime(p) if os.path.exists(p) else None
                     for p in (self.registry_path, self.prices_path))

    @property
    def ctx(self) -> Context:
        with self._lock:
            m = self._mtimes()
            if self._ctx is None or m != self._stamp:
                self._ctx = Context(registry=load_registry(self.registry_path), prices=load_prices(self.prices_path))
                self._stamp = m
            return self._ctx

    def registry_info(self) -> dict:
        reg = self.ctx.registry
        d = reg.snapshot_date()
        return {"complexes": len(reg.complexes), "rows": len(reg.rows), "snapshot": d.isoformat() if d else None}

    # -- core ---------------------------------------------------------------------------------
    def predict(self, text: str, date: Optional[dt.date] = None, listing_id: str = "check", **fields) -> dict:
        return self.check(text, date, listing_id, **fields)[0]

    def check(self, text: str, date: Optional[dt.date] = None, listing_id: str = "check",
              **fields) -> tuple[dict, list[dict]]:
        """(prediction dict, trace as list of dicts)."""
        ctx = self.ctx
        lst = Listing.model_validate({"listing_id": listing_id, "text": text,
                                      "date": (date or dt.date.today()).isoformat(), **fields})
        if self.use_llm and flags_rules.needs_llm(lst.text, flags_rules.detect(lst.text, keep_rejected=True)):
            hits, _ = flags_llm.classify({lst.listing_id: lst.text})
            ctx = dataclasses.replace(ctx, llm_hits=hits)
        pred, trace = safe_check(lst, ctx)
        return pred.to_json_dict(), [s.model_dump() for s in trace]

    def _meta(self, pred: dict, date: dt.date) -> tuple[Optional[str], Optional[str], str]:
        """(complex label, stamp note "source_ref · record date", band caption)."""
        reg = self.ctx.registry
        label, note = None, None
        cid = pred.get("complex_id")
        if cid and cid in reg.complexes:
            label = reg.complexes[cid].label
            row = reg.active(cid, date)
            if row is not None:
                rec = row.valid_from.strftime("%d.%m.%Y") if row.valid_from else None
                note = " · ".join(x for x in (row.source_ref, rec) if x) or None
        if note is None:
            note = render_mod.stamp_note(pred)
        caption = (label or "Объект не определён") + f" · проверено на {date.strftime('%d.%m.%Y')}"
        return label, note, caption

    def check_text(self, text: str, date: Optional[dt.date] = None, source: str = "text", **fields) -> CheckResult:
        date = date or dt.date.today()
        pred, trace = self.check(text, date, **fields)
        label, note, caption = self._meta(pred, date)
        title = ("РАСШИФРОВКА ГОЛОСОВОГО" if source == "voice" else "ТЕКСТ ОБЪЯВЛЕНИЯ") + \
            f" · {date.strftime('%d.%m.%Y')}"
        card, words = render_mod.text_card(text, title=title)
        img = render_mod.render(card, pred, words, text=text, note=note, caption=caption)
        return CheckResult(source, text, pred, words, img, caption=caption, note=note, complex_label=label, date=date,
                           trace=trace)

    def check_image(self, data: bytes, date: Optional[dt.date] = None, **fields) -> CheckResult:
        date = date or dt.date.today()
        image = ocr_mod.load_image(data)
        text, words = ocr_mod.ocr(image)
        q = ocr_mod.quality(text, words)
        if ocr_mod.is_garbage(text, words):
            return CheckResult("image", text, {}, words, None, ocr_quality=q, garbage=True, date=date,
                               image_size=image.size)
        pred, trace = self.check(text, date, **fields)
        label, note, caption = self._meta(pred, date)
        img = render_mod.render(image, pred, words, text=text, note=note, caption=caption)
        return CheckResult("image", text, pred, words, img, ocr_quality=q, caption=caption, note=note,
                           complex_label=label, date=date, image_size=image.size, trace=trace)

    def check_voice(self, path: str, date: Optional[dt.date] = None) -> CheckResult:
        from .stt import transcribe
        return self.check_text(transcribe(path), date, source="voice")


# short verdicts for the bot / web (TODO(kk-review))
VERDICT = {
    "red": ("🔴", "Высокий риск", "Жоғары тәуекел"),
    "yellow": ("🟡", "Нужна проверка", "Тексеру қажет"),
    "green": ("🟢", "Основание подтверждено", "Негіз расталды"),
    "insufficient_data": ("🔵", "Недостаточно данных", "Деректер жеткіліксіз"),
    "not_applicable": ("⚪", "Дом введён", "Үй пайдалануға берілді"),
}


def verdict(risk: str, lang: str = "ru") -> str:
    icon, ru, kk = VERDICT.get(risk, VERDICT["insufficient_data"])
    return f"{icon} {kk if lang == 'kk' else ru}"
