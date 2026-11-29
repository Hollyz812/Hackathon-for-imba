"""§17.7 /case/{id}: stored trace (anonymized), rebuild for older rows only on an exact match, links. Network-free."""
from __future__ import annotations

import datetime as dt
import json
import os
import re

import pytest

from adal.anonymize import anonymize_check
from adal.db import Store
from adal.models import Listing
from adal.pipeline import Context, safe_check
from adal.price import load_prices
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
REG, PRICES = os.path.join(FX, "registry.csv"), os.path.join(FX, "market_prices.csv")
DAY = dt.date(2026, 11, 27)
TEXT = "ЖК Демо, корпус 1: бронь за 500 000 тенге, звоните +7 701 123 45 67"


def checked(text=TEXT):
    ctx = Context(registry=load_registry(REG), prices=load_prices(PRICES))
    pred, trace = safe_check(Listing(listing_id="L1", text=text, date=DAY), ctx)
    return ctx, pred.to_json_dict(), [s.model_dump() for s in trace]


def test_anonymize_check_reanchors_trace_quotes():
    text = "ЖК Демо, корпус 1. Бронь 500 000 тг, звоните +7 701 123 45 67"
    _, pred, trace = checked(text)
    t0 = next(s for s in trace if s["kind"] == "text_flag")
    assert "701" in t0["detail"]["quote"]                      # the rule quotes the whole sentence
    new, apred, atrace = anonymize_check(text, pred, trace)
    q = next(s for s in atrace if s["kind"] == "text_flag")["detail"]["quote"]
    assert "<phone>" in q and q in new and "701" not in json.dumps(atrace, ensure_ascii=False)
    assert all(q in s["title_ru"] for s in atrace if s["kind"] == "text_flag")
    assert [e["quote"] for e in apred["evidence"] if e["type"] == "text"] == [q]


def test_store_keeps_trace(tmp_path):
    ctx, pred, trace = checked()
    st = Store(str(tmp_path / "a.db"))
    i = st.save_check(TEXT, pred, source="web", registry=ctx.registry, listing_date=DAY, trace=trace)
    item = st.get(i)
    assert [s["kind"] for s in item["trace"]] == [s["kind"] for s in trace]
    assert all(s["detail"]["quote"] in item["text"] for s in item["trace"] if s["detail"].get("quote"))
    j = st.save_check(TEXT, pred, source="import", registry=ctx.registry, listing_date=DAY)
    assert st.get(j)["trace"] is None


@pytest.fixture()
def web(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web import app as web_app
    from xray.service import Checker
    web_app.checker = Checker(REG, PRICES, use_llm=False)
    web_app._store = Store(str(tmp_path / "w.db"))
    return TestClient(web_app.app), web_app


def case_data(html: str) -> dict:
    m = re.search(r'<script id="caseData" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


def test_case_page_from_web_check(web):
    c, web_app = web
    r = c.post("/api/check", data={"text": TEXT, "date": "2026-11-27"}).json()
    cid = r["check_id"]
    page = c.get(f"/case/{cid}")
    assert page.status_code == 200
    d = case_data(page.text)
    assert "701" not in json.dumps({k: v for k, v in d.items() if k != "card"}, ensure_ascii=False)
    assert d["trace_status"] == "stored" and d["trace"][-1]["kind"] == "verdict"
    assert d["prediction"]["risk"] == "red" and d["check_id"] == cid and d["card"].startswith("data:image/png;base64,")
    assert d["spans"] and all(d["text"][a:b] in d["text"] for a, b in d["spans"])
    assert d["advice"]["kk"]["questions"] and d["received"]
    assert c.get("/case/999999").status_code == 404


def test_old_row_trace_rebuilt_only_on_exact_match(web):
    c, web_app = web
    ctx, pred, _ = checked()
    st = web_app._store
    old = st.save_check(TEXT, pred, source="import", registry=ctx.registry, listing_date=DAY)
    d = case_data(c.get(f"/case/{old}").text)
    assert d["trace_status"] == "rebuilt" and st.get(old)["trace"]          # kept for the next view
    assert case_data(c.get(f"/case/{old}").text)["trace_status"] == "stored"
    # the stored verdict differs from what the pipeline gives today → no trace, the page says so
    changed = dict(pred, risk="yellow")
    bad = st.save_check(TEXT, changed, source="import", registry=ctx.registry, listing_date=DAY)
    d2 = case_data(c.get(f"/case/{bad}").text)
    assert d2["trace_status"] == "absent" and d2["trace"] == [] and d2["prediction"]["risk"] == "yellow"
    assert st.get(bad)["trace"] is None


def test_links_to_case(web):
    c, web_app = web
    cid = c.post("/api/check", data={"text": TEXT, "date": "2026-11-27"}).json()["check_id"]
    assert f'href="/case/{cid}"' in c.get("/complex/DEMO-C1").text
    assert re.search(r'/static/buyer\.js\?v=\d+', c.get(f"/case/{cid}").text)


def test_radar_ingest_stores_trace(tmp_path):
    from adal import radar
    st = Store(str(tmp_path / "r.db"))
    ctx = Context(registry=load_registry(REG), prices=load_prices(PRICES))
    raws = radar.ManualImport(json.dumps({"listing_id": "A", "date": "2026-11-27", "text": TEXT}).encode()).fetch(None)
    (i,) = radar.ingest(raws, ctx, st, source="import")["ids"]
    item = st.get(i)
    assert item["trace"] and all(s["detail"]["quote"] in item["text"] for s in item["trace"] if s["detail"].get("quote"))


def test_bot_case_button(monkeypatch):
    pytest.importorskip("aiogram")
    from bot import main as bot
    monkeypatch.setenv("ADAL_WEB_URL", "")
    assert bot.case_url(7) is None
    monkeypatch.setenv("ADAL_WEB_URL", "https://adal.example.kz/")
    assert bot.case_url(7) == "https://adal.example.kz/case/7" and bot.case_url(None) is None
    kb = bot.keyboard("r1", "ru", False, bot.case_url(7))
    assert kb.inline_keyboard[-1][0].url == "https://adal.example.kz/case/7"
    assert len(bot.keyboard("r1", "ru").inline_keyboard) == 2
