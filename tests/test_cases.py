"""Control cases from CLAUDE.md §14."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys

import pytest

from adal import flags_rules
from adal.evidence import check_prediction
from adal.models import Listing
from adal.pipeline import Context, predict
from adal.price import load_prices
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def ctx():
    return Context(registry=load_registry(os.path.join(FX, "registry.csv")),
                   prices=load_prices(os.path.join(FX, "market_prices.csv")))


def run(ctx, text, date="2026-11-27", **kw):
    lst = Listing(listing_id=kw.pop("listing_id", "T"), text=text, date=date, **kw)
    p = predict(lst, ctx).to_json_dict()
    assert check_prediction(p, text) == [], check_prediction(p, text)
    return p


# 1 -------------------------------------------------------------------------------------------
def test_01_demo(ctx):
    p = run(ctx, "ЖК Демо, корпус 1: бронь за 500 000 тенге", listing_id="DEMO-01")
    expected = {"listing_id": "DEMO-01", "complex_id": "DEMO-C1", "match_status": "matched", "match_confidence": 1,
                "construction_scope": "pre_completion", "price_kind": "unknown",
                "flags": ["no_permit", "early_booking"], "risk": "red",
                "evidence": [{"flag": "early_booking", "type": "text", "quote": "бронь за 500 000 тенге"},
                             {"flag": "no_permit", "type": "registry", "complex_id": "DEMO-C1", "source_ref": "DEMO-R1",
                              "field": "basis_status", "value": "confirmed_absent"}]}
    got = {k: v for k, v in p.items() if not k.startswith("advice")}
    assert json.dumps(got, ensure_ascii=False) == json.dumps(expected, ensure_ascii=False)
    assert p["advice_ru"] and p["advice_kk"]


# 2 -------------------------------------------------------------------------------------------
def test_02_guarantee_ddu_green(ctx):
    p = run(ctx, "ЖК Каспий Нур, корпус 2. Продажа по ДДУ с гарантией Единого оператора.")
    assert (p["match_status"], p["complex_id"], p["risk"]) == ("matched", "KN-2", "green")
    assert p["flags"] == []


# 3 -------------------------------------------------------------------------------------------
def test_03_confirmed_absent_paid_booking_red(ctx):
    p = run(ctx, "ЖК Теңіз Самал, блок 1. Платная бронь 300 000 тг, успейте!")
    assert (p["match_status"], p["complex_id"], p["risk"]) == ("matched", "TS-1", "red")
    types = sorted(e["type"] for e in p["evidence"])
    assert types == ["registry", "text"]


# 4 -------------------------------------------------------------------------------------------
def test_04_tower_without_complex(ctx):
    p = run(ctx, "Вторая башня, внесите бронь")
    assert p["match_status"] == "insufficient_data" and p["risk"] == "insufficient_data"
    assert "early_booking" in p["flags"] and "unknown_object" not in p["flags"]
    assert "ЖК" in p["advice_ru"] and "адрес" in p["advice_ru"]
    assert "ТҮК" in p["advice_kk"] and "мекенжай" in p["advice_kk"]


# 5 -------------------------------------------------------------------------------------------
def test_05_not_found(ctx):
    p = run(ctx, "ЖК Жулдыз Парк, 21 мкр, дом 45. Двухкомнатная квартира, звоните.")
    assert p["match_status"] == "not_found" and p["risk"] == "insufficient_data"
    assert p["complex_id"] is None
    assert "unknown_object" in p["flags"]
    lk = [e for e in p["evidence"] if e["type"] == "lookup"][0]
    assert lk["keys"]["mkr"] == "mkr:21" and lk["keys"]["house"] == "45"
    assert "реквизиты корпуса" in p["advice_ru"]


# 6 -------------------------------------------------------------------------------------------
def test_06_deposit_not_full_price(ctx):
    p = run(ctx, "ЖК Каспий Нур, корпус 3. Первый взнос 3 000 000 тенге, остальное в ипотеку.",
            date="2026-11-15", price_kzt=3_000_000, area_m2=60, district_id="D1")
    assert (p["match_status"], p["risk"], p["price_kind"]) == ("matched", "green", "deposit")
    assert "price_anomaly" not in p["flags"]


# 7 -------------------------------------------------------------------------------------------
def test_07_price_anomaly_boundary(ctx):
    p = run(ctx, "ЖК Каспий Нур, корпус 3. Цена 15 000 000 тенге.",
            date="2026-11-15", price_kzt=15_000_000, area_m2=50, district_id="D1")
    assert p["price_kind"] == "full" and p["risk"] == "green" and "price_anomaly" not in p["flags"]
    p = run(ctx, "ЖК Каспий Нур, корпус 3. Цена 14 900 000 тенге.",
            date="2026-11-15", price_kzt=14_900_000, area_m2=50, district_id="D1")
    assert p["risk"] == "yellow" and "price_anomaly" in p["flags"]
    calc = [e for e in p["evidence"] if e["type"] == "calculation"][0]
    assert calc["median_kzt_m2"] == 400000 and calc["price_per_m2"] == 298000 and calc["month"] == "2026-11"


# 8 -------------------------------------------------------------------------------------------
def test_08_completed_developer_mismatch(ctx):
    p = run(ctx, "ЖК Ак Желкен, корпус 1, дом сдан. Застройщик ТОО «Мега Строй».")
    assert (p["match_status"], p["complex_id"], p["risk"]) == ("matched", "AZ-1", "yellow")
    assert {"completed", "developer_mismatch"} <= set(p["flags"])
    dm = [e for e in p["evidence"] if e["flag"] == "developer_mismatch"]
    assert {e["type"] for e in dm} == {"registry", "text"}
    assert "Дом введён. Проверка долевого строительства неприменима" in p["advice_ru"]

    p = run(ctx, "ЖК Ак Желкен, корпус 1, дом сдан. Застройщик Ак Желкен. Есть рассрочка от застройщика.")
    assert p["risk"] == "not_applicable" and "completed" in p["flags"]
    assert "developer_mismatch" not in p["flags"]
    assert "Дом введён. Проверка долевого строительства неприменима" in p["advice_ru"]


# 9 -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["Мы не принимаем бронь.", "Бронь жасамаймыз", "Бронь не требуется.",
                                  "Без брони, только ипотека.", "Броньсыз сатамыз."])
def test_09_negations(ctx, text):
    assert "early_booking" not in {h.flag for h in flags_rules.accepted(flags_rules.detect(text))}
    p = run(ctx, "ЖК Каспий Нур, корпус 2. " + text)
    assert "early_booking" not in p["flags"] and p["risk"] == "green"


# 10 ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["Прокуратура предупреждает о предварительных договорах.",
                                  "Остерегайтесь предварительных договоров с застройщиками!",
                                  "Алдын ала келісімшарт жасаудан сақ болыңыз."])
def test_10_warnings_and_reported_speech(ctx, text):
    assert "preliminary_contract" not in {h.flag for h in flags_rules.accepted(flags_rules.detect(text))}


# 11 ------------------------------------------------------------------------------------------
def test_11_registry_boundary(ctx):
    reg = ctx.registry
    d = dt.date(2026, 11, 10)
    assert reg.active("SH-1", d).source_ref == "FX-R7"          # valid_to is exclusive
    assert reg.active("SH-1", d - dt.timedelta(days=1)).source_ref == "FX-R6"
    assert reg.active("DEMO-C1", dt.date(2026, 10, 31)) is None  # before valid_from
    p = run(ctx, "ЖК Шұғыла, корпус 1. Цена договорная.", date="2026-11-10")
    assert p["construction_scope"] == "completed" and p["risk"] == "not_applicable"
    p = run(ctx, "ЖК Шұғыла, корпус 1. Цена договорная.", date="2026-11-09")
    assert p["construction_scope"] == "pre_completion" and p["risk"] == "green"


# 12 ------------------------------------------------------------------------------------------
def test_12_predict_without_llm_key(tmp_path):
    out = tmp_path / "pred.jsonl"
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
    env.update({"LLM_API_KEY": "", "ADAL_ENV_FILE": str(tmp_path / "none.env"), "LLM_CACHE_DIR": str(tmp_path / "c")})
    r = subprocess.run(
        ["make", "-s", "predict", f"PYTHON={sys.executable}", f"LISTINGS={FX}/listings.jsonl",
         f"REGISTRY={FX}/registry.csv", f"PRICES={FX}/market_prices.csv", f"OUT={out}"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert "validate: OK" in r.stderr
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [x["listing_id"] for x in rows] == ["DEMO-01", "FX-NEG", "FX-KK", "FX-EMPTY"]
    assert rows[0]["risk"] == "red"
    assert rows[2]["risk"] == "red" and {"early_booking", "preliminary_contract"} <= set(rows[2]["flags"])
    assert rows[3]["risk"] == "insufficient_data"


# LLM layer (no network): quote verification, cache, fallback ------------------------------
def test_llm_quotes_verified_and_cached(tmp_path, monkeypatch):
    from adal import flags_llm

    text = "Закрепим   квартиру по договору о намерениях,\nвнесите 300 тыс."
    items = [{"flag": "preliminary_contract", "quote": "Закрепим квартиру по договору о намерениях,"},
             {"flag": "early_booking", "quote": "этой фразы нет в тексте"},
             {"flag": "not_a_flag", "quote": "внесите"}]
    hits = flags_llm.to_hits(text, items)
    assert [(h.flag, h.quote) for h in hits] == [
        ("preliminary_contract", "Закрепим   квартиру по договору о намерениях,")]
    assert hits[0].quote in text

    cfg = flags_llm.LLMConfig(provider="anthropic", model="m", api_key="k", base_url="http://x",
                              cache_dir=str(tmp_path))
    calls = []

    async def fake(client, cfg_, t, stats):
        calls.append(t)
        return "```json\n" + json.dumps(items, ensure_ascii=False) + "\n```"

    monkeypatch.setattr(flags_llm, "_call_anthropic", fake)
    out, st = flags_llm.classify({"a": text}, cfg)
    assert [h.flag for h in out["a"]] == ["preliminary_contract"] and st.calls == 1
    out, st = flags_llm.classify({"a": text}, cfg)  # second run: from cache
    assert st.cache_hits == 1 and st.calls == 0 and len(calls) == 1

    async def broken(client, cfg_, t, stats):
        raise RuntimeError("API down")

    monkeypatch.setattr(flags_llm, "_call_anthropic", broken)
    monkeypatch.setattr(flags_llm.asyncio, "sleep", lambda s: _noop())
    out, st = flags_llm.classify({"b": "другой текст"}, cfg)
    assert out["b"] is None and st.failures == 1  # → rules fallback


async def _noop():
    return None


def test_llm_does_not_change_risk_logic(ctx):
    from adal.flags_rules import Hit
    text = "ЖК Каспий Нур, корпус 2. Есть рассрочка."
    ctx.llm_hits = {"L": [Hit("direct_installment", "Есть рассрочка", 0.85)]}
    try:
        p = run(ctx, text, listing_id="L")
    finally:
        ctx.llm_hits = {}
    assert "direct_installment" in p["flags"] and p["risk"] == "yellow"  # engine rule 3
