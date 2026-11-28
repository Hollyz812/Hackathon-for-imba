"""§17.2: anonymization, SQLite store, house passport and developer pages."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys

import pytest

from adal.anonymize import anonymize, anonymize_prediction
from adal.db import Store, migrate, utcnow
from adal.evidence import check_prediction
from adal.models import Listing
from adal.pipeline import Context, predict
from adal.price import load_prices
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = dt.date(2026, 11, 27)


@pytest.fixture(scope="module")
def ctx():
    return Context(registry=load_registry(os.path.join(FX, "registry.csv")),
                   prices=load_prices(os.path.join(FX, "market_prices.csv")))


def _pred(ctx, text):
    return predict(Listing(listing_id="T", text=text, date=DAY), ctx).to_json_dict()


# -- anonymization ------------------------------------------------------------------------------
@pytest.mark.parametrize("text,gone,kept", [
    ("Звоните: +7 (701) 123-45-67, Айгуль", ["701", "Айгуль"], ["<phone>", "<name>"]),
    ("Пишите @kvartira_aktau или https://t.me/xyz, почта a.b@mail.kz.", ["kvartira", "t.me", "mail.kz"], ["<url>, почта"]),
    ("Менеджер Иван Петров, тел 22-33-44", ["Иван", "22-33-44"], ["<name>", "<phone>"]),
    ("Хабарласыңыз: Асқар, 8 777 111 22 33", ["Асқар", "777"], ["<name>", "<phone>"]),
])
def test_anonymize(text, gone, kept):
    out, _ = anonymize(text)
    assert all(g not in out for g in gone) and all(k in out for k in kept), out


def test_anonymize_keeps_evidence_words():
    text = "Застройщик ТОО «Мега Строй», БИН 123456789012. Цена 15 000 000 тг, 50 м². Корпус 2"
    assert anonymize(text)[0] == text


def test_quotes_reanchored(ctx):
    text = "ЖК Демо, корпус 1: бронь за 500 000 тенге, звоните 87011234567. Ерлан"
    pred = _pred(ctx, text)
    anon, ap = anonymize_prediction(text, pred)
    assert "8701" not in anon and check_prediction(ap, anon) == []
    # a quote that contains a phone is widened to the placeholder and stays an exact substring
    pred2 = dict(pred, evidence=[{"flag": "early_booking", "type": "text", "quote": "звоните 8701123"}])
    anon2, ap2 = anonymize_prediction(text, pred2)
    assert ap2["evidence"][0]["quote"] == "звоните <phone>" and ap2["evidence"][0]["quote"] in anon2


# -- store --------------------------------------------------------------------------------------
def test_migrations_idempotent(tmp_path):
    p = tmp_path / "a.db"
    with sqlite3.connect(p) as c:
        v1 = migrate(c)
        v2 = migrate(c)
    assert v1 == v2 >= 1


def test_store_roundtrip(ctx, tmp_path):
    st = Store(str(tmp_path / "a.db"))
    text = "ЖК Демо, корпус 1: бронь за 500 000 тенге. Тел +7 701 123 45 67"
    i = st.save_check(text, _pred(ctx, text), source="web", registry=ctx.registry, listing_date=DAY)
    row = st.get(i)
    assert row["developer_bin"] == "111111111111" and row["complex_id"] == "DEMO-C1"
    assert "<phone>" in row["text"] and "701" not in row["text"]
    assert check_prediction(row["prediction"], row["text"]) == []
    assert [r["id"] for r in st.by_complex("DEMO-C1")] == [i]


# -- pages --------------------------------------------------------------------------------------
@pytest.fixture()
def client(ctx, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from xray.service import Checker
    from web import app as web_app
    web_app.checker = Checker(os.path.join(FX, "registry.csv"), os.path.join(FX, "market_prices.csv"), use_llm=False)
    web_app._store = Store(str(tmp_path / "web.db"))
    return TestClient(web_app.app), web_app._store


def test_complex_passport(client, ctx):
    c, st = client
    text = "ЖК Шұғыла, корпус 1. Платная бронь 100 000 тг, звоните 87011234567"
    r = c.post("/api/check", data={"text": text, "date": "2026-11-09"})
    assert r.json()["check_id"]
    html = c.get("/complex/SH-1").text
    assert "FX-R6" in html and "FX-R7" in html                    # both registry rows on the timeline
    assert html.count('class="tl-bar') == 2
    assert "/developer/" in html
    assert "Платная бронь" in html and "&lt;phone&gt;" in html and "87011234567" not in html
    assert c.get("/complex/NOPE").status_code == 404


def test_developer_page_windows(client, ctx):
    c, st = client
    text = "ЖК Демо, корпус 1: бронь за 500 000 тенге"
    now = utcnow()
    st.save_check(text, _pred(ctx, text), source="import", registry=ctx.registry, listing_date=DAY,
                  received_at=now - dt.timedelta(days=2))
    st.save_check(text, _pred(ctx, text), source="import", registry=ctx.registry, listing_date=DAY,
                  received_at=now - dt.timedelta(days=20))
    st.save_check(text, _pred(ctx, text), source="import", registry=ctx.registry, listing_date=DAY,
                  received_at=now - dt.timedelta(days=40))
    from web import passport
    d = passport.developer_page(ctx.registry, st, "111111111111", now)
    assert d["windows"][7]["total"] == 1 and d["windows"][30]["total"] == 2
    assert d["windows"][30]["risks"]["red"] == 2 and dict(d["windows"][30]["flags"])["early_booking"] == 2
    assert [x["complex_id"] for x in d["corpus"]] == ["DEMO-C1"]
    html = c.get("/developer/111111111111").text
    assert "ТОО Демо Строй" in html and "/complex/DEMO-C1" in html
    assert c.get("/developer/000000000000").status_code == 404
    assert c.get("/developer/abc").status_code == 404


def test_db_import_cli(tmp_path):
    db = tmp_path / "i.db"
    out = tmp_path / "p.jsonl"
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
    env["ADAL_ENV_FILE"] = str(tmp_path / "none.env")
    args = ["--listings", f"{FX}/listings.jsonl", "--registry", f"{FX}/registry.csv"]
    subprocess.run([sys.executable, "-m", "adal.cli", "check", *args, "--prices", f"{FX}/market_prices.csv",
                    "--out", str(out), "--no-llm"], cwd=ROOT, env=env, check=True, capture_output=True)
    r = subprocess.run([sys.executable, "-m", "adal.cli", "db-import", *args, "--predictions", str(out),
                        "--db", str(db)], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    st = Store(str(db))
    rows = st.by_complex("DEMO-C1")
    assert len(rows) == 1 and rows[0]["source"] == "import"
    assert json.loads(json.dumps(rows[0]["prediction"]))["risk"] == "red"
