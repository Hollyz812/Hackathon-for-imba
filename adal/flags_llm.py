"""Layer 2: LLM pass for paraphrased payment schemes (CLAUDE.md §7).

* Called only for listings where flags_rules.needs_llm() is true.
* Answer must be strict JSON [{"flag": ..., "quote": ...}]; each quote is re-located in the
  original text (whitespace-insensitive) and dropped if not found.
* Disk cache: sha256(model + PROMPT_VERSION + text). Async, 8 in flight, 20 s timeout, 2 retries,
  global deadline; any failure → that listing falls back to rules (never crashes).
* The LLM never touches the risk level.

Providers (LLM_PROVIDER):
  anthropic          – Claude Messages API over raw HTTP (default model claude-opus-5-5, effort low)
  openai_compatible  – any /chat/completions endpoint (LLM_BASE_URL), e.g. a local or KZ provider
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Optional

import httpx

from .config import env
from .flags_rules import Hit
from .io import warn
from .models import SCHEMES

PROMPT_VERSION = "v1"
CONCURRENCY = 8
TIMEOUT_S = 20.0
RETRIES = 2

SYSTEM_PROMPT = """You label Russian/Kazakh real-estate listings for apartments in buildings under construction (Kazakhstan).
Find payment schemes that the SELLER HIMSELF OFFERS. Flags:
- preliminary_contract: a preliminary purchase contract / «предварительный договор» / «алдын ала шарт».
- early_booking: a PAID booking/reservation of an apartment («бронь за 500 000», «брондау»).
- direct_installment: installment paid directly to the developer before the building is commissioned
  («рассрочка от застройщика без банка»). A bank mortgage is NOT a flag. Plain «рассрочка» with no sign
  that money goes to the developer before commissioning is NOT a flag.
- share_scheme: share/cooperative schemes («паевой взнос», «ЖСК», «долевка», «үлестік құрылыс», «пайлық жарна»).
  A registered ДДУ / «договор долевого участия» with a guarantee is NOT a flag.
NOT a flag: negations («бронь не берём», «бронь жасамаймыз», «без брони»), warnings («остерегайтесь…»,
«прокуратура предупреждает…»), quoting other people, informational text, free viewing appointments, a bare
mention of a word.
Return ONLY a JSON array, no prose: [{"flag": "<one of the four codes>", "quote": "<exact span copied from the text>"}].
The quote must be copied character-for-character from the listing (a clause, max ~200 chars). Return [] if none."""

FEW_SHOT = [
    ("ЖК Демо, корпус 1: бронь за 500 000 тенге", [{"flag": "early_booking", "quote": "бронь за 500 000 тенге"}]),
    ("Бронь не требуется, продажа только по ДДУ с гарантией.", []),
    ("Бронь жасамаймыз, тек ипотека арқылы.", []),
    ("Прокуратура предупреждает: не заключайте предварительные договоры с застройщиками без разрешения.", []),
    ("Закрепим квартиру за вами по договору о намерениях, внесите 300 тыс.",
     [{"flag": "preliminary_contract", "quote": "Закрепим квартиру за вами по договору о намерениях, внесите 300 тыс."}]),
    ("Құрылыс салушыдан тікелей бөліп төлеу, банксіз, 24 ай.",
     [{"flag": "direct_installment", "quote": "Құрылыс салушыдан тікелей бөліп төлеу, банксіз, 24 ай."}]),
    ("Пайлық жарна 30%, қалғаны үй тапсырылғанда.", [{"flag": "share_scheme", "quote": "Пайлық жарна 30%, қалғаны үй тапсырылғанда."}]),
    ("Есть ипотека и рассрочка, звоните.", []),
]


# ------------------------------------------------------------------ config
@dataclass
class LLMConfig:
    provider: str = ""
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    effort: str = "low"
    fallbacks: str = "default"
    cache_dir: str = "data/llm_cache"
    deadline_s: float = 1200.0

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.model and self.provider in ("anthropic", "openai_compatible"))

    @classmethod
    def from_env(cls) -> "LLMConfig":
        provider = (env("LLM_PROVIDER") or "anthropic").strip().lower()
        default_model = "claude-opus-5-5" if provider == "anthropic" else ""
        return cls(
            provider=provider,
            model=(env("LLM_MODEL") or default_model).strip(),
            api_key=(env("LLM_API_KEY") or "").strip(),
            base_url=(env("LLM_BASE_URL") or ("https://api.anthropic.com" if provider == "anthropic" else "")).rstrip("/"),
            effort=(env("LLM_EFFORT") or "low").strip(),
            fallbacks=(env("LLM_FALLBACKS", "default") or "").strip(),
            cache_dir=env("LLM_CACHE_DIR") or "data/llm_cache",
            deadline_s=float(env("LLM_DEADLINE_S") or 1200),
        )


@dataclass
class LLMStats:
    calls: int = 0
    cache_hits: int = 0
    failures: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    skipped_deadline: int = 0
    seconds: float = 0.0
    errors: list = field(default_factory=list)


# ------------------------------------------------------------------ cache
def cache_key(model: str, text: str, version: str = PROMPT_VERSION) -> str:
    return hashlib.sha256((model + "\x00" + version + "\x00" + text).encode("utf-8")).hexdigest()


def cache_get(cfg: LLMConfig, text: str, version: str = PROMPT_VERSION) -> Optional[list]:
    p = os.path.join(cfg.cache_dir, cache_key(cfg.model, text, version) + ".json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)["items"]
    except Exception:  # noqa: BLE001
        return None


def cache_put(cfg: LLMConfig, text: str, items: list, version: str = PROMPT_VERSION) -> None:
    try:
        os.makedirs(cfg.cache_dir, exist_ok=True)
        p = os.path.join(cfg.cache_dir, cache_key(cfg.model, text, version) + ".json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"model": cfg.model, "prompt_version": version, "items": items}, f, ensure_ascii=False)
    except OSError as e:
        warn(f"llm cache write failed: {e}")


# ------------------------------------------------------------------ parsing
def parse_items(raw: str) -> list:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    m = re.search(r"\[.*\]", raw, re.S)
    if not m:
        raise ValueError("no JSON array in answer")
    data = json.loads(m.group(0))
    if not isinstance(data, list):
        raise ValueError("answer is not a list")
    return [d for d in data if isinstance(d, dict) and isinstance(d.get("flag"), str) and isinstance(d.get("quote"), str)]


def locate_quote(text: str, quote: str) -> Optional[str]:
    """Exact span of `quote` in `text`, tolerant to whitespace/case differences; None if absent."""
    q = quote.strip().strip('"«»')
    if not q:
        return None
    if q in text:
        return q
    toks = q.split()
    if not toks:
        return None
    rx = re.compile(r"\s+".join(re.escape(t) for t in toks), re.I)
    m = rx.search(text)
    return text[m.start():m.end()] if m else None


def to_hits(text: str, items: list) -> list[Hit]:
    out: dict[str, Hit] = {}
    for it in items:
        flag = it["flag"]
        if flag not in SCHEMES or flag in out:
            continue
        span = locate_quote(text, it["quote"])
        if span is None:
            continue  # unverifiable quote → flag dropped
        out[flag] = Hit(flag, span, 0.85)
    return list(out.values())


# ------------------------------------------------------------------ providers
def _messages(text: str) -> list[dict]:
    msgs = []
    for t, ans in FEW_SHOT:
        msgs.append({"role": "user", "content": t})
        msgs.append({"role": "assistant", "content": json.dumps(ans, ensure_ascii=False)})
    msgs.append({"role": "user", "content": text})
    return msgs


async def _call_anthropic(client: httpx.AsyncClient, cfg: LLMConfig, text: str, stats: LLMStats,
                          system: str = SYSTEM_PROMPT, messages: Optional[list] = None) -> str:
    headers = {"x-api-key": cfg.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    body: dict = {
        "model": cfg.model,
        "max_tokens": 2048,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": messages if messages is not None else _messages(text),
        "output_config": {"effort": cfg.effort},
    }
    # Sampling params (temperature) are rejected by current Claude models; determinism comes from the cache.
    if cfg.fallbacks:
        headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
        body["fallbacks"] = cfg.fallbacks if cfg.fallbacks == "default" else [{"model": cfg.fallbacks}]
    r = await client.post(f"{cfg.base_url}/v1/messages", headers=headers, json=body)
    r.raise_for_status()
    data = r.json()
    u = data.get("usage") or {}
    stats.input_tokens += int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) \
        + int(u.get("cache_creation_input_tokens") or 0)
    stats.output_tokens += int(u.get("output_tokens") or 0)
    if data.get("stop_reason") == "refusal":
        raise RuntimeError("model refused")
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


async def _call_openai(client: httpx.AsyncClient, cfg: LLMConfig, text: str, stats: LLMStats,
                       system: str = SYSTEM_PROMPT, messages: Optional[list] = None) -> str:
    headers = {"authorization": f"Bearer {cfg.api_key}", "content-type": "application/json"}
    body = {"model": cfg.model, "temperature": 0, "max_tokens": 600,
            "messages": [{"role": "system", "content": system}] + (messages if messages is not None else _messages(text))}
    r = await client.post(f"{cfg.base_url}/chat/completions", headers=headers, json=body)
    r.raise_for_status()
    data = r.json()
    u = data.get("usage") or {}
    stats.input_tokens += int(u.get("prompt_tokens") or 0)
    stats.output_tokens += int(u.get("completion_tokens") or 0)
    return data["choices"][0]["message"]["content"] or ""


# ------------------------------------------------------------------ runner
async def _classify_all(cfg: LLMConfig, todo: dict[str, str], stats: LLMStats) -> dict[str, Optional[list[Hit]]]:
    results: dict[str, Optional[list[Hit]]] = {}
    sem = asyncio.Semaphore(CONCURRENCY)
    t0 = time.monotonic()
    call = _call_anthropic if cfg.provider == "anthropic" else _call_openai

    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        async def one(lid: str, text: str):
            async with sem:
                for attempt in range(RETRIES + 1):
                    if time.monotonic() - t0 > cfg.deadline_s:
                        stats.skipped_deadline += 1
                        results[lid] = None
                        return
                    try:
                        stats.calls += 1
                        raw = await call(client, cfg, text, stats)
                        items = parse_items(raw)
                        cache_put(cfg, text, items)
                        results[lid] = to_hits(text, items)
                        return
                    except Exception as e:  # noqa: BLE001
                        if attempt == RETRIES:
                            stats.failures += 1
                            if len(stats.errors) < 5:
                                stats.errors.append(f"{lid}: {e!r}"[:300])
                            results[lid] = None
                            return
                        await asyncio.sleep(0.5 * (2 ** attempt))

        await asyncio.gather(*(one(lid, t) for lid, t in todo.items()))
    return results


def classify(texts: dict[str, str], cfg: Optional[LLMConfig] = None) -> tuple[dict[str, Optional[list[Hit]]], LLMStats]:
    """listing_id → hits (None = LLM unavailable for it → rules fallback)."""
    cfg = cfg or LLMConfig.from_env()
    stats = LLMStats()
    out: dict[str, Optional[list[Hit]]] = {}
    if not texts:
        return out, stats
    t0 = time.monotonic()
    todo = {}
    for lid, text in texts.items():
        cached = cache_get(cfg, text) if cfg.model else None
        if cached is not None:
            stats.cache_hits += 1
            out[lid] = to_hits(text, cached)
        else:
            todo[lid] = text
    if todo and not cfg.enabled:
        warn("LLM disabled (no LLM_API_KEY / LLM_MODEL / provider) – rules-only mode for "
             f"{len(todo)} ambiguous listing(s)")
        for lid in todo:
            out[lid] = None
    elif todo:
        try:
            out.update(asyncio.run(_classify_all(cfg, todo, stats)))
        except Exception as e:  # noqa: BLE001
            warn(f"LLM pass failed entirely ({e!r}) – rules-only mode")
            for lid in todo:
                out.setdefault(lid, None)
        if stats.failures or stats.skipped_deadline:
            warn(f"LLM: {stats.failures} failed, {stats.skipped_deadline} skipped by deadline → rules fallback. "
                 + "; ".join(stats.errors))
    stats.seconds = time.monotonic() - t0
    return out, stats


def complete(cfg: LLMConfig, system: str, messages: list, stats: Optional[LLMStats] = None) -> str:
    """One synchronous call with the same timeout / retries (used by §17.4 contract check). Raises on failure."""
    stats = stats or LLMStats()
    call = _call_anthropic if cfg.provider == "anthropic" else _call_openai

    async def run() -> str:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            for attempt in range(RETRIES + 1):
                try:
                    stats.calls += 1
                    return await call(client, cfg, "", stats, system=system, messages=messages)
                except Exception:  # noqa: BLE001
                    if attempt == RETRIES:
                        stats.failures += 1
                        raise
                    await asyncio.sleep(0.5 * (2 ** attempt))
        raise RuntimeError("unreachable")

    return asyncio.run(run())
