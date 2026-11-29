"""Telegram bot (aiogram 3): text, photo, image document, voice → «рентген» picture + advice (CLAUDE.md §13).

Run: `make bot` (TELEGRAM_BOT_TOKEN in .env; registry/prices from ADAL_REGISTRY / ADAL_PRICES or data/).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import os
import sys
import tempfile
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
                           Message)

from adal.config import env
from adal.db import Store
from adal.io import warn
from adal.models import parse_date
from xray.ocr import OCRUnavailable
from adal.contract import BASIS_LABEL, REQ_LABEL, STATUS_LABEL, TYPE_LABEL
from xray.service import Checker, CheckResult, ContractResult, split_advice, verdict
from xray.stt import STTUnavailable

router = Router()
checker = Checker()
MAX_RESULTS = 500

HELP = (
    "<b>Рентген сделки</b> — проверка объявления о квартире в новостройке по реестру.\n"
    "Пришлите текст объявления, скриншот/фото или голосовое сообщение.\n"
    "Дата проверки — сегодня; другая: <code>/date 2026-11-27</code>, сброс: <code>/date reset</code>.\n"
    "Проверить договор: <code>/contract</code>, затем фото или текст договора. PDF всегда проверяется как договор.\n\n"
    # TODO(kk-review)
    "<b>Мәміле рентгені</b> — жаңа үйдегі пәтер туралы хабарландыруды тізілім бойынша тексеру.\n"
    "Хабарландыру мәтінін, скриншотты/фотоны немесе дауыстық хабарламаны жіберіңіз."
)
BTN = {  # TODO(kk-review)
    "ru": {"q": "📋 Скопировать вопросы", "lang": "ҚАЗ", "fwd": "📨 Переслать семье"},
    "kk": {"q": "📋 Сұрақтарды көшіру", "lang": "РУС", "fwd": "📨 Отбасыға жіберу"},
}
Q_TITLE = {"ru": "Вопросы продавцу / застройщику:", "kk": "Сатушыға / құрылыс салушыға сұрақтар:"}
FWD = {"ru": "Проверка объявления о квартире (Adal Baspana)", "kk": "Пәтер туралы хабарландыруды тексеру (Adal Baspana)"}


@dataclass
class Stored:
    png: bytes
    pred: dict
    lang: str = "ru"


RESULTS: "OrderedDict[str, Stored]" = OrderedDict()
DATES: dict[int, dt.date] = {}


def remember(res: CheckResult) -> str:
    rid = uuid.uuid4().hex[:12]
    RESULTS[rid] = Stored(res.png(), res.prediction)
    while len(RESULTS) > MAX_RESULTS:
        RESULTS.popitem(last=False)
    return rid


def advice_html(pred: dict, lang: str) -> str:
    adv = pred.get("advice_kk" if lang == "kk" else "advice_ru") or ""
    return f"<b>{html.escape(verdict(pred.get('risk', ''), lang))}</b>\n\n{html.escape(adv)}"


def keyboard(rid: str, lang: str) -> InlineKeyboardMarkup:
    b = BTN[lang]
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=b["q"], callback_data=f"q:{rid}"),
         InlineKeyboardButton(text=b["lang"], callback_data=f"l:{rid}")],
        [InlineKeyboardButton(text=b["fwd"], callback_data=f"f:{rid}")],
    ])


def photo_caption(res: CheckResult, lang: str = "ru") -> str:
    cap = verdict(res.prediction.get("risk", ""), lang)
    if res.caption:
        cap += "\n" + res.caption
    return html.escape(cap[:1000])


def check_date(chat_id: int) -> dt.date:
    return DATES.get(chat_id) or dt.date.today()


TRACE_STEP_S = 0.8   # pause between edits of the trace message (Telegram edit rate limits)
KIND = {"match": "Объект", "registry": "Реестр", "text_flag": "Текст", "price": "Цена", "verdict": "Итог"}


def trace_html(trace: list[dict], upto: int) -> str:
    """§17.1: the first `upto` check steps as one message."""
    lines = ["<b>Ход проверки</b>"]
    for s in trace[:upto]:
        title = html.escape(s.get("title_ru") or "")
        if s.get("kind") == "verdict":
            title = f"<b>{title}</b>"
        lines.append(f"• <i>{KIND.get(s.get('kind'), '')}</i> — {title}")
    return "\n".join(lines)


async def _edit(msg: Message, text: str) -> None:
    for _ in range(3):
        try:
            await msg.edit_text(text)
            return
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except TelegramBadRequest:  # "message is not modified" etc.
            return


async def play_trace(status: Message, trace: list[dict]) -> None:
    """One message, edited step by step (edit_message_text), then the x-ray picture is sent."""
    for i in range(1, len(trace) + 1):
        await _edit(status, trace_html(trace, i))
        if i < len(trace):
            await asyncio.sleep(TRACE_STEP_S)


_store: Optional[Store] = None


def save_check(res: CheckResult) -> Optional[int]:
    """Anonymize + store the check in var/adal.db (§17.2); never breaks the reply."""
    global _store
    try:
        if _store is None:
            _store = Store()
        return _store.save_check(res.text, res.prediction, source="bot", registry=checker.ctx.registry,
                                 listing_date=res.date)
    except Exception as e:  # noqa: BLE001
        warn(f"bot: could not store the check: {e!r}")
        return None


async def send_result(message: Message, res: CheckResult, status: Optional[Message] = None) -> None:
    if status is not None and res.trace:
        await play_trace(status, res.trace)
    save_check(res)
    rid = remember(res)
    await message.answer_photo(BufferedInputFile(res.png(), "xray.png"), caption=photo_caption(res))
    await message.answer(advice_html(res.prediction, "ru"), reply_markup=keyboard(rid, "ru"))


# -- §17.4 contracts ----------------------------------------------------------------------------
CONTRACT_MODE: set[int] = set()     # chats whose next photo / text is a contract (after /contract)
MAX_PAGE_PHOTOS = 4                 # first page + up to 3 more pages with markers
CHECK_MARK = {True: "✅", False: "❌", None: "➖"}
CMP_FIELD = {"developer_bin": "БИН", "developer": "Застройщик", "basis": "Основание"}


def _d(iso: Optional[str]) -> str:
    return dt.date.fromisoformat(iso).strftime("%d.%m.%Y") if iso else "—"


def contract_html(c: dict) -> str:
    """Facts only: type (by title) with quote, found / missing requisites, registry on the contract date."""
    e = html.escape
    lines = [f"<b>📄 {e(TYPE_LABEL[c['contract_type']][0])}</b>"]
    if c.get("type_quote"):
        lines.append(f"Заголовок: «{e(' '.join(c['type_quote'].split()))}»")
    lines.append("<i>Тип определён по тексту документа. Это не оценка законности договора.</i>\n")
    found = []
    if c.get("developer_name"):
        found.append(f"• Застройщик: {e(c['developer_name'])}")
    if c.get("developer_bin"):
        found.append(f"• БИН: <code>{e(c['developer_bin'])}</code>")
    if c.get("contract_date"):
        found.append(f"• Дата договора: {_d(c['contract_date'])}")
    for r in c.get("basis_refs_found") or []:
        found.append(f"• Основание: «{e(' '.join(r['quote'].split()))}»")
    if found:
        lines += ["<b>Найдено в тексте:</b>"] + found
    if c.get("missing"):
        lines += ["<b>Не найдено в тексте:</b>"] + [f"• {e(REQ_LABEL[k][0])}" for k in c["missing"]]
    reg = c.get("registry")
    if reg:
        lines.append(f"\n<b>Реестр на {_d(reg['on_date'])}:</b> {e(reg['label'])}")
        if reg.get("active"):
            st = STATUS_LABEL.get(reg.get("construction_status") or "unknown", ("—",))[0]
            bs = BASIS_LABEL.get(reg.get("basis_status") or "unknown", ("—",))[0]
            doc = f" {reg['document_ref']}" if reg.get("document_ref") else ""
            lines.append(f"Стадия: {e(st)}; основание: {e(bs + doc)} ({e(reg.get('source_ref') or '—')})")
        for x in c.get("registry_checks") or []:
            lines.append(f"{CHECK_MARK[x['same']]} {CMP_FIELD.get(x['field'], x['field'])}: договор "
                         f"{e(x.get('contract') or '—')} / реестр {e(x.get('registry') or '—')}")
    else:
        lines.append("\nОбъект в реестре не найден — сверка недоступна.")
    qs = c.get("questions_ru") or []
    if qs:
        lines.append("\n<b>Вопросы застройщику / продавцу:</b>")
        lines.append("<pre>" + e("\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1))) + "</pre>")
    return "\n".join(lines)[:4000]


async def send_contract(message: Message, res: ContractResult, status: Optional[Message] = None) -> None:
    if res.garbage:
        shown = html.escape(res.text.strip()[:3000]) or "—"
        msg = ("Не удалось уверенно распознать текст договора. Вот что получилось:\n"
               f"<pre>{shown}</pre>\nПришлите текст договора сообщением после /contract.")
        if status is not None:
            await _edit(status, msg)
        else:
            await message.answer(msg)
        return
    if status is not None:
        await _edit(status, "📄 Договор проверен.")
    pages = [0] + [i for i in res.marked_pages() if i != 0][:MAX_PAGE_PHOTOS - 1]
    cap = html.escape((TYPE_LABEL[res.check["contract_type"]][0] + "\n" + res.caption)[:1000])
    if len(pages) == 1:
        await message.answer_photo(BufferedInputFile(res.png(0), "contract.png"), caption=cap)
    else:
        media = [InputMediaPhoto(media=BufferedInputFile(res.png(i), f"page{i + 1}.png"),
                                 caption=cap if n == 0 else None) for n, i in enumerate(pages)]
        await message.answer_media_group(media)
    await message.answer(contract_html(res.check))


async def _contract_file(message: Message, file) -> None:
    status = await message.answer("📄 Распознаю договор…")
    buf = await message.bot.download(file)
    try:
        res = await asyncio.to_thread(checker.check_contract_file, buf.getvalue(), check_date(message.chat.id))
    except OCRUnavailable:
        await _edit(status, "Распознавание фото и PDF сейчас недоступно. Пришлите текст договора после /contract.")
        return
    except ValueError:
        await _edit(status, "Не удалось открыть файл. Пришлите PDF или фото договора.")
        return
    await send_contract(message, res, status)


# -- commands -----------------------------------------------------------------------------------
@router.message(CommandStart())
@router.message(Command("help"))
async def cmd_start(message: Message) -> None:
    await message.answer(HELP)


@router.message(Command("contract"))
async def cmd_contract(message: Message) -> None:
    CONTRACT_MODE.add(message.chat.id)
    await message.answer("Пришлите фото, PDF или текст договора — проверю тип документа, реквизиты застройщика "
                         "и основание по реестру. Это не оценка законности договора.")


@router.message(Command("date"))
async def cmd_date(message: Message, command: CommandObject) -> None:
    arg = (command.args or "").strip()
    if arg.lower() in ("reset", "сброс", ""):
        DATES.pop(message.chat.id, None)
        await message.answer(f"Дата проверки: сегодня ({dt.date.today():%d.%m.%Y}).")
        return
    d = parse_date(arg)
    if d is None:
        await message.answer("Не понял дату. Пример: <code>/date 2026-11-27</code> или <code>/date 27.11.2026</code>")
        return
    DATES[message.chat.id] = d
    await message.answer(f"Дата проверки: {d:%d.%m.%Y}.")


# -- inputs -------------------------------------------------------------------------------------
@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message) -> None:
    if message.chat.id in CONTRACT_MODE:
        CONTRACT_MODE.discard(message.chat.id)
        res = await asyncio.to_thread(checker.check_contract_text, message.text, check_date(message.chat.id))
        await send_contract(message, res)
        return
    status = await message.answer("🔎 Проверяю…")
    res = await asyncio.to_thread(checker.check_text, message.text, check_date(message.chat.id))
    await send_result(message, res, status)


async def _image(message: Message, file) -> None:
    status = await message.answer("🔎 Распознаю текст на картинке…")
    buf = await message.bot.download(file)
    try:
        res = await asyncio.to_thread(checker.check_image, buf.getvalue(), check_date(message.chat.id))
    except OCRUnavailable:
        await _edit(status, "Распознавание текста сейчас недоступно. Пришлите текст объявления сообщением.")
        return
    if res.garbage:
        shown = html.escape(res.text.strip()[:3000]) or "—"
        await _edit(status, "Не удалось уверенно распознать текст. Вот что получилось:\n"
                            f"<pre>{shown}</pre>\nПришлите, пожалуйста, исправленный текст сообщением.")
        return
    await send_result(message, res, status)


@router.message(F.photo)
async def on_photo(message: Message) -> None:
    if message.chat.id in CONTRACT_MODE:
        CONTRACT_MODE.discard(message.chat.id)
        await _contract_file(message, message.photo[-1])
        return
    await _image(message, message.photo[-1])


@router.message(F.document)
async def on_document(message: Message) -> None:
    mime = message.document.mime_type or ""
    if mime == "application/pdf" or (message.document.file_name or "").lower().endswith(".pdf"):
        CONTRACT_MODE.discard(message.chat.id)          # a PDF is always a contract
        await _contract_file(message, message.document)
        return
    if message.chat.id in CONTRACT_MODE and mime.startswith("image/"):
        CONTRACT_MODE.discard(message.chat.id)
        await _contract_file(message, message.document)
        return
    if not mime.startswith("image/"):
        await message.answer("Пришлите картинку (скриншот/фото), текст или голосовое сообщение.")
        return
    await _image(message, message.document)


@router.message(F.voice | F.audio)
async def on_voice(message: Message) -> None:
    media = message.voice or message.audio
    status = await message.answer("🔎 Расшифровываю голосовое…")
    fd, path = tempfile.mkstemp(suffix=".ogg")
    os.close(fd)
    try:
        await message.bot.download(media, destination=path)
        res = await asyncio.to_thread(checker.check_voice, path, check_date(message.chat.id))
    except STTUnavailable:
        await _edit(status, "Голосовые сообщения пока не настроены. Пришлите текст объявления.")
        return
    finally:
        os.unlink(path)
    await send_result(message, res, status)


# -- buttons ------------------------------------------------------------------------------------
def _stored(cb: CallbackQuery) -> Optional[tuple[str, Stored]]:
    rid = (cb.data or "").split(":", 1)[-1]
    st = RESULTS.get(rid)
    return (rid, st) if st else None


@router.callback_query(F.data.startswith("q:"))
async def cb_questions(cb: CallbackQuery) -> None:
    got = _stored(cb)
    if not got:
        await cb.answer("Результат устарел — пришлите объявление ещё раз.", show_alert=True)
        return
    _, st = got
    _, qs = split_advice(st.pred.get("advice_kk" if st.lang == "kk" else "advice_ru") or "")
    body = "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1)) or "—"
    # <pre> is tap-to-copy in Telegram clients
    await cb.message.answer(f"{Q_TITLE[st.lang]}\n<pre>{html.escape(body)}</pre>")
    await cb.answer()


@router.callback_query(F.data.startswith("l:"))
async def cb_lang(cb: CallbackQuery) -> None:
    got = _stored(cb)
    if not got:
        await cb.answer("Результат устарел — пришлите объявление ещё раз.", show_alert=True)
        return
    rid, st = got
    st.lang = "kk" if st.lang == "ru" else "ru"
    await cb.message.edit_text(advice_html(st.pred, st.lang), reply_markup=keyboard(rid, st.lang))
    await cb.answer()


@router.callback_query(F.data.startswith("f:"))
async def cb_forward(cb: CallbackQuery) -> None:
    got = _stored(cb)
    if not got:
        await cb.answer("Результат устарел — пришлите объявление ещё раз.", show_alert=True)
        return
    _, st = got
    head, _ = split_advice(st.pred.get("advice_kk" if st.lang == "kk" else "advice_ru") or "")
    cap = f"{FWD[st.lang]}\n<b>{html.escape(verdict(st.pred.get('risk', ''), st.lang))}</b>\n{html.escape(head[:700])}"
    await cb.message.answer_photo(BufferedInputFile(st.png, "xray.png"), caption=cap)
    await cb.answer()


async def main() -> None:
    token = env("TELEGRAM_BOT_TOKEN")
    if not token:
        print("TELEGRAM_BOT_TOKEN is empty (.env)", file=sys.stderr)
        raise SystemExit(1)
    bot = Bot(token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    info = checker.registry_info()
    print(f"[bot] registry: {info['complexes']} complexes, snapshot {info['snapshot']}", file=sys.stderr)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
