"""Registry versions → events (CLAUDE.md §17.5). The registry changes only from the team's CSV.

Interpretation (README): every row of the NEW registry that is not in the OLD one (same values in every column)
is compared with the OLD row active on its `valid_from` (if none, the closest earlier row, else the first row).
One event per changed tracked field: {complex_id, field, old, new, valid_from, source_ref}.
A complex that appears only in NEW → field "added"; one that disappears → field "removed".
Rows whose tracked fields did not change (e.g. only valid_to closed, a new source_ref) give no event.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import os
import shutil
import tempfile
from typing import Optional

from .contract import BASIS_LABEL, STATUS_LABEL
from .registry import RegRow, Registry

TRACKED = ("construction_status", "basis_status", "developer", "developer_bin", "document_ref")


def _sig(r: RegRow) -> tuple:
    return tuple((f.name, str(getattr(r, f.name))) for f in dataclasses.fields(r))


def _base_row(old_rows: list[RegRow], d: Optional[dt.date]) -> RegRow:
    if d is not None:
        act = [r for r in old_rows if r.active_on(d)]
        if act:
            return max(act, key=lambda r: r.valid_from or dt.date.min)
        earlier = [r for r in old_rows if r.valid_from and r.valid_from <= d]
        if earlier:
            return max(earlier, key=lambda r: r.valid_from)
    return min(old_rows, key=lambda r: r.valid_from or dt.date.min)


def _iso(d: Optional[dt.date]) -> Optional[str]:
    return d.isoformat() if d else None


def diff(old: Registry, new: Registry) -> list[dict]:
    events: list[dict] = []
    for cid in sorted(new.complexes):
        c = new.complexes[cid]
        rows = sorted(c.rows, key=lambda r: r.valid_from or dt.date.min)
        oc = old.complexes.get(cid)
        if oc is None:
            events.append({"complex_id": cid, "field": "added", "old": None, "new": c.label,
                           "valid_from": _iso(rows[0].valid_from), "source_ref": rows[0].source_ref or None})
            continue
        seen = {_sig(r) for r in oc.rows}
        for r in rows:
            if _sig(r) in seen:
                continue
            base = _base_row(oc.rows, r.valid_from)
            for f in TRACKED:
                a, b = getattr(base, f) or None, getattr(r, f) or None
                if a != b:
                    events.append({"complex_id": cid, "field": f, "old": a, "new": b,
                                   "valid_from": _iso(r.valid_from), "source_ref": r.source_ref or None})
    for cid in sorted(set(old.complexes) - set(new.complexes)):
        oc = old.complexes[cid]
        events.append({"complex_id": cid, "field": "removed", "old": oc.label, "new": None,
                       "valid_from": None, "source_ref": None})   # the source is the new CSV version itself
    return events


# ---------------------------------------------------------------------------------------------- texts
# TODO(kk-review)
FIELD_LABEL = {
    "construction_status": ("стадия", "кезеңі"), "basis_status": ("основание", "негізі"),
    "developer": ("застройщик", "құрылыс салушы"), "developer_bin": ("БИН застройщика", "құрылыс салушының БСН"),
    "document_ref": ("документ-основание", "негіз құжаты"),
}


def _value(field: str, v: Optional[str], lang: int) -> str:
    if v is None:
        return "—"
    if field == "basis_status":
        return BASIS_LABEL.get(v, (v, v))[lang]
    if field == "construction_status":
        return STATUS_LABEL.get(v, (v, v))[lang]
    return v


def _d(iso: Optional[str]) -> str:
    return dt.date.fromisoformat(iso).strftime("%d.%m.%Y") if iso else ""


def event_line(ev: dict, lang: str = "ru") -> str:
    """One change, e.g. «основание изменилось на „разрешение на привлечение денег“ (было: „основание отсутствует“)»."""
    i = 1 if lang == "kk" else 0
    f = ev["field"]
    if f == "added":
        return "добавлен в реестр" if i == 0 else "тізілімге қосылды"
    if f == "removed":
        return "исключён из реестра" if i == 0 else "тізілімнен алынып тасталды"
    name = FIELD_LABEL.get(f, (f, f))[i]
    new, old = _value(f, ev.get("new"), i), _value(f, ev.get("old"), i)
    was = "" if ev.get("old") is None else (f" (было: «{old}»)" if i == 0 else f" (бұрын: «{old}»)")
    if i == 0:
        verb = "изменилось на" if f == "basis_status" else "изменилась на" if f == "construction_status" else \
            "изменился на" if f in ("developer", "developer_bin") else "—"
        return f"{name} {verb} «{new}»{was}"
    return f"{name} «{new}» болып өзгерді{was}"


def group_message(label: str, evs: list[dict], lang: str = "ru") -> str:
    """One notification for events of one complex with the same valid_from and source_ref."""
    e0 = evs[0]
    when = _d(e0.get("valid_from"))
    lines = "; ".join(event_line(e, lang) for e in evs)
    if lang == "kk":
        head = f"{label}: " + (f"{when} бастап " if when else "") + lines + "."
        return head + (f" Дереккөз: {e0['source_ref']}." if e0.get("source_ref") else "")
    head = f"{label}: " + (f"с {when} " if when else "") + lines + "."
    return head + (f" Источник: {e0['source_ref']}." if e0.get("source_ref") else "")


def group_events(evs: list[dict]) -> list[list[dict]]:
    groups: dict[tuple, list[dict]] = {}
    for e in evs:
        groups.setdefault((e["complex_id"], e.get("valid_from"), e.get("source_ref")), []).append(e)
    return list(groups.values())


# ---------------------------------------------------------------------------------------------- versions
def file_sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def archive(path: str, history_dir: str, now: dt.datetime) -> str:
    """Copy a registry version into history (once per content); returns the archived file name."""
    os.makedirs(history_dir, exist_ok=True)
    sha = file_sha(path)[:10]
    for name in sorted(os.listdir(history_dir)):
        if name.endswith(f"_{sha}.csv"):
            return name
    name = f"registry_{now.strftime('%Y%m%dT%H%M%SZ')}_{sha}.csv"
    shutil.copyfile(path, os.path.join(history_dir, name))
    return name


def replace_file(src: str, dst: str) -> None:
    """Atomic replace (web/bot reload the registry by mtime)."""
    d = os.path.dirname(os.path.abspath(dst))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".csv.tmp")
    os.close(fd)
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)


# ---------------------------------------------------------------------------------------------- follow link
import base64 as _b64  # noqa: E402
import re as _re  # noqa: E402

START_PREFIX = "sub_"


def start_payload(complex_id: str) -> Optional[str]:
    """Telegram /start parameter ([A-Za-z0-9_-], ≤ 64 chars) for «follow this house»."""
    p = START_PREFIX + _b64.urlsafe_b64encode(complex_id.encode("utf-8")).decode().rstrip("=")
    return p if len(p) <= 64 else None


def parse_start_payload(arg: Optional[str]) -> Optional[str]:
    arg = (arg or "").strip()
    if not arg.startswith(START_PREFIX) or not _re.fullmatch(r"[A-Za-z0-9_-]+", arg):
        return None
    raw = arg[len(START_PREFIX):]
    try:
        return _b64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8") or None
    except (ValueError, UnicodeDecodeError):
        return None


def follow_url(complex_id: Optional[str], bot_username: Optional[str]) -> Optional[str]:
    """t.me deep link, or None when the bot username is not configured (then the web button is hidden)."""
    name = (bot_username or "").strip().lstrip("@")
    if not complex_id or not name or not _re.fullmatch(r"[A-Za-z0-9_]{3,64}", name):
        return None
    p = start_payload(complex_id)
    return f"https://t.me/{name}?start={p}" if p else None
