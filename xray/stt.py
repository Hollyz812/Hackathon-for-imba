"""Speech-to-text: `transcribe(path) -> str` (CLAUDE.md §1, §13).

Provider is chosen in `.env`:
* `STT_PROVIDER=whisper` – any endpoint with the OpenAI Whisper API shape
  (`POST {STT_BASE_URL}/audio/transcriptions`, multipart `file` + `model`), default base https://api.openai.com/v1.
* `STT_PROVIDER=alem` – TODO(команда): alem.plus. Fill `_alem()` from its documentation; if alem.plus exposes a
  Whisper-compatible endpoint, just use `whisper` with its `STT_BASE_URL`.
"""
from __future__ import annotations

import os

import httpx

from adal.config import env


class STTUnavailable(RuntimeError):
    pass


def _whisper(path: str) -> str:
    key = env("STT_API_KEY") or ""
    if not key:
        raise STTUnavailable("STT_API_KEY is empty")
    base = (env("STT_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    data = {"model": env("STT_MODEL") or "whisper-1", "response_format": "json"}
    if env("STT_LANGUAGE"):
        data["language"] = env("STT_LANGUAGE")       # empty = auto (ru / kk mixed speech)
    with open(path, "rb") as f:
        r = httpx.post(f"{base}/audio/transcriptions", headers={"Authorization": f"Bearer {key}"},
                       data=data, files={"file": (os.path.basename(path), f)}, timeout=60)
    if r.status_code >= 400:
        raise STTUnavailable(f"STT HTTP {r.status_code}: {r.text[:200]}")
    return (r.json().get("text") or "").strip()


def _alem(path: str) -> str:
    raise STTUnavailable("STT_PROVIDER=alem is not implemented yet (TODO: alem.plus API)")


PROVIDERS = {"whisper": _whisper, "openai": _whisper, "alem": _alem}


def transcribe(path: str) -> str:
    name = (env("STT_PROVIDER") or "").strip().lower()
    if not name:
        raise STTUnavailable("STT_PROVIDER is not set")
    if name not in PROVIDERS:
        raise STTUnavailable(f"unknown STT_PROVIDER={name!r}")
    text = PROVIDERS[name](path)
    if not text:
        raise STTUnavailable("empty transcript")
    return text
