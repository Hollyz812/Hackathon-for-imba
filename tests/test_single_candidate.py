"""Brief §4.2: «единственный кандидат без достоверной привязки к блоку» → уточнение (insufficient_data)."""
from __future__ import annotations

import datetime as dt
import os

import pytest

from adal import matching
from adal.evidence import check_prediction
from adal.models import Listing
from adal.pipeline import Context, safe_check
from adal.price import load_prices
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
DAY = dt.date(2026, 11, 27)


def run(text):
    ctx = Context(registry=load_registry(os.path.join(FX, "registry.csv")),
                  prices=load_prices(os.path.join(FX, "market_prices.csv")))
    pred, trace = safe_check(Listing(listing_id="X", text=text, date=DAY), ctx)
    p = pred.to_json_dict()
    assert check_prediction(p, text) == []
    return p, trace


def test_name_only_single_building_needs_the_building():
    p, trace = run("Продаю квартиру в ЖК Шұғыла, оформление по ДДУ.")
    assert (p["match_status"], p["complex_id"], p["match_confidence"], p["risk"]) == \
        ("insufficient_data", None, 0.0, "insufficient_data")
    assert "completed" not in p["flags"]                     # registry facts need an unambiguous building
    assert "в реестре найден «ЖК Шұғыла корпус 1»" in p["advice_ru"] and "номер корпуса" in p["advice_ru"]
    assert "тізілімде «ЖК Шұғыла корпус 1» табылды" in p["advice_kk"]
    assert "их несколько" not in p["advice_ru"] and "бірнеше корпусы" not in p["advice_kk"]
    assert trace[0].title_ru.startswith("Подходит один корпус: ЖК Шұғыла корпус 1 (SH-1)")


def test_scheme_kept_but_no_red_without_the_building():
    # TS-1: building, confirmed_absent – with «1 блок» it is red (test FX-KK), without the block only a clarification
    p, _ = run("Теңіз Самал ТҮК. Брондау 200 000 теңге, үлгеріңіз!")
    assert p["match_status"] == "insufficient_data" and p["risk"] == "insufficient_data"
    assert p["flags"] == ["early_booking"] and "no_permit" not in p["flags"]
    p2, _ = run("Теңіз Самал ТҮК, 1 блок. Брондау 200 000 теңге, үлгеріңіз!")
    assert (p2["match_status"], p2["risk"]) == ("matched", "red")


@pytest.mark.parametrize("text", ["ЖК Шұғыла, корпус 1, ДДУ.", "ЖК Шұғыла, Актау, 9 мкр, дом 7, ДДУ."])
def test_building_or_house_address_binds(text):
    p, _ = run(text)
    assert p["match_status"] == "matched" and p["complex_id"] == "SH-1" and p["risk"] == "not_applicable"


def test_policy_switch(monkeypatch):
    monkeypatch.setattr(matching, "SINGLE_CANDIDATE_NEEDS_BUILDING", False)
    p, _ = run("Продаю квартиру в ЖК Шұғыла, оформление по ДДУ.")
    assert p["match_status"] == "matched" and p["match_confidence"] == matching.NAME_ONLY_CONFIDENCE
