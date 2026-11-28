"""§17.3: law structure; nothing shown until the team fills it from Әділет."""
from __future__ import annotations

import os

import pytest

from adal import law
from adal.models import FLAG_ORDER

FX = os.path.join(os.path.dirname(__file__), "fixtures")


def test_structure_covers_every_flag():
    assert set(law.LAW) == set(FLAG_ORDER)
    assert law.problems() == []


def test_todo_and_empty_are_hidden():
    assert not law.filled(law.TODO) and not law.filled("") and not law.filled([]) and not law.filled([law.TODO])
    entry = {"articles": [law.TODO], "explanation_ru": law.TODO, "explanation_kk": "", "source_url": law.TODO}
    assert law.law_for(["early_booking"], {"early_booking": entry}) == {}


def test_filled_fields_only():
    entry = {"articles": ["ст. X"], "explanation_ru": "Объяснение", "explanation_kk": law.TODO,
             "source_url": "https://adilet.zan.kz/rus/docs/X"}
    got = law.law_for(["early_booking", "no_permit"], {"early_booking": entry, "no_permit": law._todo()})
    assert set(got) == {"early_booking"}
    e = got["early_booking"]
    assert e["articles"] == ["ст. X"] and e["explanation_ru"] == "Объяснение" and "explanation_kk" not in e
    assert e["source_url"].startswith("https://") and e["law_ru"] == law.LAW_TITLE_RU and "law_kk" not in e


def test_problems_catch_bad_entries():
    bad = {"early_booking": {"articles": "ст. 7", "explanation_ru": "", "explanation_kk": "",
                             "source_url": "http://x"}, "nope": law._todo()}
    errs = law.problems(bad)
    assert any("articles must be a list" in e for e in errs)
    assert any("https" in e for e in errs) and any("nope" in e for e in errs)
    assert any("no_permit: no entry" in e for e in errs)


def test_payload_law(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from adal.db import Store
    from xray.service import Checker
    from web import app as web_app
    web_app.checker = Checker(os.path.join(FX, "registry.csv"), os.path.join(FX, "market_prices.csv"), use_llm=False)
    web_app._store = Store(str(tmp_path / "w.db"))
    c = TestClient(web_app.app)
    data = {"text": "ЖК Демо, корпус 1: бронь за 500 000 тенге", "date": "2026-11-27"}
    assert c.post("/api/check", data=data).json()["law"] == {}       # as shipped: all TODO → nothing shown
    filled = dict(law.LAW, early_booking={"articles": ["ст. X"], "explanation_ru": "Объяснение",
                                          "explanation_kk": "Түсіндірме", "source_url": "https://adilet.zan.kz/x"})
    monkeypatch.setattr(law, "LAW", filled)
    got = c.post("/api/check", data=data).json()["law"]
    assert set(got) == {"early_booking"} and got["early_booking"]["explanation_kk"] == "Түсіндірме"
