"""Web (CLAUDE.md §13): `/` buyer page, `/journal` specialist journal. Run: `make web`."""
from __future__ import annotations

import base64
import datetime as dt
import os
from typing import Optional

import orjson
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import re

from adal import contract as contract_mod
from adal.config import env
from adal.db import Store, utcnow
from adal.registry_diff import event_line, follow_url
from adal.io import warn
from adal.law import law_for
from adal.models import parse_date
from xray import render as render_mod
from xray.ocr import OCRUnavailable
from xray.service import Checker, CheckResult, ContractResult, split_advice, verdict

from . import journal, passport

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_UPLOAD = 15 * 1024 * 1024

app = FastAPI(title="Adal Baspana — Рентген сделки", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(HERE, "templates"))


def asset(name: str) -> str:
    """/static/<name>?v=<mtime>: a changed file is never taken from the browser cache."""
    try:
        v = int(os.path.getmtime(os.path.join(HERE, "static", name)))
    except OSError:
        v = 0
    return f"/static/{name}?v={v}"


templates.env.globals["asset"] = asset
checker = Checker()
_store: Optional[Store] = None


def get_store() -> Store:
    """var/adal.db (ADAL_DB), created and migrated on first use."""
    global _store
    if _store is None:
        _store = Store()
    return _store


def save_check(res: CheckResult, source: str) -> Optional[int]:
    """Anonymize + store a check (§17.2). A storage error never breaks the answer to the user."""
    try:
        return get_store().save_check(res.text, res.prediction, source=source, registry=checker.ctx.registry,
                                      listing_date=res.date, trace=res.trace)
    except Exception as e:  # noqa: BLE001
        warn(f"web: could not store the check: {e!r}")
        return None


def _png_data_url(res: CheckResult) -> Optional[str]:
    if res.image is None:
        return None
    return "data:image/png;base64," + base64.b64encode(res.png()).decode()


def payload(res: CheckResult) -> dict:
    if res.garbage:
        return {"garbage": True, "source": res.source, "text": res.text, "ocr_quality": res.ocr_quality}
    pred = res.prediction
    spans = res.spans()
    boxes = []
    if res.source == "image" and res.image_size:
        w, h = res.image_size
        boxes = [[x0 / w * 100, y0 / h * 100, (x1 - x0) / w * 100, (y1 - y0) / h * 100]
                 for x0, y0, x1, y1 in render_mod.marked_boxes(res.words, spans)]
    adv = {}
    for lang in ("ru", "kk"):
        head, qs = split_advice(pred.get(f"advice_{lang}") or "")
        adv[lang] = {"head": head, "questions": qs}
    return {
        "garbage": False, "source": res.source, "text": res.text, "spans": spans, "boxes": boxes,
        "prediction": pred, "verdict": {"ru": verdict(pred["risk"], "ru"), "kk": verdict(pred["risk"], "kk")},
        "advice": adv, "note": res.note, "complex_label": res.complex_label,
        "date": res.date.isoformat() if res.date else None, "ocr_quality": res.ocr_quality,
        "card": _png_data_url(res), "trace": res.trace,
        "law": law_for(pred.get("flags") or []),     # §17.3: only fields the team has filled
        "follow_url": follow_url(pred.get("complex_id"), env("TELEGRAM_BOT_USERNAME")),   # §17.5
    }


@app.get("/", response_class=HTMLResponse)
def buyer(request: Request):
    return templates.TemplateResponse(request, "buyer.html", {"page": "buyer", "info": checker.registry_info()})


@app.get("/journal", response_class=HTMLResponse)
def journal_page(request: Request):
    return templates.TemplateResponse(request, "journal.html", {"page": "journal", "info": checker.registry_info()})


@app.get("/api/info")
def info():
    return checker.registry_info()


@app.post("/api/check")
async def api_check(text: str = Form(""), file: Optional[UploadFile] = File(None), date: str = Form(""),
                    price_kzt: str = Form(""), area_m2: str = Form(""), district_id: str = Form("")):
    d = parse_date(date) or dt.date.today()
    fields = {k: v.strip() for k, v in (("price_kzt", price_kzt), ("area_m2", area_m2),
                                        ("district_id", district_id)) if v and v.strip()}
    if file is not None and file.filename:
        data = await file.read()
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "Файл больше 15 МБ")
        try:
            res = await run_in_threadpool(checker.check_image, data, d, **fields)
        except OCRUnavailable as e:
            return JSONResponse({"error": "ocr_unavailable", "detail": str(e)}, status_code=503)
        except Exception as e:  # noqa: BLE001  – broken image etc.
            return JSONResponse({"error": "bad_image", "detail": str(e)}, status_code=400)
    elif text.strip():
        res = await run_in_threadpool(checker.check_text, text, d, **fields)
    else:
        raise HTTPException(400, "Нужен текст или картинка")
    out = payload(res)
    if not res.garbage:
        out["check_id"] = save_check(res, "web")
    return Response(orjson.dumps(out), media_type="application/json")


async def _read_jsonl(f: Optional[UploadFile]) -> list[dict]:
    if f is None or not f.filename:
        return []
    out = []
    for line in (await f.read()).decode("utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = orjson.loads(line)
        except orjson.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


async def _journal(predictions: UploadFile, listings: Optional[UploadFile]) -> dict:
    preds = await _read_jsonl(predictions)
    if not preds:
        raise HTTPException(400, "predictions.jsonl пуст или не прочитан")
    lst = {str(x.get("listing_id")): x for x in await _read_jsonl(listings)}
    return journal.build(preds, lst, checker.ctx.registry)


@app.post("/api/journal")
async def api_journal(predictions: UploadFile = File(...), listings: Optional[UploadFile] = File(None)):
    return Response(orjson.dumps(await _journal(predictions, listings)), media_type="application/json")


@app.post("/api/journal.xlsx")
async def api_journal_xlsx(predictions: UploadFile = File(...), listings: Optional[UploadFile] = File(None),
                           flags: str = Form(""), risks: str = Form("")):
    j = await _journal(predictions, listings)
    rows = journal.filter_rows(j["rows"], [f for f in flags.split(",") if f], [r for r in risks.split(",") if r])
    return Response(journal.to_xlsx(rows),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="journal.xlsx"'})


# -- §17.2 house passport and developer page ---------------------------------------------------
def _labels() -> dict:
    return {"RISK": passport.RISK, "FLAG": passport.FLAG}


@app.get("/complex/{complex_id}", response_class=HTMLResponse)
def complex_page(request: Request, complex_id: str):
    p = passport.complex_passport(checker.ctx.registry, get_store(), complex_id, dt.date.today())
    ctx = {"page": "complex", "info": checker.registry_info(), **_labels()}
    if p is None:
        return templates.TemplateResponse(request, "notfound.html", {**ctx, "what": complex_id}, status_code=404)
    events = []
    try:
        for e in get_store().events_for(complex_id, 20):
            events.append({"when": passport._d(dt.date.fromisoformat(e["valid_from"])) if e["valid_from"] else None, "source_ref": e["source_ref"],
                           "ru": event_line(e, "ru"), "kk": event_line(e, "kk")})
    except Exception as e:  # noqa: BLE001
        warn(f"web: events unavailable: {e!r}")
    return templates.TemplateResponse(request, "complex.html", {
        **ctx, "p": p, "events": events, "follow_url": follow_url(complex_id, env("TELEGRAM_BOT_USERNAME"))})


@app.get("/developer/{bin_}", response_class=HTMLResponse)
def developer_page(request: Request, bin_: str):
    ctx = {"page": "developer", "info": checker.registry_info(), **_labels()}
    d = passport.developer_page(checker.ctx.registry, get_store(), bin_, utcnow()) \
        if re.fullmatch(r"\d{12}", bin_) else None
    if d is None:
        return templates.TemplateResponse(request, "notfound.html", {**ctx, "what": bin_}, status_code=404)
    return templates.TemplateResponse(request, "developer.html", {**ctx, "d": d})


# -- §17.4 contract check (not stored: a contract carries personal data) -----------------------------
PAGE_MAX_W = 1400


def _jpeg_data_url(img) -> str:
    import io
    if img.width > PAGE_MAX_W:
        img = img.resize((PAGE_MAX_W, round(img.height * PAGE_MAX_W / img.width)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=85, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def contract_labels() -> dict:
    return {"type": contract_mod.TYPE_LABEL, "req": contract_mod.REQ_LABEL, "basis": contract_mod.BASIS_LABEL,
            "status": contract_mod.STATUS_LABEL,
            "stamp": {k: [v[1], v[2]] for k, v in render_mod.CONTRACT_STAMPS.items()}}


def contract_payload(res: ContractResult) -> dict:
    if res.garbage:
        return {"garbage": True, "source": res.source, "text": res.text, "ocr_quality": res.ocr_quality}
    return {"garbage": False, "source": res.source, "text": res.text, "spans": res.spans(), "check": res.check,
            "pages": [_jpeg_data_url(p) for p in res.pages], "marked_pages": res.marked_pages(),
            "page_count": res.page_count, "date": res.date.isoformat() if res.date else None, "note": res.note,
            "caption": res.caption, "ocr_quality": res.ocr_quality, "labels": contract_labels()}


@app.get("/contract", response_class=HTMLResponse)
def contract_page(request: Request):
    return templates.TemplateResponse(request, "contract.html", {"page": "contract", "info": checker.registry_info()})


@app.post("/api/contract")
async def api_contract(text: str = Form(""), file: Optional[UploadFile] = File(None), date: str = Form("")):
    d = parse_date(date) or dt.date.today()
    if file is not None and file.filename:
        data = await file.read()
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "Файл больше 15 МБ")
        try:
            res = await run_in_threadpool(checker.check_contract_file, data, d)
        except OCRUnavailable as e:
            return JSONResponse({"error": "ocr_unavailable", "detail": str(e)}, status_code=503)
        except Exception as e:  # noqa: BLE001  – broken image / PDF
            return JSONResponse({"error": "bad_file", "detail": str(e)}, status_code=400)
    elif text.strip():
        res = await run_in_threadpool(checker.check_contract_text, text, d)
    else:
        raise HTTPException(400, "Нужен текст договора, фото или PDF")
    return Response(orjson.dumps(contract_payload(res)), media_type="application/json")


# -- §17.6 radar: journal tabs from the DB, manual import, certificates -----------------------------
TODAY_MAX_DAYS = 31


def _start_of_today() -> dt.datetime:
    tz = passport.local_tz()
    now = utcnow().astimezone(tz)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.timezone.utc)


def _since(since: Optional[str], days: Optional[int]) -> dt.datetime:
    """`days` → the last N days; `since` (ISO, e.g. the browser's last visit) → from then, at most 31 days back;
    neither / unreadable → the start of today (UTC+5)."""
    now = utcnow()
    if days:
        return now - dt.timedelta(days=max(1, min(int(days), 365)))
    if since:
        try:
            t = dt.datetime.fromisoformat(since.strip().replace("Z", "+00:00"))
            t = t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
            return max(min(t, now), now - dt.timedelta(days=TODAY_MAX_DAYS))
        except ValueError:
            pass
    return _start_of_today()


def _radar_journal(since: Optional[str], days: Optional[int]) -> dict:
    s = _since(since, days)
    j = journal.build_db(get_store().recent(s), checker.ctx.registry, passport.local_tz())
    j["since"] = s.strftime("%Y-%m-%dT%H:%M:%SZ")
    j["since_local"] = s.astimezone(passport.local_tz()).strftime("%d.%m.%Y %H:%M")
    return j


@app.get("/api/radar")
def api_radar(since: Optional[str] = None, days: Optional[int] = None):
    return Response(orjson.dumps(_radar_journal(since, days)), media_type="application/json")


@app.get("/api/radar.xlsx")
def api_radar_xlsx(since: Optional[str] = None, days: Optional[int] = None, flags: str = "", risks: str = ""):
    j = _radar_journal(since, days)
    rows = journal.filter_rows(j["rows"], [f for f in flags.split(",") if f], [r for r in risks.split(",") if r])
    return Response(journal.to_xlsx(rows),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="radar.xlsx"'})


@app.get("/api/radar/developers")
def api_radar_developers(days: int = 7):
    s = _since(None, days)
    d = journal.developers(get_store().recent(s), checker.ctx.registry)
    d["days"] = days
    return Response(orjson.dumps(d), media_type="application/json")


@app.post("/api/radar/import")
async def api_radar_import(file: UploadFile = File(...)):
    """ManualImport: JSONL / CSV → anonymize → pipeline → listings_checked (source=import), checked right away."""
    from adal import flags_llm, radar
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Файл больше 15 МБ")
    src = radar.ManualImport(data, file.filename or "upload")
    cfg = flags_llm.LLMConfig.from_env()
    if not checker.use_llm:
        cfg.api_key = ""

    def work():
        raws = src.fetch(None)
        return radar.ingest(raws, checker.ctx, get_store(), source=src.db_source, llm_cfg=cfg)

    s = await run_in_threadpool(work)
    s["errors"] = src.errors[:20]
    s.pop("ids", None)
    return Response(orjson.dumps(s), media_type="application/json")


def _cert_response(request: Request, c: dict, name: str, format: str, lang: str):
    from . import cert
    ctx = {"c": c, "L": 1 if lang == "kk" else 0, "RISK": passport.RISK, "FLAG": passport.FLAG,
           "risk_order": journal.RISK_ORDER, "tz_hours": env("ADAL_UTC_OFFSET") or 5}
    if format != "html" and cert.pdf_available():
        html = templates.get_template("cert.html").render({**ctx, "html_mode": False})
        try:
            pdf = cert.to_pdf(html)
            return Response(pdf, media_type="application/pdf",
                            headers={"Content-Disposition": f'inline; filename="{name}.pdf"'})
        except Exception as e:  # noqa: BLE001
            warn(f"web: PDF failed, serving HTML: {e!r}")
    return templates.TemplateResponse(request, "cert.html", {**ctx, "html_mode": True,
                                                             "pdf_ok": cert.pdf_available()})


@app.get("/cert/listing/{check_id}")
def cert_listing(request: Request, check_id: int, format: str = "pdf", lang: str = "ru"):
    from . import cert
    item = get_store().get(check_id)
    if item is None:
        raise HTTPException(404, "Нет такой проверки")
    return _cert_response(request, cert.listing_cert(checker.ctx.registry, item, utcnow()),
                          f"spravka_{check_id}", format, lang)


@app.get("/cert/developer/{bin_}")
def cert_developer(request: Request, bin_: str, format: str = "pdf", lang: str = "ru"):
    from . import cert
    c = cert.developer_cert(checker.ctx.registry, get_store(), bin_, utcnow()) \
        if re.fullmatch(r"\d{12}", bin_) else None
    if c is None:
        raise HTTPException(404, "БИН не найден в реестре")
    return _cert_response(request, c, f"spravka_{bin_}", format, lang)


# -- §17.7 «Дело» of a stored check ------------------------------------------------------------------
@app.get("/case/{check_id}", response_class=HTMLResponse)
def case_page(request: Request, check_id: int):
    from .case import case_payload
    ctx = {"page": "case", "info": checker.registry_info(), **_labels()}
    item = get_store().get(check_id)
    if item is None:
        return templates.TemplateResponse(request, "notfound.html", {**ctx, "what": f"№ {check_id}"}, status_code=404)
    data = case_payload(checker, get_store(), item)
    data["follow_url"] = follow_url(item["prediction"].get("complex_id"), env("TELEGRAM_BOT_USERNAME"))
    return templates.TemplateResponse(request, "case.html", {**ctx, "item": item, "data": data, "case_page": True})
