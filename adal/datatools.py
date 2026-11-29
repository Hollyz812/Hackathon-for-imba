"""Helpers for the team's data (brief §6): anonymize collected listings, compute market medians.

* `anonymize_listings` – keeps only the listing fields of §4 (drops author, profile links, raw phone columns …),
  replaces phones / names / links in `text` and `address_raw` with `<phone>`, `<name>`, `<url>` (same anonymizer
  as the radar, §17.6) and reports what still looks like a contact – the anonymizer is a heuristic, a person
  reviews the leftovers before the file goes into the repository.
* `medians` – median price per m² by `district_id` and month from the team's own listings: for month M the window
  is the 12 full months before M (M-12 … M-1, the same period `price.py` looks for); only listings whose price is
  a full price (`price_kind == "full"`, the same detector as the pipeline) with a positive area; synthetic listings
  are left out by default (their prices are invented); exact duplicate texts are counted once; fewer than
  `MIN_OBS` observations → no median for that district/month (brief §6.3: then price_anomaly is skipped).
"""
from __future__ import annotations

import datetime as dt
import re
import statistics
from typing import Iterable, Optional

from .anonymize import anonymize
from .models import parse_date, parse_number
from .price import _shift_month, price_kind

LISTING_FIELDS = ("listing_id", "source", "date", "text", "price_kzt", "area_m2", "address_raw", "district_id")
ANON_FIELDS = ("text", "address_raw")
MIN_OBS = 5
METHOD = "median price_kzt/area_m2 of team-collected listings with price_kind=full, 12 full months before month"

# what may still be a contact after anonymization (a person checks these lines)
_LEFT = re.compile(
    r"(?<!\d)(?:\+?7|8)[\s\-.()]*\d{3}[\s\-.()]*\d{3}[\s\-.]*\d{2}[\s\-.]*\d{2}(?!\d)"   # KZ phone
    r"|(?<!\d)\d{10,11}(?!\d)"                                                          # bare 10–11 digits
    r"|https?://\S+|www\.\S+|\b(?:t\.me|wa\.me|instagram\.com|vk\.com|facebook\.com)/\S*"
    r"|[\w.+-]+@[\w-]+\.[\w.-]+|(?<![\w<])@[A-Za-z]\w{2,}",
    re.IGNORECASE)


def leftovers(text: Optional[str]) -> list[str]:
    return [m.group(0) for m in _LEFT.finditer(text or "")]


def anonymize_listings(rows: Iterable[dict]) -> tuple[list[dict], dict]:
    out, stats = [], {"rows": 0, "replaced": {"<phone>": 0, "<name>": 0, "<url>": 0}, "dropped_fields": set(),
                      "leftovers": []}
    for r in rows:
        stats["rows"] += 1
        stats["dropped_fields"] |= {k for k in r if k not in LISTING_FIELDS}
        o = {k: r.get(k) for k in LISTING_FIELDS if k in r}
        for k in ANON_FIELDS:
            v = o.get(k)
            if isinstance(v, str) and v:
                new, an = anonymize(v)
                for _, _, tok in an.spans:
                    stats["replaced"][tok] += 1
                o[k] = new
        for k in ANON_FIELDS:
            for x in leftovers(o.get(k) if isinstance(o.get(k), str) else ""):
                stats["leftovers"].append((str(o.get("listing_id")), k, x))
        out.append(o)
    stats["dropped_fields"] = sorted(stats["dropped_fields"])
    return out, stats


def check_listings(rows: Iterable[dict]) -> list[tuple[str, str, str]]:
    """(listing_id, field, fragment) for every fragment that still looks like a contact, in every field."""
    found = []
    for r in rows:
        for k, v in r.items():
            if isinstance(v, str):
                found += [(str(r.get("listing_id")), k, x) for x in leftovers(v)]
    return found


def _ym(d: dt.date) -> str:
    return d.strftime("%Y-%m")


def medians(rows: Iterable[dict], months: Optional[list[str]] = None, min_obs: int = MIN_OBS,
            include_synthetic: bool = False) -> tuple[list[dict], dict]:
    """market_prices.csv rows + stats. `months` default: every month in which a listing was published."""
    obs: list[tuple[str, str, float]] = []           # (district_id, YYYY-MM, price per m²)
    seen_ids, seen_texts = set(), set()
    stats = {"listings": 0, "used": 0, "synthetic": 0, "not_full": 0, "no_area_or_district_or_date": 0,
             "duplicates": 0, "skipped_months": []}
    all_months = set()
    for r in rows:
        stats["listings"] += 1
        d = parse_date(r.get("date"))
        if d:
            all_months.add(_ym(d))
        lid, text = str(r.get("listing_id")), str(r.get("text") or "")
        if lid in seen_ids or (text and text in seen_texts):
            stats["duplicates"] += 1
            continue
        seen_ids.add(lid)
        if text:
            seen_texts.add(text)
        if not include_synthetic and str(r.get("source") or "").strip().lower() == "synthetic":
            stats["synthetic"] += 1
            continue
        price, area = parse_number(r.get("price_kzt")), parse_number(r.get("area_m2"))
        district = str(r.get("district_id") or "").strip()
        if not (price and area and area > 0 and district and d):
            stats["no_area_or_district_or_date"] += 1
            continue
        if price_kind(text, price, area) != "full":
            stats["not_full"] += 1
            continue
        obs.append((district, _ym(d), price / area))
        stats["used"] += 1
    out = []
    districts = sorted({o[0] for o in obs})
    for month in sorted(set(months) if months else all_months):
        lo, hi = _shift_month(month, -12), _shift_month(month, -1)
        for dist in districts:
            vals = [v for ds, m, v in obs if ds == dist and lo <= m <= hi]
            if not vals:
                continue
            if len(vals) < min_obs:
                stats["skipped_months"].append((dist, month, len(vals)))
                continue
            med = statistics.median(vals)
            out.append({"district_id": dist, "month": month, "median_kzt_m2": round(med, 2),
                        "period": f"{lo}..{hi}", "n_obs": len(vals), "method": METHOD})
    return out, stats
