"""§17.6 radar for the government agency: sources → anonymize on intake → pipeline → `listings_checked`.

Sources implement `fetch(since) -> Iterable[RawListing]`:
  * `ManualImport` – a JSONL / CSV file uploaded in the journal (or `adal radar run --import FILE`);
  * `TelegramChannels` – **open** (public, broadcast) channels from `RADAR_CHANNELS`, read through the official
    Telegram API (Telethon) with a user session the operator created once with `adal radar login`.
    No keys / session / channel list → the source is off. Invite links, private channels and groups are never read.

Every text is anonymized inside the source (`<phone>`, `<name>`, `<url>`): the raw contacts never leave `fetch`,
the pipeline runs on the anonymized text, so evidence quotes are exact substrings of what is stored.
`make predict` never imports this module.
"""
from __future__ import annotations

import asyncio
import csv
import dataclasses
import datetime as dt
import hashlib
import io
import json
import os
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional, Protocol

from pydantic import ValidationError

from . import flags_llm, flags_rules
from .anonymize import anonymize
from .config import env
from .db import Store, iso, utcnow
from .io import warn
from .models import Listing
from .pipeline import Context, safe_check

LISTING_FIELDS = ("date", "price_kzt", "area_m2", "address_raw", "district_id", "source")
FIRST_DAYS = 3            # first read of a channel: posts of the last N days (RADAR_FIRST_DAYS)
CHANNEL_LIMIT = 500       # at most N new posts per channel per run (RADAR_LIMIT)


def local_tz() -> dt.timezone:
    return dt.timezone(dt.timedelta(hours=float(env("ADAL_UTC_OFFSET") or 5)))   # Aktau: UTC+5


@dataclass
class RawListing:
    listing_id: str
    text: str                                   # already anonymized
    date: Optional[str] = None                  # YYYY-MM-DD
    origin: Optional[str] = None                # channel username / file name
    fields: dict = field(default_factory=dict)  # price_kzt, area_m2, address_raw, district_id, source (import only)


class Source(Protocol):
    name: str          # radar_state.source
    db_source: str     # listings_checked.source

    def fetch(self, since: Optional[dt.datetime]) -> Iterable[RawListing]: ...


# ---------------------------------------------------------------------------------------------- manual import
class ManualImport:
    """JSONL (one listing per line, or a JSON array) or CSV with the listing columns of §4."""
    name = "import"
    db_source = "import"

    def __init__(self, data: bytes, filename: str = ""):
        self.data, self.filename = data, filename or "upload"
        self.errors: list[str] = []

    def _records(self) -> list[dict]:
        text = self.data.decode("utf-8-sig", errors="replace")
        head = text.lstrip()[:1]
        if self.filename.lower().endswith(".csv") or (head and head not in "{["):
            return list(csv.DictReader(io.StringIO(text)))
        if head == "[":
            try:
                v = json.loads(text)
                return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
            except ValueError as e:
                self.errors.append(f"JSON: {e}")
                return []
        out = []
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                v = json.loads(line)
            except ValueError:
                self.errors.append(f"строка {n}: не JSON")
                continue
            if isinstance(v, dict):
                out.append(v)
        return out

    def fetch(self, since: Optional[dt.datetime] = None) -> list[RawListing]:
        """`since` is not used: a file is taken in whole (already taken listing_ids are skipped by `ingest`)."""
        out = []
        for n, r in enumerate(self._records(), 1):
            raw = r.get("text")
            if raw is None or not str(raw).strip():
                self.errors.append(f"запись {n}: нет текста")
                continue
            raw = str(raw)
            lid = str(r.get("listing_id") or "").strip() or \
                "import-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
            text, _ = anonymize(raw)
            fields = {k: r.get(k) for k in LISTING_FIELDS if r.get(k) not in (None, "")}
            fields.pop("date", None)
            out.append(RawListing(lid, text, (str(r.get("date")).strip() or None) if r.get("date") else None,
                                  self.filename, fields))
        return out


# ---------------------------------------------------------------------------------------------- telegram
_USERNAME = r"[A-Za-z][A-Za-z0-9_]{3,31}"
_CHANNEL = re.compile(rf"^(?:https?://)?(?:t\.me|telegram\.me)/(?:s/)?({_USERNAME})/?$|^@?({_USERNAME})$")


def parse_channels(spec: str) -> tuple[list[str], list[str]]:
    """«@a, https://t.me/b t.me/s/c» → (["a","b","c"], rejected). Invite links (t.me/+…, joinchat) are rejected:
    only open channels with a public username are read."""
    ok, bad = [], []
    for tok in re.split(r"[\s,;]+", spec or ""):
        tok = tok.strip()
        if not tok or tok.startswith("#"):
            continue
        m = _CHANNEL.match(tok)
        name = (m.group(1) or m.group(2)) if m else None
        if name and name.lower() not in [x.lower() for x in ok]:
            ok.append(name)
        elif not name:
            bad.append(tok)
    return ok, bad


def channels_from_env() -> tuple[list[str], list[str]]:
    spec = env("RADAR_CHANNELS") or ""
    path = env("RADAR_CHANNELS_FILE") or ""
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            spec += "\n" + "\n".join(line.split("#", 1)[0] for line in f)
    return parse_channels(spec)


def is_open_channel(entity) -> bool:
    """A broadcast channel with a public username (not a group, not a private / invite-only channel)."""
    names = [getattr(entity, "username", None)] + [getattr(u, "username", None)
                                                   for u in (getattr(entity, "usernames", None) or [])]
    return bool(getattr(entity, "broadcast", False)) and any(names) and not getattr(entity, "megagroup", False)


class TelegramChannels:
    name = "telegram"
    db_source = "radar"

    def __init__(self, api_id: int, api_hash: str, session: str, channels: list[str], *,
                 store: Optional[Store] = None, limit: int = CHANNEL_LIMIT, first_days: int = FIRST_DAYS,
                 client_factory=None):
        self.api_id, self.api_hash, self.session = api_id, api_hash, session
        self.channels, self.store, self.limit, self.first_days = channels, store, limit, first_days
        self.client_factory = client_factory
        self.cursors: dict[str, int] = {}
        self.errors: list[str] = []

    @classmethod
    def from_env(cls, store: Optional[Store] = None) -> tuple[Optional["TelegramChannels"], str]:
        """(source, "") or (None, why it is off)."""
        api_id, api_hash, session = (env(k) or "" for k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION"))
        channels, bad = channels_from_env()
        for b in bad:
            warn(f"radar: «{b}» is not an open channel username – skipped (invite links / private chats are not read)")
        if not (api_id.strip() and api_hash.strip()):
            return None, "TELEGRAM_API_ID / TELEGRAM_API_HASH are empty"
        if not session.strip():
            return None, "TELEGRAM_SESSION is empty (create it once with `adal radar login`)"
        if not channels:
            return None, "RADAR_CHANNELS is empty"
        if not api_id.strip().isdigit():
            return None, "TELEGRAM_API_ID must be a number"
        try:
            import telethon  # noqa: F401
        except ImportError:
            return None, "telethon is not installed"
        return cls(int(api_id), api_hash.strip(), session.strip(), channels, store=store,
                   limit=int(env("RADAR_LIMIT") or CHANNEL_LIMIT),
                   first_days=int(env("RADAR_FIRST_DAYS") or FIRST_DAYS)), ""

    def _client(self):
        if self.client_factory is not None:
            return self.client_factory()
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        return TelegramClient(StringSession(self.session), self.api_id, self.api_hash)

    def _cursor(self, name: str) -> Optional[int]:
        v = self.store.state_get(self.name, name.lower()) if self.store else None
        return int(v) if v and v.isdigit() else None

    async def _afetch(self, since: Optional[dt.datetime]) -> list[RawListing]:
        out: list[RawListing] = []
        client = self._client()
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise RuntimeError("Telegram session is not authorized – run `adal radar login`")
            tz = local_tz()
            for name in self.channels:
                try:
                    ent = await client.get_entity(name)
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f"{name}: {e.__class__.__name__}")
                    continue
                if not is_open_channel(ent):
                    self.errors.append(f"{name}: not an open channel – skipped")
                    continue
                last = self._cursor(name)
                kw: dict = {"reverse": True, "limit": self.limit}
                if last:
                    kw["min_id"] = last
                else:
                    kw["offset_date"] = since or (utcnow() - dt.timedelta(days=self.first_days))
                top = last or 0
                async for m in client.iter_messages(ent, **kw):
                    top = max(top, int(m.id))
                    raw = getattr(m, "message", None) or ""
                    if not raw.strip():
                        continue
                    text, _ = anonymize(raw)          # raw contacts never leave the source
                    day = m.date.astimezone(tz).date().isoformat() if getattr(m, "date", None) else None
                    out.append(RawListing(f"tg:{name.lower()}:{m.id}", text, day, name))
                if top:
                    self.cursors[name.lower()] = top
        finally:
            await client.disconnect()
        return out

    def fetch(self, since: Optional[dt.datetime] = None) -> list[RawListing]:
        return asyncio.run(self._afetch(since))

    def commit(self, store: Store, now: Optional[dt.datetime] = None) -> None:
        """Remember the last read message per channel (after the batch was stored)."""
        for k, v in self.cursors.items():
            store.state_set(self.name, k, str(v), now)


# ---------------------------------------------------------------------------------------------- intake
def ingest(raws: Iterable[RawListing], ctx: Context, store: Store, *, source: str,
           llm_cfg: Optional[flags_llm.LLMConfig] = None, now: Optional[dt.datetime] = None) -> dict:
    """Check and store new listings (already anonymized). Same source + listing_id taken before → skipped."""
    now = now or utcnow()
    today = now.astimezone(local_tz()).date()
    raws = list(raws)
    summary = {"received": len(raws), "new": 0, "duplicates": 0, "invalid": 0,
               "risks": {}, "ids": [], "llm_calls": 0}
    items: list[Listing] = []
    seen: set[str] = set()
    for r in raws:
        if r.listing_id in seen or store.has_listing(source, r.listing_id):
            summary["duplicates"] += 1
            continue
        seen.add(r.listing_id)
        try:
            lst = Listing.model_validate({**r.fields, "listing_id": r.listing_id, "text": r.text, "date": r.date})
        except ValidationError:
            summary["invalid"] += 1
            continue
        if lst.date is None:
            lst.date = today
        items.append(lst)
    need = {it.listing_id: it.text for it in items
            if flags_rules.needs_llm(it.text, flags_rules.detect(it.text, keep_rejected=True))}
    hits: dict = {}
    if need:
        cfg = llm_cfg if llm_cfg is not None else dataclasses.replace(flags_llm.LLMConfig.from_env(), api_key="")
        hits, st = flags_llm.classify(need, cfg)
        summary["llm_calls"] = st.calls
    c = dataclasses.replace(ctx, llm_hits=hits)
    for it in items:
        pred, trace = safe_check(it, c)
        p = pred.to_json_dict()
        i = store.save_check(it.text, p, source=source, registry=ctx.registry, listing_date=it.date,
                             received_at=now, trace=[s.model_dump() for s in trace])
        summary["new"] += 1
        summary["ids"].append(i)
        summary["risks"][p["risk"]] = summary["risks"].get(p["risk"], 0) + 1
    return summary


def run(sources: list, ctx: Context, store: Store, *, llm_cfg: Optional[flags_llm.LLMConfig] = None,
        now: Optional[dt.datetime] = None) -> list[dict]:
    """One radar pass over the sources; a failing source is reported and the others still run."""
    now = now or utcnow()
    out = []
    for src in sources:
        last = store.state_get(src.name, "last_run")
        since = dt.datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc) if last else None
        try:
            raws = list(src.fetch(since))
        except Exception as e:  # noqa: BLE001
            warn(f"radar: source {src.name} failed: {e}")
            out.append({"source": src.name, "error": str(e)})
            continue
        s = ingest(raws, ctx, store, source=src.db_source, llm_cfg=llm_cfg, now=now)
        if hasattr(src, "commit"):
            src.commit(store, now)
        store.state_set(src.name, "last_run", iso(now), now)
        s["source"] = src.name
        s["errors"] = list(getattr(src, "errors", []))
        out.append(s)
    return out
