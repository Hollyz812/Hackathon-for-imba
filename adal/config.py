"""Tiny .env reader (no extra dependency). Real environment variables win over .env."""
from __future__ import annotations

import os
import re
from typing import Optional

_LOADED: dict[str, str] | None = None


def _load(path: str = ".env") -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip()
                if v[:1] in ('"', "'") and v[1:].find(v[0]) >= 0:     # quoted value: keep everything inside
                    v = v[1:1 + v[1:].find(v[0])]
                else:                                                 # unquoted: drop an inline « # comment»
                    v = re.split(r"\s+#", v, maxsplit=1)[0].strip() if not v.startswith("#") else ""
                out[k.strip()] = v
    except OSError:
        pass
    return out


def env(name: str, default: Optional[str] = None) -> Optional[str]:
    global _LOADED
    if name in os.environ:
        return os.environ[name]
    if _LOADED is None:
        _LOADED = _load(os.environ.get("ADAL_ENV_FILE", ".env"))
    return _LOADED.get(name, default)
