"""Stage-2 storage (CLAUDE.md §17): one SQLite file `var/adal.db` (env `ADAL_DB`).

Schema = the SQL scripts in `adal/migrations/NNN_*.sql`, applied in order; the applied number is kept in
`PRAGMA user_version`. `make predict` never touches the DB.
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import sqlite3
from contextlib import closing
from typing import Iterable, Optional

from .anonymize import anonymize_prediction
from .config import env
from .registry import Registry

MIGRATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


def default_path() -> str:
    return env("ADAL_DB") or os.path.join("var", "adal.db")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def migrate(conn: sqlite3.Connection) -> int:
    cur = conn.execute("PRAGMA user_version").fetchone()[0]
    for path in sorted(glob.glob(os.path.join(MIGRATIONS, "*.sql"))):
        m = re.match(r"(\d+)_", os.path.basename(path))
        if not m or int(m.group(1)) <= cur:
            continue
        with open(path, encoding="utf-8") as f:
            conn.executescript(f.read())
        cur = int(m.group(1))
        conn.execute(f"PRAGMA user_version = {cur}")
    conn.commit()
    return cur


class Store:
    def __init__(self, path: Optional[str] = None):
        self.path = path or default_path()
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        with closing(self.connect()) as c:
            migrate(c)

    def connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    # -- write ----------------------------------------------------------------------------------
    def save_check(self, text: str, pred: dict, *, source: str, registry: Optional[Registry] = None,
                   listing_date: Optional[dt.date] = None, received_at: Optional[dt.datetime] = None) -> int:
        """Anonymize and store one checked listing; returns its id."""
        anon_text, anon_pred = anonymize_prediction(text or "", pred)
        cid = pred.get("complex_id")
        bin_ = None
        if registry is not None and cid and cid in registry.complexes:
            row = registry.active(cid, listing_date) if listing_date else None
            rows = [row] if row else registry.complexes[cid].rows
            bin_ = next((r.developer_bin for r in rows if r.developer_bin), None)
        with closing(self.connect()) as c:
            cur = c.execute(
                "INSERT INTO listings_checked (source, listing_id, received_at, listing_date, text, complex_id,"
                " developer_bin, match_status, risk, flags, prediction) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (source, pred.get("listing_id"), iso(received_at or utcnow()),
                 listing_date.isoformat() if listing_date else None, anon_text, cid, bin_,
                 pred.get("match_status"), pred.get("risk"), json.dumps(pred.get("flags") or [], ensure_ascii=False),
                 json.dumps(anon_pred, ensure_ascii=False)))
            c.commit()
            return int(cur.lastrowid)

    # -- read -----------------------------------------------------------------------------------
    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["flags"] = json.loads(d["flags"])
        d["prediction"] = json.loads(d["prediction"])
        return d

    def get(self, check_id: int) -> Optional[dict]:
        with closing(self.connect()) as c:
            r = c.execute("SELECT * FROM listings_checked WHERE id = ?", (check_id,)).fetchone()
        return self._row(r) if r else None

    def by_complex(self, complex_id: str, limit: int = 200) -> list[dict]:
        with closing(self.connect()) as c:
            rs = c.execute("SELECT * FROM listings_checked WHERE complex_id = ? ORDER BY received_at DESC, id DESC"
                           " LIMIT ?", (complex_id, limit)).fetchall()
        return [self._row(r) for r in rs]

    def by_complexes(self, complex_ids: Iterable[str], since: dt.datetime) -> list[dict]:
        ids = list(complex_ids)
        if not ids:
            return []
        q = ",".join("?" * len(ids))
        with closing(self.connect()) as c:
            rs = c.execute(f"SELECT * FROM listings_checked WHERE complex_id IN ({q}) AND received_at >= ?"
                           " ORDER BY received_at DESC, id DESC", (*ids, iso(since))).fetchall()
        return [self._row(r) for r in rs]
