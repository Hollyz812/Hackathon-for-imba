"""§17.6 radar: sources, anonymization on intake, ingest, CLI, journal tabs, certificates. Network-free."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys

import pytest

from adal import radar
from adal.db import Store
from adal.pipeline import Context
from adal.price import load_prices
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
REG, PRICES = os.path.join(FX, "registry.csv"), os.path.join(FX, "market_prices.csv")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = "ЖК Демо, корпус 1: бронь за 500 000 тенге. Звоните +7 701 123 45 67, Айгуль"
NOW = dt.datetime(2026, 11, 29, 6, 0, tzinfo=dt.timezone.utc)


def ctx() -> Context:
    return Context(registry=load_registry(REG), prices=load_prices(PRICES))


def jsonl(*rows) -> bytes:
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8")


# ---------------------------------------------------------------------------------------------- sources
def test_manual_import_anonymizes_on_intake():
    src = radar.ManualImport(jsonl({"listing_id": "A", "date": "2026-11-27", "text": DEMO, "price_kzt": "15 000 000"},
                                   {"listing_id": "B", "text": ""}, {"text": "пишите @ivan_seller"}), "x.jsonl")
    raws = src.fetch(None)
    assert [r.listing_id for r in raws][0] == "A" and raws[1].listing_id.startswith("import-")
    assert raws[0].text == "ЖК Демо, корпус 1: бронь за 500 000 тенге. Звоните <phone>, <name>"
    assert raws[0].date == "2026-11-27" and raws[0].fields["price_kzt"] == "15 000 000"
    assert raws[1].text == "пишите <url>" and len(src.errors) == 1          # B has no text
    csv_src = radar.ManualImport(("listing_id,date,text\nC,2026-11-27,\"" + DEMO + "\"\n").encode(), "x.csv")
    (c,) = csv_src.fetch(None)
    assert c.listing_id == "C" and "<phone>" in c.text and "701" not in c.text


def test_ingest_checks_stores_and_skips_taken(tmp_path):
    st = Store(str(tmp_path / "r.db"))
    raws = radar.ManualImport(jsonl({"listing_id": "A", "date": "2026-11-27", "text": DEMO},
                                    {"listing_id": "A", "date": "2026-11-27", "text": DEMO})).fetch(None)
    s = radar.ingest(raws, ctx(), st, source="import", now=NOW)
    assert (s["new"], s["duplicates"], s["risks"]) == (1, 1, {"red": 1})
    item = st.get(s["ids"][0])
    assert "701" not in item["text"] and "Айгуль" not in item["text"]
    quotes = [e["quote"] for e in item["prediction"]["evidence"] if e["type"] == "text"]
    assert quotes == ["бронь за 500 000 тенге"] and all(q in item["text"] for q in quotes)
    assert item["developer_bin"] == "111111111111" and item["received_at"] == "2026-11-29T06:00:00Z"
    again = radar.ingest(raws, ctx(), st, source="import", now=NOW)
    assert (again["new"], again["duplicates"]) == (0, 2)
    # no date in the listing → the intake day (UTC+5)
    s2 = radar.ingest(radar.ManualImport(jsonl({"listing_id": "N", "text": "просто текст"})).fetch(None), ctx(), st,
                      source="import", now=NOW)
    assert st.get(s2["ids"][0])["listing_date"] == "2026-11-29"


def test_parse_channels_only_public_usernames():
    ok, bad = radar.parse_channels("@aktau_novostroyki, https://t.me/kv_aktau t.me/s/aktau_dom\n#comment "
                                   "https://t.me/+AbCdEf123 https://t.me/joinchat/xyz @AKTAU_NOVOSTROYKI x")
    assert ok == ["aktau_novostroyki", "kv_aktau", "aktau_dom"]
    assert bad == ["https://t.me/+AbCdEf123", "https://t.me/joinchat/xyz", "x"]


def test_telegram_off_without_keys(monkeypatch):
    for k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION", "RADAR_CHANNELS", "RADAR_CHANNELS_FILE"):
        monkeypatch.setenv(k, "")
    src, why = radar.TelegramChannels.from_env()
    assert src is None and "TELEGRAM_API_ID" in why
    monkeypatch.setenv("TELEGRAM_API_ID", "123")
    monkeypatch.setenv("TELEGRAM_API_HASH", "h")
    assert "TELEGRAM_SESSION" in radar.TelegramChannels.from_env()[1]
    monkeypatch.setenv("TELEGRAM_SESSION", "s")
    assert "RADAR_CHANNELS" in radar.TelegramChannels.from_env()[1]


class _Ent:
    def __init__(self, username=None, broadcast=True, megagroup=False):
        self.username, self.broadcast, self.megagroup = username, broadcast, megagroup


class _Msg:
    def __init__(self, id_, date, message):
        self.id, self.date, self.message = id_, date, message


class FakeClient:
    """Stands in for telethon.TelegramClient: same calls the radar makes."""
    def __init__(self, entities, messages, calls):
        self.entities, self.messages, self.calls = entities, messages, calls

    async def connect(self):
        pass

    async def disconnect(self):
        pass

    async def is_user_authorized(self):
        return True

    async def get_entity(self, name):
        if name not in self.entities:
            raise ValueError("No user has that username")
        return self.entities[name]

    async def iter_messages(self, ent, *, reverse, limit, min_id=None, offset_date=None):
        self.calls.append({"min_id": min_id, "offset_date": offset_date, "reverse": reverse})
        for m in self.messages:
            if (min_id is None or m.id > min_id) and (offset_date is None or m.date > offset_date):
                yield m


def test_telegram_reads_open_channels_only(tmp_path):
    st = Store(str(tmp_path / "t.db"))
    t0 = dt.datetime(2026, 11, 28, 20, 0, tzinfo=dt.timezone.utc)
    msgs = [_Msg(1, t0 - dt.timedelta(days=10), "старый пост"),
            _Msg(2, t0, DEMO), _Msg(3, t0 + dt.timedelta(minutes=5), "")]        # 3 = photo without caption
    ents = {"open_ch": _Ent("open_ch"), "group_ch": _Ent("group_ch", broadcast=False, megagroup=True),
            "private_ch": _Ent(None)}
    calls: list = []
    src = radar.TelegramChannels(1, "h", "s", ["open_ch", "group_ch", "private_ch", "missing_ch"], store=st,
                                 client_factory=lambda: FakeClient(ents, msgs, calls))
    (res,) = radar.run([src], ctx(), st, now=NOW)
    assert res["new"] == 1 and res["risks"] == {"red": 1}
    assert len(calls) == 1 and calls[0]["min_id"] is None and calls[0]["offset_date"] is not None
    assert [e.split(":")[0] for e in res["errors"]] == ["group_ch", "private_ch", "missing_ch"]
    (item,) = st.recent(NOW - dt.timedelta(days=1))
    assert item["source"] == "radar" and item["listing_id"] == "tg:open_ch:2"
    assert item["listing_date"] == "2026-11-29"                         # 20:00 UTC = 01:00 UTC+5 next day
    assert "701" not in item["text"] and st.state_get("telegram", "open_ch") == "3"
    # next run: from the remembered message id, only the new post
    msgs.append(_Msg(4, t0 + dt.timedelta(hours=1), "Продам квартиру в ЖК Демо, корпус 1"))
    src2 = radar.TelegramChannels(1, "h", "s", ["open_ch"], store=st,
                                  client_factory=lambda: FakeClient(ents, msgs, calls))
    (res2,) = radar.run([src2], ctx(), st, now=NOW + dt.timedelta(hours=1))
    assert calls[-1]["min_id"] == 3 and res2["new"] == 1 and st.state_get("telegram", "open_ch") == "4"


def test_failing_source_does_not_stop_others(tmp_path):
    class Broken:
        name, db_source = "telegram", "radar"

        def fetch(self, since):
            raise RuntimeError("network down")
    st = Store(str(tmp_path / "f.db"))
    res = radar.run([Broken(), radar.ManualImport(jsonl({"listing_id": "A", "text": DEMO}))], ctx(), st, now=NOW)
    assert res[0]["error"] == "network down" and res[1]["new"] == 1


# ---------------------------------------------------------------------------------------------- CLI
def _cli(*args):
    env = {**os.environ, "TELEGRAM_API_ID": "", "TELEGRAM_API_HASH": "", "TELEGRAM_SESSION": "", "RADAR_CHANNELS": ""}
    return subprocess.run([sys.executable, "-m", "adal.cli", *args], cwd=ROOT, capture_output=True, text=True, env=env)


def test_cli_radar_run_import(tmp_path):
    f = tmp_path / "in.jsonl"
    f.write_bytes(jsonl({"listing_id": "A", "date": "2026-11-27", "text": DEMO}))
    db = tmp_path / "c.db"
    args = ("radar", "run", "--import", str(f), "--registry", REG, "--prices", PRICES, "--db", str(db), "--no-llm")
    r = _cli(*args)
    assert r.returncode == 0, r.stderr
    assert "Telegram source is off" in r.stderr and "new 1" in r.stderr
    assert "already taken 1" in _cli(*args).stderr
    assert _cli("radar", "run", "--import", str(tmp_path / "nope.jsonl"), "--db", str(db)).returncode == 2


def test_predict_path_does_not_load_radar():
    r = subprocess.run([sys.executable, "-c", "import sys, adal.cli; "
                        "print(any(m in sys.modules for m in ('adal.radar', 'telethon', 'weasyprint', 'adal.db')))"],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.stdout.strip() == "False", r.stderr


# ---------------------------------------------------------------------------------------------- web
@pytest.fixture()
def client(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web import app as web_app
    from xray.service import Checker
    web_app.checker = Checker(REG, PRICES, use_llm=False)
    web_app._store = Store(str(tmp_path / "w.db"))
    return TestClient(web_app.app), web_app


def test_web_import_today_and_developers(client):
    c, web_app = client
    body = jsonl({"listing_id": "A", "date": "2026-11-27", "text": DEMO}, {"listing_id": "B", "text": "квартира"})
    s = c.post("/api/radar/import", files={"file": ("a.jsonl", body, "application/json")}).json()
    assert (s["new"], s["risks"]) == (2, {"red": 1, "insufficient_data": 1})
    j = c.get("/api/radar").json()                             # default: since the start of today (UTC+5)
    assert [r["risk"] for r in j["rows"]] == ["red", "insufficient_data"] and j["counts"]["red"] == 1
    red = j["rows"][0]
    assert red["check_id"] and red["mark"] and red["snippet"][red["mark"][0]:red["mark"][1]] == "бронь за 500 000 тенге"
    # «since the last visit»: a listing taken in before it is not new
    later = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    radar.ingest(radar.ManualImport(jsonl({"listing_id": "OLD", "text": DEMO})).fetch(None), ctx(), web_app._store,
                 source="import", now=dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2))
    assert "OLD" not in {r["listing_id"] for r in c.get("/api/radar", params={"since": later}).json()["rows"]}
    hour_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert {r["listing_id"] for r in c.get("/api/radar", params={"since": hour_ago}).json()["rows"]} == {"A", "B"}
    assert len(c.get("/api/radar", params={"days": 30}).json()["rows"]) == 3
    d = c.get("/api/radar/developers", params={"days": 7}).json()
    assert d["no_bin"] == 1 and d["rows"][0]["bin"] == "111111111111" and d["rows"][0]["risks"]["red"] == 2
    assert d["rows"][0]["names"] and d["rows"][0]["flags"][0][1] == 2
    x = c.get("/api/radar.xlsx", params={"days": 30, "risks": "red"})
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_since_bounds(client):
    _, web_app = client
    now = dt.datetime.now(dt.timezone.utc)
    start = web_app._since(None, None).astimezone(dt.timezone(dt.timedelta(hours=5)))
    assert (start.hour, start.minute) == (0, 0)
    assert web_app._since("2001-01-01T00:00:00Z", None) >= now - dt.timedelta(days=32)
    assert web_app._since("garbage", None) == web_app._since(None, None)


def test_certificates(client):
    c, web_app = client
    c.post("/api/radar/import", files={"file": ("a.jsonl", jsonl({"listing_id": "A", "date": "2026-11-27",
                                                                  "text": DEMO}), "application/json")})
    cid = c.get("/api/radar").json()["rows"][0]["check_id"]
    h = c.get(f"/cert/listing/{cid}", params={"format": "html"})
    assert h.status_code == 200
    page = h.text
    assert "Предварительная проверка, не является юридическим заключением." in page
    assert "DEMO-R1" in page and "01.11.2026" in page and "<mark>бронь за 500 000 тенге</mark>" in page
    assert "&lt;phone&gt;" in page and "701" not in page
    kk = c.get(f"/cert/listing/{cid}", params={"format": "html", "lang": "kk"}).text
    assert "заңгерлік қорытынды болып табылмайды" in kk
    dev = c.get("/cert/developer/111111111111", params={"format": "html"}).text
    assert "БИН 111111111111" in dev and "DEMO-R1" in dev and "не содержит оценки застройщика" in dev
    assert c.get("/cert/listing/999999").status_code == 404
    assert c.get("/cert/developer/123").status_code == 404
    from web import cert
    r = c.get(f"/cert/listing/{cid}")
    if cert.pdf_available():
        assert r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"
    else:                                                       # no WeasyPrint → the same certificate as HTML
        assert r.headers["content-type"].startswith("text/html") and "WeasyPrint" in r.text
