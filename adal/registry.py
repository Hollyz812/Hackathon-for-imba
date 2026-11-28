"""Registry loading and «row active on date» lookup (CLAUDE.md §5).

Required columns (brief): complex_id, address, land_plot, names, developer, developer_bin,
construction_status, basis_status, valid_from, valid_to, source_ref, document_ref.
Optional columns (ours, documented in README): complex_group, building, lat, lon.
If complex_group is absent, the group is derived from `names` (name minus building designator).
"""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from typing import Optional

from .io import read_csv, warn
from .keys import extract_designators, extract_houses, extract_mkr, extract_streets, remove_spans
from .models import BASIS_STATUSES, CONSTRUCTION_STATUSES, parse_date
from .normalize import fold, skeleton, strip_name_stopwords


@dataclass
class RegRow:
    complex_id: str
    address: str
    land_plot: str
    names: list[str]
    developer: str
    developer_bin: str
    construction_status: str
    basis_status: str
    valid_from: Optional[dt.date]
    valid_to: Optional[dt.date]
    source_ref: str
    document_ref: str
    complex_group: str = ""
    building: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None

    def active_on(self, d: dt.date) -> bool:
        if self.valid_from is not None and d < self.valid_from:
            return False
        if self.valid_to is not None and d >= self.valid_to:  # valid_to is exclusive
            return False
        return True


@dataclass
class Complex:
    complex_id: str
    rows: list[RegRow] = field(default_factory=list)
    names: list[str] = field(default_factory=list)          # raw name variants
    base_names: list[str] = field(default_factory=list)     # skeleton, designators + stopwords removed
    group: str = ""                                          # skeleton of the ЖК name
    designators: dict[str, set[str]] = field(default_factory=dict)
    mkr: set[str] = field(default_factory=set)
    houses: set[str] = field(default_factory=set)
    streets: set[str] = field(default_factory=set)
    bins: set[str] = field(default_factory=set)
    developers: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.names[0] if self.names else self.complex_id


def _status(v: str, allowed, col: str, cid: str) -> str:
    v = (v or "").strip().lower()
    if v in allowed:
        return v
    if v:
        warn(f"registry: {cid}: unknown {col}={v!r}, treated as unknown")
    return "unknown"


def _float(v) -> Optional[float]:
    try:
        return float(str(v).replace(",", ".")) if v not in (None, "") else None
    except ValueError:
        return None


class Registry:
    def __init__(self, rows: list[RegRow]):
        self.rows = rows
        self.complexes: dict[str, Complex] = {}
        for r in rows:
            c = self.complexes.setdefault(r.complex_id, Complex(r.complex_id))
            c.rows.append(r)
        for c in self.complexes.values():
            self._index(c)
        self.developers: list[str] = sorted({d for c in self.complexes.values() for d in c.developers})

    # ------------------------------------------------------------- indexing
    @staticmethod
    def _index(c: Complex) -> None:
        groups = []
        for r in c.rows:
            for n in r.names:
                if n and n not in c.names:
                    c.names.append(n)
            if r.complex_group:
                groups.append(r.complex_group)
            if r.developer and r.developer not in c.developers:
                c.developers.append(r.developer)
            if r.developer_bin:
                c.bins.add(r.developer_bin.strip())
            for src in [r.building] + ([r.address] if r.address else []):
                if not src:
                    continue
                s = src if not src.strip().isalnum() or not src.strip()[0].isdigit() else "корпус " + src
                for d in extract_designators(s):
                    c.designators.setdefault(d.kind, set()).add(d.num)
            if r.address:
                c.mkr.update(extract_mkr(r.address))
                c.houses.update(extract_houses(r.address))
                c.streets.update(extract_streets(r.address))
        for n in c.names:
            ds = extract_designators(n)
            for d in ds:
                c.designators.setdefault(d.kind, set()).add(d.num)
            base = strip_name_stopwords(remove_spans(fold(n), [(d.start, d.end) for d in ds]))
            if base and base not in c.base_names:
                c.base_names.append(base)
        for g in groups:
            b = strip_name_stopwords(g)
            if b and b not in c.base_names:
                c.base_names.append(b)
        c.group = strip_name_stopwords(groups[0]) if groups else (c.base_names[0] if c.base_names else skeleton(c.complex_id))

    # ------------------------------------------------------------- lookup
    def active(self, complex_id: str, d: dt.date) -> Optional[RegRow]:
        c = self.complexes.get(complex_id)
        if c is None:
            return None
        act = [r for r in c.rows if r.active_on(d)]
        if not act:
            return None
        if len(act) > 1:
            warn(f"registry: {complex_id}: {len(act)} overlapping rows on {d}, using the latest valid_from")
            act.sort(key=lambda r: r.valid_from or dt.date.min)
        return act[-1]

    def group_members(self, group: str) -> list[str]:
        return [c.complex_id for c in self.complexes.values() if c.group == group]

    def snapshot_date(self) -> Optional[dt.date]:
        ds = [r.valid_from for r in self.rows if r.valid_from]
        return max(ds) if ds else None


def load_registry(path: Optional[str]) -> Registry:
    if not path or not os.path.exists(path):
        warn(f"registry not found: {path!r} – every listing will lack registry data")
        return Registry([])
    rows = []
    for raw in read_csv(path):
        cid = (raw.get("complex_id") or "").strip()
        if not cid:
            continue
        rows.append(RegRow(
            complex_id=cid,
            address=raw.get("address") or "",
            land_plot=raw.get("land_plot") or "",
            names=[n.strip() for n in (raw.get("names") or "").split("|") if n.strip()],
            developer=(raw.get("developer") or "").strip(),
            developer_bin=(raw.get("developer_bin") or "").strip(),
            construction_status=_status(raw.get("construction_status"), CONSTRUCTION_STATUSES, "construction_status", cid),
            basis_status=_status(raw.get("basis_status"), BASIS_STATUSES, "basis_status", cid),
            valid_from=parse_date(raw.get("valid_from")),
            valid_to=parse_date(raw.get("valid_to")),
            source_ref=(raw.get("source_ref") or "").strip(),
            document_ref=(raw.get("document_ref") or "").strip(),
            complex_group=(raw.get("complex_group") or "").strip(),
            building=(raw.get("building") or "").strip(),
            lat=_float(raw.get("lat")),
            lon=_float(raw.get("lon")),
        ))
    return Registry(rows)


def scope_of(construction_status: str) -> str:
    if construction_status in ("building", "problem"):
        return "pre_completion"
    if construction_status == "completed":
        return "completed"
    return "unknown"
