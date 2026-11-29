"""§17.4 contract check: 5 synthetic contracts (one per type, ru + kk) + edge cases. Network-free."""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import os
import shutil

import pytest

from adal import contract as C
from adal import flags_llm
from adal.registry import load_registry

FX = os.path.join(os.path.dirname(__file__), "fixtures")
CT = os.path.join(FX, "contracts")
TODAY = dt.date(2026, 11, 29)


@pytest.fixture(scope="module")
def reg():
    return load_registry(os.path.join(FX, "registry.csv"))


def read(name: str) -> str:
    with open(os.path.join(CT, name), encoding="utf-8") as f:
        return f.read()


def run(name, reg, **kw):
    text = read(name)
    cc = C.check_contract(text, reg, today=TODAY, use_llm=False, **kw)
    assert C.validate_contract(cc, text) == []              # every quote is the exact text at its span
    assert 3 <= len(cc.questions_ru) <= 5 and len(cc.questions_kk) == len(cc.questions_ru)
    return text, cc


EXPECTED = {   # file: (type, developer, BIN, contract date, registry complex, missing)
    "equity_ru.txt": ("equity_participation", "ТОО «Каспий Нур Девелопмент»", "222222222222", "2026-11-20", "KN-2", []),
    "preliminary_kk.txt": ("preliminary_sale", "«Теңіз Құрылыс» ЖШС", "333333333333", "2026-11-12", "TS-1", ["basis_ref"]),
    "booking_ru.txt": ("booking", "ТОО «Демо Строй»", "111111111111", "2026-11-27", "DEMO-C1", ["basis_ref"]),
    "investment_kk.txt": ("investment_or_share", "«Жаңа Қала Инвест» ЖШС", "666666666666", "2026-10-05", "SH-1",
                          ["basis_ref"]),
    "sale_ru.txt": ("sale", "ТОО «Ак Желкен Девелопмент»", "444444444444", "2026-11-25", "AZ-1", []),
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_five_contracts(name, reg):
    text, cc = run(name, reg)
    t, dev, bin_, date, cid, missing = EXPECTED[name]
    assert cc.contract_type == t and cc.type_source == "title"
    assert cc.type_quote and cc.type_quote in text.split("\n\n")[0]          # quote comes from the title
    assert cc.developer_name == dev and cc.developer_bin == bin_
    assert cc.contract_date == date and cc.check_date == date
    assert cc.registry_complex_id == cid and cc.missing == missing


def test_buyer_iin_is_never_the_developer_bin(reg):
    for name in EXPECTED:
        _, cc = run(name, reg)
        assert cc.developer_bin not in ("999999999901", "999999999902")


def test_equity_guarantee_matches_registry(reg):
    _, cc = run("equity_ru.txt", reg)
    (ref,) = cc.basis_refs_found
    assert ref.kind == "guarantee" and ref.number == "ЕГД-2026-17" and ref.date == "2026-01-15"
    checks = {c.field: c for c in cc.registry_checks}
    assert checks["developer_bin"].same and checks["developer"].same and checks["basis"].same
    assert checks["basis"].source_ref == "FX-R2"


def test_kk_guarantee_deposit_is_not_an_operator_guarantee(reg):
    text, cc = run("preliminary_kk.txt", reg)
    assert "кепілдік жарна" in text and cc.basis_refs_found == []
    assert cc.registry["basis_status"] == "confirmed_absent" and cc.registry["source_ref"] == "FX-R4"
    assert any("FX-R4" in q for q in cc.questions_ru)                      # registry fact with its source


def test_registry_row_on_contract_date_and_mismatch(reg):
    _, cc = run("investment_kk.txt", reg)
    # SH-1 is «completed» from 2026-11-10; the contract is dated 2026-10-05 → the «building» row FX-R6
    assert cc.registry["source_ref"] == "FX-R6" and cc.registry["construction_status"] == "building"
    checks = {c.field: c for c in cc.registry_checks}
    assert checks["developer_bin"].same is False and checks["developer"].same is False
    assert any("555555555555" in q and "666666666666" in q for q in cc.questions_ru)


def test_sale_does_not_compare_shared_construction_basis(reg):
    _, cc = run("sale_ru.txt", reg)
    assert "basis_ref" not in C.required("sale") and all(c.field != "basis" for c in cc.registry_checks)
    assert cc.registry["construction_status"] == "completed"


def test_body_mention_does_not_override_title(reg):
    text, cc = run("booking_ru.txt", reg)
    assert "Договор купли-продажи" in text and cc.contract_type == "booking"


@pytest.mark.parametrize("text", [
    "РАСПИСКА\nв получении денежных средств\nЯ, Тестов, получил 1 000 000 тенге.",
    "ДОГОВОР ЗАЙМА\nНастоящий договор не является договором о долевом участии в жилищном строительстве.",
    "ШАРТ\nОсы шарт үлестік қатысу туралы шарт болып табылмайды.",
])
def test_unknown_and_negated(text, reg):
    cc = C.check_contract(text, reg, today=TODAY, use_llm=False)
    assert cc.contract_type == "unknown" and cc.type_quote is None
    assert cc.check_date == TODAY.isoformat() and "contract_date" in cc.missing


def test_preliminary_beats_sale_inside_it(reg):
    cc = C.check_contract("Предварительный договор купли-продажи квартиры № 5", reg, today=TODAY, use_llm=False)
    assert cc.contract_type == "preliminary_sale" and cc.type_quote == "Предварительный договор купли-продажи"


# ---------------------------------------------------------------------------------------------- LLM fallback
def _cfg(tmp_path):
    return flags_llm.LLMConfig(provider="anthropic", model="m", api_key="k", cache_dir=str(tmp_path))


def test_llm_fallback_quote_must_be_exact(reg, tmp_path, monkeypatch):
    text = "ОФЕРТА\nо резервировании жилого помещения в строящемся доме\nСтороны договорились…"
    monkeypatch.setattr(flags_llm, "complete", lambda *a, **k: '{"contract_type": "booking", "quote": "о резервировании жилого помещения"}')
    cc = C.check_contract(text, reg, today=TODAY, llm_cfg=_cfg(tmp_path))
    assert cc.contract_type == "booking" and cc.type_source == "llm" and cc.type_quote == "о резервировании жилого помещения"
    assert C.validate_contract(cc, text) == []


def test_llm_fallback_unverifiable_quote_is_dropped(reg, tmp_path, monkeypatch):
    text = "ОФЕРТА\nСтороны договорились о передаче квартиры."
    monkeypatch.setattr(flags_llm, "complete", lambda *a, **k: '{"contract_type": "booking", "quote": "договор бронирования"}')
    cc = C.check_contract(text, reg, today=TODAY, llm_cfg=_cfg(tmp_path))
    assert cc.contract_type == "unknown" and cc.type_quote is None


def test_llm_not_called_when_rules_decide_or_no_key(reg, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("LLM must not be called")
    monkeypatch.setattr(flags_llm, "complete", boom)
    C.check_contract(read("booking_ru.txt"), reg, today=TODAY, llm_cfg=_cfg(tmp_path))
    off = flags_llm.LLMConfig(provider="anthropic", model="m", api_key="", cache_dir=str(tmp_path))
    assert C.check_contract("ОФЕРТА\nтекст", reg, today=TODAY, llm_cfg=off).contract_type == "unknown"


# ---------------------------------------------------------------------------------------------- xray, PDF, web, bot
pytest.importorskip("PIL")


@pytest.fixture(scope="module")
def checker():
    from xray.service import Checker
    return Checker(os.path.join(FX, "registry.csv"), os.path.join(FX, "market_prices.csv"), use_llm=False)


def test_render_contract_text(checker):
    from xray import render
    res = checker.check_contract_text(read("booking_ru.txt"), TODAY)
    assert res.check["contract_type"] == "booking" and res.note == "DEMO-R1 · 01.11.2026"
    kinds = {q["kind"] for q in res.check["quotes"]}
    assert kinds == {"type", "developer", "bin", "date"}
    assert len(res.spans()) == 4 and res.marked_pages() == [0] and res.pages[0].width == 1080
    st = render.stamp("insufficient_data", None, 300, render.CONTRACT_STAMPS["booking"])
    assert st.mode == "RGBA" and st.getbbox()


def test_broken_quote_means_no_markers(checker):
    res = checker.check_contract_text(read("booking_ru.txt"), TODAY)
    res.check["quotes"][0]["quote"] = "этой цитаты нет"
    assert res.spans() == []


def test_pdf_pages_are_ocred_and_offsets_shift(checker, monkeypatch):
    from PIL import Image
    from xray import ocr
    pages = [Image.new("RGB", (400, 200), "white"), Image.new("RGB", (401, 200), "white")]
    text = read("booking_ru.txt")
    half = text.index("1. Застройщик")
    chunks = [text[:half].rstrip("\n"), text[half:]]

    def fake_ocr(img, lang=None):
        t = chunks[pages.index(img)]
        words, pos = [], 0
        for line_no, line in enumerate(t.split("\n")):
            for w in line.split(" "):
                if w:
                    a = t.index(w, pos)
                    words.append({"text": w, "char_start": a, "char_end": a + len(w), "line": line_no,
                                  "conf": 95.0, "bbox": [0, line_no * 10, 10, line_no * 10 + 9]})
                    pos = a + len(w)
        return t, words

    monkeypatch.setattr(ocr, "pdf_pages", lambda data, **k: pages)
    monkeypatch.setattr(ocr, "ocr", fake_ocr)
    res = checker.check_contract_file(b"%PDF-1.4 fake", TODAY)
    assert res.source == "pdf" and res.page_count == 2 and len(res.pages) == 2
    assert res.text == chunks[0] + ocr.PAGE_SEP + chunks[1]
    w2 = res.words[1][0]
    assert res.text[w2["char_start"]:w2["char_end"]] == w2["text"] and w2["page"] == 1
    assert res.check["contract_type"] == "booking"


@pytest.mark.skipif(shutil.which("pdftoppm") is None, reason="poppler-utils not installed")
def test_pdf_to_images_real():
    from PIL import Image
    from xray import ocr
    buf = io.BytesIO()
    Image.new("RGB", (300, 400), "white").save(buf, format="PDF", save_all=True,
                                               append_images=[Image.new("RGB", (300, 400), "white")])
    assert ocr.is_pdf(buf.getvalue()) and len(ocr.pdf_pages(buf.getvalue(), dpi=50)) == 2


@pytest.fixture(scope="module")
def client(checker, tmp_path_factory):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from adal.db import Store
    from web import app as web_app
    web_app.checker = checker
    web_app._store = Store(str(tmp_path_factory.mktemp("db") / "adal.db"))
    return TestClient(web_app.app)


def test_web_contract(client):
    assert client.get("/contract").status_code == 200
    r = client.post("/api/contract", data={"text": read("equity_ru.txt"), "date": "2026-11-29"})
    assert r.status_code == 200
    d = r.json()
    assert d["check"]["contract_type"] == "equity_participation" and d["check"]["registry_complex_id"] == "KN-2"
    assert d["pages"][0].startswith("data:image/jpeg;base64,") and d["spans"]
    assert d["labels"]["type"]["equity_participation"][0].startswith("Договор о долевом")
    assert client.post("/api/contract", data={"text": " "}).status_code == 400


def test_web_contract_not_stored(client):
    from web import app as web_app
    before = web_app.get_store().connect().execute("SELECT COUNT(*) FROM listings_checked").fetchone()[0]
    client.post("/api/contract", data={"text": read("booking_ru.txt")})
    after = web_app.get_store().connect().execute("SELECT COUNT(*) FROM listings_checked").fetchone()[0]
    assert before == after


def test_bot_contract_mode(checker, monkeypatch):
    pytest.importorskip("aiogram")
    from bot import main as bot
    monkeypatch.setattr(bot, "checker", checker)
    sent = []

    class Chat:
        id = 42

    class Msg:
        chat = Chat()
        text = read("investment_kk.txt")

        async def answer(self, t, **k):
            sent.append(("text", t))

        async def answer_photo(self, p, caption=None, **k):
            sent.append(("photo", caption))

        async def answer_media_group(self, media, **k):
            sent.append(("album", len(media)))

    asyncio.run(bot.cmd_contract(Msg()))
    assert 42 in bot.CONTRACT_MODE
    asyncio.run(bot.on_text(Msg()))
    assert 42 not in bot.CONTRACT_MODE
    kinds = [k for k, _ in sent]
    assert kinds == ["text", "photo", "text"]
    body = sent[-1][1]
    assert "Инвестиционный" in body and "❌ БИН" in body and "666666666666" in body and "не оценка законности" in body
