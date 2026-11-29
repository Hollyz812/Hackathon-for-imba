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

from .anonymize import anonymize_check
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
                   listing_date: Optional[dt.date] = None, received_at: Optional[dt.datetime] = None,
                   trace: Optional[list] = None) -> int:
        """Anonymize and store one checked listing (with its §17.1 trace when given); returns its id."""
        anon_text, anon_pred, anon_trace = anonymize_check(text or "", pred, trace)
        cid = pred.get("complex_id")
        bin_ = None
        if registry is not None and cid and cid in registry.complexes:
            row = registry.active(cid, listing_date) if listing_date else None
            rows = [row] if row else registry.complexes[cid].rows
            bin_ = next((r.developer_bin for r in rows if r.developer_bin), None)
        with closing(self.connect()) as c:
            cur = c.execute(
                "INSERT INTO listings_checked (source, listing_id, received_at, listing_date, text, complex_id,"
                " developer_bin, match_status, risk, flags, prediction, trace) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (source, pred.get("listing_id"), iso(received_at or utcnow()),
                 listing_date.isoformat() if listing_date else None, anon_text, cid, bin_,
                 pred.get("match_status"), pred.get("risk"), json.dumps(pred.get("flags") or [], ensure_ascii=False),
                 json.dumps(anon_pred, ensure_ascii=False),
                 json.dumps(anon_trace, ensure_ascii=False) if anon_trace is not None else None))
            c.commit()
            return int(cur.lastrowid)

    # -- read -----------------------------------------------------------------------------------
    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["flags"] = json.loads(d["flags"])
        d["prediction"] = json.loads(d["prediction"])
        d["trace"] = json.loads(d["trace"]) if d.get("trace") else None
        return d

    def set_trace(self, check_id: int, trace: list) -> None:
        """§17.7: keep a trace rebuilt for an older check (stored text is already anonymized)."""
        with closing(self.connect()) as c:
            c.execute("UPDATE listings_checked SET trace = ? WHERE id = ? AND trace IS NULL",
                      (json.dumps(trace, ensure_ascii=False), check_id))
            c.commit()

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

    # -- §17.5 subscriptions and registry events -------------------------------------------------
    def subscribe(self, chat_id: int, complex_id: str, now: Optional[dt.datetime] = None) -> bool:
        """True if a new subscription was created."""
        with closing(self.connect()) as c:
            cur = c.execute("INSERT OR IGNORE INTO subscriptions (chat_id, complex_id, created_at) VALUES (?,?,?)",
                            (int(chat_id), complex_id, iso(now or utcnow())))
            c.commit()
            return cur.rowcount > 0

    def unsubscribe(self, chat_id: int, complex_id: str) -> bool:
        with closing(self.connect()) as c:
            cur = c.execute("DELETE FROM subscriptions WHERE chat_id = ? AND complex_id = ?", (int(chat_id), complex_id))
            c.commit()
            return cur.rowcount > 0

    def subscriptions(self, chat_id: int) -> list[str]:
        with closing(self.connect()) as c:
            rs = c.execute("SELECT complex_id FROM subscriptions WHERE chat_id = ? ORDER BY created_at, complex_id",
                           (int(chat_id),)).fetchall()
        return [r[0] for r in rs]

    def subscribers(self, complex_id: str) -> list[int]:
        with closing(self.connect()) as c:
            rs = c.execute("SELECT chat_id FROM subscriptions WHERE complex_id = ? ORDER BY chat_id", (complex_id,))
            return [r[0] for r in rs.fetchall()]

    def add_events(self, events: list[dict], version: str, labels: Optional[dict] = None,
                   now: Optional[dt.datetime] = None) -> list[int]:
        ts = iso(now or utcnow())
        ids = []
        with closing(self.connect()) as c:
            for e in events:
                cur = c.execute(
                    "INSERT INTO events (complex_id, field, old, new, valid_from, source_ref, label, registry_version,"
                    " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (e["complex_id"], e["field"], e.get("old"), e.get("new"), e.get("valid_from"), e.get("source_ref"),
                     (labels or {}).get(e["complex_id"]), version, ts))
                ids.append(int(cur.lastrowid))
            c.commit()
        return ids

    def events_for(self, complex_id: str, limit: int = 50) -> list[dict]:
        with closing(self.connect()) as c:
            rs = c.execute("SELECT * FROM events WHERE complex_id = ? ORDER BY created_at DESC, id LIMIT ?", (complex_id, limit))
            return [dict(r) for r in rs.fetchall()]

    def pending_notifications(self, limit: int = 200) -> list[dict]:
        """(event × subscriber) pairs not delivered yet; only events created after the subscription."""
        with closing(self.connect()) as c:
            rs = c.execute(
                "SELECT e.*, s.chat_id AS chat_id FROM events e JOIN subscriptions s ON s.complex_id = e.complex_id"
                " AND s.created_at <= e.created_at"
                " LEFT JOIN notifications n ON n.event_id = e.id AND n.chat_id = s.chat_id"
                " WHERE n.event_id IS NULL ORDER BY s.chat_id, e.id LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rs]

    def mark_sent(self, event_ids: Iterable[int], chat_id: int, status: str = "sent") -> None:
        ts = iso(utcnow())
        with closing(self.connect()) as c:
            c.executemany("INSERT OR IGNORE INTO notifications (event_id, chat_id, sent_at, status) VALUES (?,?,?,?)",
                          [(int(i), int(chat_id), ts, status) for i in event_ids])
            c.commit()

    # -- §17.6 radar ------------------------------------------------------------------------------
    def has_listing(self, source: str, listing_id: str) -> bool:
        with closing(self.connect()) as c:
            return c.execute("SELECT 1 FROM listings_checked WHERE source = ? AND listing_id = ? LIMIT 1",
                             (source, listing_id)).fetchone() is not None

    def state_get(self, source: str, key: str) -> Optional[str]:
        with closing(self.connect()) as c:
            r = c.execute("SELECT value FROM radar_state WHERE source = ? AND key = ?", (source, key)).fetchone()
        return r[0] if r else None

    def state_set(self, source: str, key: str, value: str, now: Optional[dt.datetime] = None) -> None:
        with closing(self.connect()) as c:
            c.execute("INSERT INTO radar_state (source, key, value, updated_at) VALUES (?,?,?,?)"
                      " ON CONFLICT(source, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                      (source, key, str(value), iso(now or utcnow())))
            c.commit()

    def recent(self, since: dt.datetime, until: Optional[dt.datetime] = None, limit: int = 5000) -> list[dict]:
        """Checked listings received in [since, until), newest first."""
        q = "SELECT * FROM listings_checked WHERE received_at >= ?"
        args: list = [iso(since)]
        if until is not None:
            q += " AND received_at < ?"
            args.append(iso(until))
        with closing(self.connect()) as c:
            rs = c.execute(q + " ORDER BY received_at DESC, id DESC LIMIT ?", (*args, limit)).fetchall()
        return [self._row(r) for r in rs]
