"""§17.5: registry-diff / registry-apply, subscriptions, notifications. Network-free."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import shutil
import subprocess
import sys

import pytest

from adal import registry_diff as rd
from adal.config import _load
from adal.db import Store
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
OLD = os.path.join(FX, "registry.csv")
NEW = os.path.join(FX, "registry_next.csv")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def events():
    return rd.diff(load_registry(OLD), load_registry(NEW))


def test_diff_events():
    ev = events()
    by = {(e["complex_id"], e["field"]): e for e in ev}
    assert set(by) == {("TS-1", "basis_status"), ("TS-1", "document_ref"), ("KN-3", "construction_status"),
                       ("NB-1", "added"), ("AZ-1", "removed")}
    assert by[("TS-1", "basis_status")] == {"complex_id": "TS-1", "field": "basis_status", "old": "confirmed_absent",
                                            "new": "permit", "valid_from": "2026-12-03", "source_ref": "FX-R8"}
    assert by[("TS-1", "document_ref")]["old"] is None and by[("TS-1", "document_ref")]["new"] == "МИО-2026-41"
    assert by[("KN-3", "construction_status")]["valid_from"] == "2026-12-01"
    # unchanged complexes and closed periods (only valid_to changed) give no events
    assert not any(e["complex_id"] in ("DEMO-C1", "KN-2", "SH-1") for e in ev)


def test_same_registry_no_events():
    assert rd.diff(load_registry(OLD), load_registry(OLD)) == []


def test_message_has_date_value_and_source():
    g = [e for e in events() if e["complex_id"] == "TS-1"]
    msg = rd.group_message("ЖК Теңіз Самал, блок 1", g)
    assert msg.startswith("ЖК Теңіз Самал, блок 1: с 03.12.2026 основание изменилось на «разрешение")
    assert "было: «основание отсутствует»" in msg and msg.endswith("Источник: FX-R8.")
    kk = rd.group_message("ЖК Теңіз Самал, блок 1", g, "kk")
    assert "03.12.2026 бастап" in kk and "Дереккөз: FX-R8." in kk


def test_start_payload_roundtrip():
    for cid in ("KN-2", "DEMO-C1", "ЖК-1/а"):
        p = rd.start_payload(cid)
        assert len(p) <= 64 and rd.parse_start_payload(p) == cid
    assert rd.parse_start_payload("hello") is None and rd.parse_start_payload("sub_!!") is None
    assert rd.follow_url("KN-2", "@adal_bot") == "https://t.me/adal_bot?start=" + rd.start_payload("KN-2")
    assert rd.follow_url("KN-2", "") is None and rd.follow_url(None, "adal_bot") is None


def test_store_subscriptions_and_pending(tmp_path):
    s = Store(str(tmp_path / "a.db"))
    t0 = dt.datetime(2026, 11, 29, 10, tzinfo=dt.timezone.utc)
    assert s.subscribe(1, "TS-1", t0) and not s.subscribe(1, "TS-1", t0)
    s.subscribe(2, "KN-3", t0)
    s.add_events(events(), "v2", {"TS-1": "ЖК Теңіз Самал, блок 1"}, t0 + dt.timedelta(minutes=1))
    pend = s.pending_notifications()
    assert {(p["chat_id"], p["complex_id"]) for p in pend} == {(1, "TS-1"), (2, "KN-3")}
    assert len([p for p in pend if p["chat_id"] == 1]) == 2
    s.mark_sent([p["id"] for p in pend if p["chat_id"] == 1], 1)
    assert {p["chat_id"] for p in s.pending_notifications()} == {2}
    # a subscription made after the event does not receive it
    s.subscribe(3, "TS-1", t0 + dt.timedelta(hours=1))
    assert 3 not in {p["chat_id"] for p in s.pending_notifications()}
    assert s.unsubscribe(2, "KN-3") and s.pending_notifications() == []
    assert s.subscriptions(1) == ["TS-1"]


def _cli(*args, env=None):
    return subprocess.run([sys.executable, "-m", "adal.cli", *args], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


def test_cli_registry_diff():
    r = _cli("registry-diff", "--old", OLD, "--new", NEW)
    assert r.returncode == 0
    lines = [json.loads(x) for x in r.stdout.splitlines()]
    assert lines == events()


def test_cli_registry_apply(tmp_path):
    work = tmp_path / "registry.csv"
    shutil.copyfile(OLD, work)
    hist, db = tmp_path / "hist", tmp_path / "a.db"
    Store(str(db)).subscribe(7, "TS-1", dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
    r = _cli("registry-apply", "--new", NEW, "--registry", str(work), "--history", str(hist), "--db", str(db))
    assert r.returncode == 0, r.stderr
    assert open(work, encoding="utf-8").read() == open(NEW, encoding="utf-8").read()     # working registry replaced
    assert len(os.listdir(hist)) == 2                                                     # old + new archived
    pend = Store(str(db)).pending_notifications()
    assert {p["field"] for p in pend} == {"basis_status", "document_ref"} and pend[0]["label"] == "ЖК Теңіз Самал, блок 1"
    # applying the same version again: nothing new, history not duplicated
    r = _cli("registry-apply", "--new", NEW, "--registry", str(work), "--history", str(hist), "--db", str(db))
    assert r.returncode == 0 and r.stdout == "" and len(os.listdir(hist)) == 2
    assert _cli("registry-apply", "--new", str(tmp_path / "nope.csv"), "--registry", str(work),
                "--history", str(hist), "--db", str(db)).returncode == 2


def test_env_inline_comments(tmp_path):
    p = tmp_path / ".env"
    p.write_text('A=anthropic   # comment\nB=  # only comment\nC="x # y"\nD=http://h/#frag\n', encoding="utf-8")
    d = _load(str(p))
    assert d == {"A": "anthropic", "B": "", "C": "x # y", "D": "http://h/#frag"}


# ---------------------------------------------------------------------------------------------- bot / web
def test_bot_subscribe_and_notify(tmp_path, monkeypatch):
    pytest.importorskip("aiogram")
    from bot import main as bot
    from xray.service import Checker
    monkeypatch.setattr(bot, "checker", Checker(OLD, os.path.join(FX, "market_prices.csv"), use_llm=False))
    store = Store(str(tmp_path / "b.db"))
    monkeypatch.setattr(bot, "_store", store)
    assert "Следим за домом" in bot.subscribe_text(5, "TS-1")
    assert "уже следите" in bot.subscribe_text(5, "TS-1")
    assert "нет в текущем реестре" in bot.subscribe_text(5, "NOPE")
    kb = bot.keyboard("r1", "ru", follow=True)
    assert kb.inline_keyboard[-1][0].callback_data == "s:r1" and len(bot.keyboard("r1", "ru").inline_keyboard) == 2
    store.add_events(events(), "v2", {"TS-1": "ЖК Теңіз Самал, блок 1"})
    sent = []

    class FakeBot:
        async def send_message(self, chat, text):
            sent.append((chat, text))

    assert asyncio.run(bot.deliver_once(FakeBot())) == 1          # 2 events of TS-1 → one message
    (chat, text), = sent
    assert chat == 5 and "с 03.12.2026 основание изменилось" in text and "FX-R8" in text and "бастап" in text
    assert asyncio.run(bot.deliver_once(FakeBot())) == 0          # marked as sent
    kb = bot.subs_keyboard(["TS-1"])
    cb = kb.inline_keyboard[0][0].callback_data
    assert cb.startswith("u:") and rd.parse_start_payload(rd.START_PREFIX + cb[2:]) == "TS-1"


def test_web_follow_button(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web import app as web_app
    from xray.service import Checker
    web_app.checker = Checker(OLD, os.path.join(FX, "market_prices.csv"), use_llm=False)
    web_app._store = Store(str(tmp_path / "w.db"))
    c = TestClient(web_app.app)
    data = {"text": "ЖК Демо, корпус 1: бронь за 500 000 тенге", "date": "2026-11-27"}
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "")
    assert c.post("/api/check", data=data).json()["follow_url"] is None
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "adal_test_bot")
    assert c.post("/api/check", data=data).json()["follow_url"] == \
        "https://t.me/adal_test_bot?start=" + rd.start_payload("DEMO-C1")
    web_app._store.add_events([e for e in events() if e["complex_id"] == "TS-1"], "v2")
    page = c.get("/complex/TS-1").text
    assert "t.me/adal_test_bot" in page and "FX-R8" in page and "03.12.2026" in page
