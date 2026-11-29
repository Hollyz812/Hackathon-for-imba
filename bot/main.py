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
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
                           Message)

from adal.config import env
from adal.db import Store
from adal.io import warn
from adal.models import parse_date
from adal.registry_diff import START_PREFIX, group_events, group_message, parse_start_payload, start_payload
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
    "Проверить договор: <code>/contract</code>, затем фото или текст договора. PDF всегда проверяется как договор.\n"
    "Дома, за которыми вы следите: <code>/subs</code>.\n\n"
    # TODO(kk-review)
    "<b>Мәміле рентгені</b> — жаңа үйдегі пәтер туралы хабарландыруды тізілім бойынша тексеру.\n"
    "Хабарландыру мәтінін, скриншотты/фотоны немесе дауыстық хабарламаны жіберіңіз."
)
BTN = {  # TODO(kk-review)
    "ru": {"q": "📋 Скопировать вопросы", "lang": "ҚАЗ", "fwd": "📨 Переслать семье", "sub": "🔔 Следить за этим домом",
           "case": "📂 Открыть дело"},
    "kk": {"q": "📋 Сұрақтарды көшіру", "lang": "РУС", "fwd": "📨 Отбасыға жіберу", "sub": "🔔 Осы үйді бақылау",
           "case": "📂 Істі ашу"},
}
Q_TITLE = {"ru": "Вопросы продавцу / застройщику:", "kk": "Сатушыға / құрылыс салушыға сұрақтар:"}
FWD = {"ru": "Проверка объявления о квартире (Adal Baspana)", "kk": "Пәтер туралы хабарландыруды тексеру (Adal Baspana)"}


@dataclass
class Stored:
    png: bytes
    pred: dict
    lang: str = "ru"
    case_url: Optional[str] = None


RESULTS: "OrderedDict[str, Stored]" = OrderedDict()
DATES: dict[int, dt.date] = {}


def case_url(check_id: Optional[int]) -> Optional[str]:
    """§17.7: public link to /case/{id}; needs ADAL_WEB_URL (Telegram refuses localhost links in buttons)."""
    base = (env("ADAL_WEB_URL") or "").strip().rstrip("/")
    if not check_id or not base.startswith(("https://", "http://")):
        return None
    return f"{base}/case/{int(check_id)}"


def remember(res: CheckResult, check_id: Optional[int] = None) -> str:
    rid = uuid.uuid4().hex[:12]
    RESULTS[rid] = Stored(res.png(), res.prediction, case_url=case_url(check_id))
    while len(RESULTS) > MAX_RESULTS:
        RESULTS.popitem(last=False)
    return rid


def advice_html(pred: dict, lang: str) -> str:
    adv = pred.get("advice_kk" if lang == "kk" else "advice_ru") or ""
    return f"<b>{html.escape(verdict(pred.get('risk', ''), lang))}</b>\n\n{html.escape(adv)}"


def keyboard(rid: str, lang: str, follow: bool = False, case: Optional[str] = None) -> InlineKeyboardMarkup:
    b = BTN[lang]
    rows = [
        [InlineKeyboardButton(text=b["q"], callback_data=f"q:{rid}"),
         InlineKeyboardButton(text=b["lang"], callback_data=f"l:{rid}")],
        [InlineKeyboardButton(text=b["fwd"], callback_data=f"f:{rid}")],
    ]
    if follow:  # §17.5: only when the listing is matched to a registry complex
        rows.append([InlineKeyboardButton(text=b["sub"], callback_data=f"s:{rid}")])
    if case:    # §17.7
        rows.append([InlineKeyboardButton(text=b["case"], url=case)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def save_check(res: CheckResult) -> Optional[int]:
    """Anonymize + store the check in var/adal.db (§17.2); never breaks the reply."""
    try:
        return get_store().save_check(res.text, res.prediction, source="bot", registry=checker.ctx.registry,
                                      listing_date=res.date, trace=res.trace)
    except Exception as e:  # noqa: BLE001
        warn(f"bot: could not store the check: {e!r}")
        return None


async def send_result(message: Message, res: CheckResult, status: Optional[Message] = None) -> None:
    if status is not None and res.trace:
        await play_trace(status, res.trace)
    rid = remember(res, save_check(res))
    await message.answer_photo(BufferedInputFile(res.png(), "xray.png"), caption=photo_caption(res))
    await message.answer(advice_html(res.prediction, "ru"),
                         reply_markup=keyboard(rid, "ru", bool(res.prediction.get("complex_id")),
                                               RESULTS[rid].case_url))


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
async def cmd_start(message: Message, command: Optional[CommandObject] = None) -> None:
    cid = parse_start_payload(command.args if command else None)
    if cid:   # deep link from the web «Дело»: t.me/<bot>?start=sub_<complex_id>
        await message.answer(subscribe_text(message.chat.id, cid))
        return
    await message.answer(HELP)


# -- §17.5 subscriptions ------------------------------------------------------------------------
NOTIFY_EVERY_S = 10


def complex_label(cid: str) -> str:
    c = checker.ctx.registry.complexes.get(cid)
    return c.label if c else cid


def subscribe_text(chat_id: int, cid: str) -> str:
    if cid not in checker.ctx.registry.complexes:
        return "Этого корпуса нет в текущем реестре — подписаться нельзя."
    try:
        new = get_store().subscribe(chat_id, cid)
    except Exception as e:  # noqa: BLE001
        warn(f"bot: subscribe failed: {e!r}")
        return "Не получилось сохранить подписку, попробуйте позже."
    label = html.escape(complex_label(cid))
    if not new:
        return f"Вы уже следите за домом: {label}. Список: /subs"
    return (f"🔔 Следим за домом: <b>{label}</b>. Пришлю сообщение, когда в реестре изменится стадия, основание "
            "или застройщик (с источником записи). Список и отписка: /subs\n"
            f"Осы үйді бақылаймыз: <b>{label}</b>. Тізілімде өзгеріс болса, хабарлаймын.")


def subs_keyboard(cids: list[str]) -> Optional[InlineKeyboardMarkup]:
    rows = []
    for cid in cids:
        p = start_payload(cid)
        if p and len(p) <= 62:
            rows.append([InlineKeyboardButton(text=f"✖ {complex_label(cid)}"[:60], callback_data=f"u:{p[len(START_PREFIX):]}")])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


@router.message(Command("subs"))
async def cmd_subs(message: Message) -> None:
    cids = get_store().subscriptions(message.chat.id)
    if not cids:
        await message.answer("Вы пока ни за одним домом не следите. Проверьте объявление и нажмите «🔔 Следить за этим домом».")
        return
    body = "\n".join(f"• {html.escape(complex_label(c))}" for c in cids)
    await message.answer(f"<b>Вы следите за домами:</b>\n{body}\n\nНажмите, чтобы отписаться:",
                         reply_markup=subs_keyboard(cids))


@router.callback_query(F.data.startswith("u:"))
async def cb_unsubscribe(cb: CallbackQuery) -> None:
    cid = parse_start_payload(START_PREFIX + (cb.data or "")[2:])
    if cid and get_store().unsubscribe(cb.message.chat.id, cid):
        await cb.answer("Отписались: " + complex_label(cid)[:150])
        cids = get_store().subscriptions(cb.message.chat.id)
        await cb.message.edit_reply_markup(reply_markup=subs_keyboard(cids))
    else:
        await cb.answer()


def notification_messages(pending: list[dict]) -> list[tuple[int, list[int], str]]:
    """(chat_id, event ids, text) — one message per chat × complex × valid_from × source_ref."""
    by_chat: dict[int, list[dict]] = {}
    for p in pending:
        by_chat.setdefault(p["chat_id"], []).append(p)
    out = []
    for chat, evs in by_chat.items():
        for g in group_events(evs):
            label = g[0].get("label") or complex_label(g[0]["complex_id"])
            ru, kk = group_message(label, g, "ru"), group_message(label, g, "kk")
            out.append((chat, [e["id"] for e in g], f"🔔 <b>Реестр</b>\n{html.escape(ru)}\n\n{html.escape(kk)}"))
    return out


async def deliver_once(bot: Bot) -> int:
    sent = 0
    store = get_store()
    for chat, ids, text in notification_messages(store.pending_notifications()):
        try:
            await bot.send_message(chat, text)
            store.mark_sent(ids, chat)
            sent += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
            break
        except (TelegramBadRequest, TelegramForbiddenError) as e:   # chat gone / bot blocked: do not retry forever
            warn(f"bot: notify {chat} failed: {e!r}")
            store.mark_sent(ids, chat, status="failed")
    return sent


async def notifier(bot: Bot) -> None:
    """§17.5: registry-apply writes events to the DB; this loop delivers them to subscribers."""
    while True:
        try:
            await deliver_once(bot)
        except Exception as e:  # noqa: BLE001
            warn(f"bot: notifier error: {e!r}")
        await asyncio.sleep(NOTIFY_EVERY_S)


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


@router.callback_query(F.data.startswith("s:"))
async def cb_subscribe(cb: CallbackQuery) -> None:
    got = _stored(cb)
    if not got or not got[1].pred.get("complex_id"):
        await cb.answer("Результат устарел — пришлите объявление ещё раз.", show_alert=True)
        return
    await cb.message.answer(subscribe_text(cb.message.chat.id, got[1].pred["complex_id"]))
    await cb.answer()


@router.callback_query(F.data.startswith("l:"))
async def cb_lang(cb: CallbackQuery) -> None:
    got = _stored(cb)
    if not got:
        await cb.answer("Результат устарел — пришлите объявление ещё раз.", show_alert=True)
        return
    rid, st = got
    st.lang = "kk" if st.lang == "ru" else "ru"
    await cb.message.edit_text(advice_html(st.pred, st.lang),
                               reply_markup=keyboard(rid, st.lang, bool(st.pred.get("complex_id")), st.case_url))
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
    asyncio.create_task(notifier(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
