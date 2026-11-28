"""JSONL / CSV reading and writing. Never crashes on a single bad line."""
from __future__ import annotations

import csv
import io as _io
import os
import sys
from typing import Iterable

import orjson


def warn(msg: str) -> None:
    print(f"[adal] WARNING: {msg}", file=sys.stderr)


def read_jsonl(path: str) -> list[dict]:
    rows: list[dict] = []
    with open(path, "rb") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = orjson.loads(line)
            except orjson.JSONDecodeError as e:
                warn(f"{path}:{n}: bad JSON line skipped ({e})")
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                warn(f"{path}:{n}: not a JSON object, skipped")
    return rows


def write_jsonl(path: str, rows: Iterable[dict]) -> None:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "wb") as f:
        for r in rows:
            f.write(orjson.dumps(r))
            f.write(b"\n")


def read_csv(path: str) -> list[dict]:
    """CSV with header; delimiter sniffed between ',' ';' and tab; BOM tolerated."""
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        data = f.read()
    if not data.strip():
        return []
    first = data.splitlines()[0]
    delim = max([",", ";", "\t"], key=first.count)
    reader = csv.DictReader(_io.StringIO(data), delimiter=delim)
    out = []
    for row in reader:
        out.append({(k or "").strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in row.items()})
    return out
