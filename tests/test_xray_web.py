"""Step 8: xray (render, OCR), service, web API, bot helpers. Network-free."""
from __future__ import annotations

import datetime as dt
import io
import json
import os

import pytest

pytest.importorskip("PIL")

from xray import render  # noqa: E402
from xray.service import Checker, split_advice  # noqa: E402

FX = os.path.join(os.path.dirname(__file__), "fixtures")
DEMO = "ЖК Демо, корпус 1: бронь за 500 000 тенге. Звоните!"
DAY = dt.date(2026, 11, 27)


@pytest.fixture(scope="module")
def checker():
    return Checker(os.path.join(FX, "registry.csv"), os.path.join(FX, "market_prices.csv"), use_llm=False)


def test_text_card_offsets_point_into_original():
    text = "Первая строка,  два пробела.\n\nҚазақша: бронь жасаймыз"
    img, words = render.text_card(text)
    assert img.size[0] == 1080
    assert all(text[w["char_start"]:w["char_end"]] == w["text"] for w in words)


def test_markers_only_for_validated_quotes(checker):
    res = checker.check_text(DEMO, DAY)
    p = res.prediction
    assert p["risk"] == "red"
    assert res.spans() == [(DEMO.index("бронь"), DEMO.index("тенге") + len("тенге"))]
    assert res.note == "DEMO-R1 · 01.11.2026"
    broken = json.loads(json.dumps(p))
    broken["evidence"][0]["quote"] = "этой цитаты нет"
    assert render.quote_spans(broken, DEMO) == []          # fails validate → no marker at all
    boxes = render.marked_boxes(res.words, res.spans())
    assert len(boxes) == 1 and boxes[0][2] > boxes[0][0]
    assert res.image.size[0] == 1080 and res.image.size[1] > 300


def test_partial_word_marker_is_cut():
    words = [{"text": "тенге.", "char_start": 0, "char_end": 6, "line": 0, "bbox": [0, 0, 60, 10]}]
    (x0, _, x1, _), = render.marked_boxes(words, [(0, 5)])
    assert x0 == 0 and x1 == 50


@pytest.mark.parametrize("risk", list(render.STAMPS))
def test_stamp_every_risk(risk):
    st = render.stamp(risk, "R-1 · 01.11.2026", 400)
    assert st.mode == "RGBA" and st.width > 400  # rotated → wider than the frame


def test_stamp_font_has_kazakh_letters():
    f = render.font("stamp", 30)
    if not getattr(f, "path", None):
        pytest.skip("no TrueType font with Cyrillic on this machine")
    assert render.covers(f)


def test_split_advice(checker):
    p = checker.predict(DEMO, DAY)
    head, qs = split_advice(p["advice_ru"])
    assert head.startswith("Высокий риск") and 3 <= len(qs) <= 5
    head_kk, qs_kk = split_advice(p["advice_kk"])
    assert head_kk and len(qs_kk) == len(qs)


def test_ocr_roundtrip_latin():
    pytesseract = pytest.importorskip("pytesseract")
    from xray import ocr
    try:
        pytesseract.get_tesseract_version()
    except Exception:  # noqa: BLE001
        pytest.skip("tesseract binary not installed")
    img, _ = render.text_card("Caspian Nur, block 2. Booking for 500 000 tenge.\nCall now!")
    text, words = ocr.ocr(img, lang="eng")
    assert "500 000" in text and not ocr.is_garbage(text, words)
    assert all(text[w["char_start"]:w["char_end"]] == w["text"] for w in words)


# -- web ----------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def client(checker, tmp_path_factory):
    pytest.importorskip("fastapi")
    pytest.importorskip("openpyxl")
    from fastapi.testclient import TestClient
    from adal.db import Store
    from web import app as web_app
    web_app.checker = checker
    web_app._store = Store(str(tmp_path_factory.mktemp("db") / "adal.db"))
    return TestClient(web_app.app)


def test_web_pages(client):
    for path in ("/", "/journal"):
        r = client.get(path)
        assert r.status_code == 200 and "Adal Baspana" in r.text


def test_web_check_text(client):
    r = client.post("/api/check", data={"text": DEMO, "date": "2026-11-27"})
    assert r.status_code == 200
    d = r.json()
    assert d["prediction"]["risk"] == "red" and d["spans"] == [[19, 41]]
    assert d["advice"]["kk"]["questions"] and d["card"].startswith("data:image/png;base64,")
    assert client.post("/api/check", data={"text": "  "}).status_code == 400


def test_web_journal_sort_and_xlsx(client, checker):
    from openpyxl import load_workbook
    texts = {"A": "ЖК Каспий Нур, корпус 2. Продажа по ДДУ с гарантией Единого оператора.", "B": DEMO,
             "C": "Вторая башня, внесите бронь"}
    preds = [dict(checker.predict(t, DAY), listing_id=k) for k, t in texts.items()]
    lst = [{"listing_id": k, "text": t, "date": "2026-11-27"} for k, t in texts.items()]
    files = {"predictions": ("p.jsonl", "\n".join(json.dumps(p, ensure_ascii=False) for p in preds)),
             "listings": ("l.jsonl", "\n".join(json.dumps(x, ensure_ascii=False) for x in lst))}
    j = client.post("/api/journal", files=files).json()
    assert [r["listing_id"] for r in j["rows"]] == ["B", "C", "A"]          # red → insufficient → green
    assert j["counts"]["red"] == 1 and j["points"] == []                    # fixtures have no lat/lon
    b = j["rows"][0]
    assert b["snippet"][b["mark"][0]:b["mark"][1]] == b["quote"]
    r = client.post("/api/journal.xlsx", files=files, data={"flags": "early_booking"})
    ws = load_workbook(io.BytesIO(r.content)).active
    ids = [ws.cell(i, 7).value for i in range(2, ws.max_row + 1)]
    assert ids == ["B", "C"] and ws.cell(2, 1).fill.fgColor.rgb.endswith("F6D3D8")


def test_journal_map_points_from_registry(tmp_path):
    from adal.registry import load_registry
    from web import journal
    src = open(os.path.join(FX, "registry.csv"), encoding="utf-8").read().splitlines()
    lines = [src[0] + ",lat,lon"] + [ln + ",43.65,51.17" for ln in src[1:]]
    p = tmp_path / "reg.csv"
    p.write_text("\n".join(lines), encoding="utf-8")
    reg = load_registry(str(p))
    j = journal.build([{"listing_id": "X", "complex_id": "DEMO-C1", "risk": "red", "flags": [], "evidence": []},
                       {"listing_id": "Y", "complex_id": "DEMO-C1", "risk": "green", "flags": [], "evidence": []}],
                      {}, reg)
    assert j["points"] == [{"complex_id": "DEMO-C1", "label": "ЖК Демо, корпус 1", "lat": 43.65, "lon": 51.17,
                            "risk": "red", "counts": {"red": 1, "green": 1}}]


# -- bot ----------------------------------------------------------------------------------------
def test_bot_helpers(checker):
    pytest.importorskip("aiogram")
    from bot import main as bot
    res = checker.check_text(DEMO, DAY)
    rid = bot.remember(res)
    kb = bot.keyboard(rid, "ru")
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert datas == [f"q:{rid}", f"l:{rid}", f"f:{rid}"] and all(len(d.encode()) <= 64 for d in datas)
    assert bot.keyboard(rid, "kk").inline_keyboard[0][1].text == "РУС"
    h = bot.advice_html({"risk": "red", "advice_ru": "a <b> & c"}, "ru")
    assert "&lt;b&gt; &amp; c" in h and h.startswith("<b>🔴 Высокий риск</b>")
    assert len(bot.photo_caption(res)) <= 1024


# -- §17.1 trace in web and bot -----------------------------------------------------------------
def test_web_payload_has_trace(client):
    d = client.post("/api/check", data={"text": DEMO, "date": "2026-11-27"}).json()
    kinds = [s["kind"] for s in d["trace"]]
    assert kinds == ["match", "registry", "registry", "text_flag", "verdict"]
    assert d["trace"][3]["evidence_ref"] == 0 and d["trace"][3]["detail"]["quote"] in d["text"]


def test_bot_edits_one_message_per_step(checker, monkeypatch):
    pytest.importorskip("aiogram")
    import asyncio
    from bot import main as bot
    monkeypatch.setattr(bot, "TRACE_STEP_S", 0)

    class FakeMsg:
        def __init__(self):
            self.edits = []

        async def edit_text(self, text):
            self.edits.append(text)

    res = checker.check_text(DEMO, DAY)
    msg = FakeMsg()
    asyncio.run(bot.play_trace(msg, res.trace))
    assert len(msg.edits) == len(res.trace) == 5
    assert msg.edits[0].count("•") == 1 and msg.edits[-1].count("•") == 5
    assert "<b>Итог: высокий риск</b>" in msg.edits[-1]
    assert "«бронь за 500 000 тенге»" in msg.edits[-1]
