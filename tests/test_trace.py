"""§17.1 check trace: built only from computed data/evidence, never written to predictions.jsonl."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from adal.models import Listing, Prediction
from adal.pipeline import Context, check, predict
from adal.price import load_prices
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CASES = [
    ("ЖК Демо, корпус 1: бронь за 500 000 тенге", {}),
    ("ЖК Каспий Нур, корпус 2. Продажа по ДДУ с гарантией Единого оператора.", {}),
    ("ЖК Теңіз Самал, блок 1. Платная бронь 300 000 тг, успейте!", {}),
    ("Вторая башня, внесите бронь", {}),
    ("ЖК Жулдыз Парк, 21 мкр, дом 45. Двухкомнатная квартира, звоните.", {}),
    ("ЖК Каспий Нур, корпус 3. Первый взнос 3 000 000 тенге, остальное в ипотеку.",
     dict(date="2026-11-15", price_kzt=3_000_000, area_m2=60, district_id="D1")),
    ("ЖК Каспий Нур, корпус 3. Цена 14 900 000 тенге.",
     dict(date="2026-11-15", price_kzt=14_900_000, area_m2=50, district_id="D1")),
    ("ЖК Каспий Нур, корпус 3. Цена 15 000 000 тенге.",
     dict(date="2026-11-15", price_kzt=15_000_000, area_m2=50, district_id="D1")),
    ("ЖК Ак Желкен, корпус 1, дом сдан. Застройщик ТОО «Мега Строй».", {}),
    ("ЖК Каспий Нур. Звоните.", {}),
    ("ЖК Шұғыла, корпус 1. Цена договорная.", dict(date="2026-11-10")),
]


@pytest.fixture(scope="module")
def ctx():
    return Context(registry=load_registry(os.path.join(FX, "registry.csv")),
                   prices=load_prices(os.path.join(FX, "market_prices.csv")))


def _listing(text, kw):
    kw = dict(kw)
    kw.setdefault("date", "2026-11-27")
    return Listing(listing_id="T", text=text, **kw)


@pytest.mark.parametrize("text,kw", CASES)
def test_trace_is_grounded(ctx, text, kw):
    lst = _listing(text, kw)
    pred, trace = check(lst, ctx)
    # the prediction is exactly what predict() gives
    assert pred.to_json_dict() == predict(lst, ctx).to_json_dict()
    evs = pred.to_json_dict()["evidence"]
    kinds = [s.kind for s in trace]
    assert kinds[0] == "match" and kinds[-1] == "verdict" and kinds.count("verdict") == 1
    order = ["match", "registry", "text_flag", "price", "verdict"]
    assert [order.index(k) for k in kinds] == sorted(order.index(k) for k in kinds)
    assert trace[-1].detail["risk"] == pred.risk
    for s in trace:
        assert s.title_ru and s.title_kk
        if s.detail.get("quote"):
            assert s.detail["quote"] in text                     # exact substring
        if s.evidence_ref is not None:
            assert 0 <= s.evidence_ref < len(evs)
        if s.kind == "registry" and pred.match_status == "matched" and "source_ref" in s.detail:
            assert s.detail["source_ref"]
    # every evidence item is shown in some step
    assert {s.evidence_ref for s in trace if s.evidence_ref is not None} == set(range(len(evs)))


def test_demo_chain(ctx):
    pred, trace = check(_listing("ЖК Демо, корпус 1: бронь за 500 000 тенге", {}), ctx)
    assert [s.kind for s in trace] == ["match", "registry", "registry", "text_flag", "verdict"]
    assert "DEMO-C1" in trace[0].title_ru
    assert "ТОО Демо Строй" in trace[1].title_ru and "111111111111" in trace[1].title_ru
    assert "27.11.2026" in trace[2].title_ru and "основание отсутствует" in trace[2].title_ru
    assert trace[2].evidence_ref == 1 and trace[2].detail["source_ref"] == "DEMO-R1"
    assert "«бронь за 500 000 тенге»" in trace[3].title_ru and trace[3].evidence_ref == 0
    assert trace[4].detail["risk"] == "red"


def test_price_steps(ctx):
    _, tr = check(_listing(*CASES[5]), ctx)
    st = [s for s in tr if s.kind == "price"][0]
    assert st.detail["price_kind"] == "deposit" and st.detail["quote"].startswith("Первый взнос 3 000 000")
    _, tr = check(_listing(*CASES[6]), ctx)
    st = [s for s in tr if s.kind == "price"][0]
    assert st.evidence_ref is not None and "ниже 75%" in st.title_ru
    _, tr = check(_listing(*CASES[7]), ctx)
    st = [s for s in tr if s.kind == "price"][0]
    assert st.evidence_ref is None and "не ниже 75%" in st.title_ru and st.detail["median_kzt_m2"] == 400000


def test_trace_not_in_predictions(tmp_path):
    out = tmp_path / "p.jsonl"
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
    env.update({"ADAL_ENV_FILE": str(tmp_path / "none.env")})
    r = subprocess.run([sys.executable, "-m", "adal.cli", "check", "--listings", f"{FX}/listings.jsonl",
                        "--registry", f"{FX}/registry.csv", "--prices", f"{FX}/market_prices.csv",
                        "--out", str(out), "--no-llm"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for line in out.read_text(encoding="utf-8").splitlines():
        assert set(json.loads(line)) == set(Prediction.model_fields)
