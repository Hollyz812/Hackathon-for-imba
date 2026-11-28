"""price_kind and price_anomaly (CLAUDE.md §8)."""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from .io import read_csv, warn
from .models import parse_number
from .normalize import fold, kk_re

# Plausible full-price range, ₸/m². Tune on TRAIN; documented in README.
# The lower bound must stay well below 0.75 × the lowest district median, otherwise
# real anomalies would be classified as "unknown" instead of "full".
PLAUSIBLE_MIN_KZT_M2 = float(os.getenv("ADAL_PRICE_MIN_M2", "100000"))
PLAUSIBLE_MAX_KZT_M2 = float(os.getenv("ADAL_PRICE_MAX_M2", "5000000"))
ANOMALY_RATIO = Decimal("0.75")
AMOUNT_TOLERANCE = 0.01  # text amount ≈ card amount within 1 %

_DEPOSIT = re.compile(
    r"перв\w*\s+взнос\w*|первоначальн\w*(?:\s+взнос\w*)?|(?<!\w)взнос\w*|предоплат\w*|аванс\w*|задат\w*|"
    r"(?<!\w)(?:за)?брон\w*|от\s+\d{1,2}\s*%|\d{1,2}\s*%\s*взнос\w*|" +
    kk_re(r"бастапқы\s+жарна\w*|алғашқы\s+жарна\w*|(?<!\w)жарна\w*|алдын\s+ала\s+төлем\w*"))
_MONTHLY = re.compile(r"в\s+месяц|ежемесячн\w*|/\s*мес\w*|в\s+мес\.?(?!\w)|за\s+месяц|" +
                      kk_re(r"айына|ай\s+сайын|айлық\s+төлем\w*"))
_FULL = re.compile(r"цен\w*|стоимост\w*|продам\s+за|продаю\s+за|продается\s+за|продаётся\s+за|за\s+квартир\w*|"
                   r"(?<!\w)всего|итого|" + kk_re(r"баға\w*|құны\w*|сатамын|сатылады"))

_AMOUNT_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ .,]\d{3})+|\d+(?:[.,]\d+)?)\s*(млрд|млн|миллион\w*|тыс\.?|тысяч\w*|мың|k(?!\w))?")
_MULT = {"млрд": 1e9, "млн": 1e6, "миллион": 1e6, "тыс": 1e3, "тысяч": 1e3, "мың": 1e3, "k": 1e3}


def amounts(text: str) -> list[tuple[float, int, int]]:
    f = fold(text)
    out = []
    for m in _AMOUNT_RE.finditer(f):
        raw, unit = m.group(1), m.group(2)
        if re.fullmatch(r"\d{1,3}(?:[ .,]\d{3})+", raw):
            v = float(re.sub(r"[ .,]", "", raw))
        else:
            v = float(raw.replace(",", "."))
        if unit:
            for k, mult in _MULT.items():
                if unit.startswith(k):
                    v *= mult
                    break
        out.append((v, m.start(), m.end()))
    return out


def price_kind(text: str, price_kzt: Optional[float], area_m2: Optional[float]) -> str:
    if not price_kzt or price_kzt <= 0:
        return "unknown"
    f = fold(text)
    plausible = None
    if area_m2 and area_m2 > 0:
        ppm = price_kzt / area_m2
        plausible = PLAUSIBLE_MIN_KZT_M2 <= ppm <= PLAUSIBLE_MAX_KZT_M2

    mentions = [(s, e) for v, s, e in amounts(text) if abs(v - price_kzt) <= AMOUNT_TOLERANCE * price_kzt]
    if mentions:
        kinds = set()
        for s, e in mentions:
            before, after = f[max(0, s - 45):s], f[e:e + 30]
            # cut the window at sentence boundaries
            before = re.split(r"[.!?;\n]", before)[-1]
            after = re.split(r"[.!?;\n,]", after)[0]
            if _MONTHLY.search(after) or _MONTHLY.search(before[-20:]):
                kinds.add("monthly")
            elif _DEPOSIT.search(before) or _DEPOSIT.search(after):
                kinds.add("deposit")
            elif _FULL.search(before):
                kinds.add("full" if plausible else "unknown")
            else:
                kinds.add("full" if plausible else "unknown")
        if len(kinds) == 1:
            return kinds.pop()
        return "unknown"  # contradicting contexts

    # card amount not repeated in the text
    has_dep, has_mon = bool(_DEPOSIT.search(f)), bool(_MONTHLY.search(f))
    if plausible:
        return "unknown" if (has_dep or has_mon) else "full"
    if plausible is False:
        if has_mon and not has_dep:
            return "monthly"
        if has_dep and not has_mon:
            return "deposit"
    return "unknown"


def price_quote(text: str, price_kzt: Optional[float], kind: str) -> Optional[str]:
    """Exact substring of `text` that supports `kind` (for the trace, §17.1): the clause with the card amount,
    else – for deposit/monthly – the clause with the deposit/monthly words. None if nothing to cite."""
    from .normalize import clause_span
    if not text:
        return None
    if price_kzt and price_kzt > 0:
        for v, s, _ in amounts(text):
            if abs(v - price_kzt) <= AMOUNT_TOLERANCE * price_kzt:
                a, b = clause_span(text, s)
                return text[a:b].strip() or None
    rx = {"deposit": _DEPOSIT, "monthly": _MONTHLY}.get(kind)
    m = rx.search(fold(text)) if rx else None
    if m:
        a, b = clause_span(text, m.start())
        return text[a:b].strip() or None
    return None


# ------------------------------------------------------------------ market medians
@dataclass
class MedianRow:
    district_id: str
    month: str
    median_kzt_m2: float
    period: str
    n_obs: Optional[float]
    method: str


def _shift_month(month: str, delta: int) -> str:
    y, m = int(month[:4]), int(month[5:7])
    idx = y * 12 + (m - 1) + delta
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


class MarketPrices:
    def __init__(self, rows: list[MedianRow]):
        self.by_key: dict[tuple[str, str], list[MedianRow]] = {}
        for r in rows:
            self.by_key.setdefault((r.district_id, r.month), []).append(r)

    def median(self, district_id: Optional[str], month: str) -> Optional[MedianRow]:
        """Row with the same district and month whose period = the 12 full months before `month`.

        Interpretation (README): period is expected as «YYYY-MM..YYYY-MM» (any separator) and must
        equal [month-12, month-1]. If the district/month has a single row whose period cannot be
        parsed, that row is used. If several rows exist and none has the expected period → None.
        """
        if not district_id:
            return None
        rows = self.by_key.get((str(district_id), month), [])
        if not rows:
            return None
        want = (_shift_month(month, -12), _shift_month(month, -1))
        parsed = []
        for r in rows:
            ms = re.findall(r"\d{4}-\d{2}", r.period or "")
            if len(ms) >= 2:
                parsed.append(r)
                if (ms[0], ms[-1]) == want:
                    return r
        unparsed = [r for r in rows if r not in parsed]
        if len(rows) == 1 and unparsed:
            return rows[0]
        if len(unparsed) == 1 and not parsed:
            return unparsed[0]
        return None


def load_prices(path: Optional[str]) -> MarketPrices:
    if not path or not os.path.exists(path):
        warn(f"market prices not found: {path!r} – price_anomaly disabled")
        return MarketPrices([])
    rows = []
    for raw in read_csv(path):
        med = parse_number(raw.get("median_kzt_m2"))
        month = (raw.get("month") or "").strip()[:7]
        if med is None or not re.fullmatch(r"\d{4}-\d{2}", month):
            continue
        rows.append(MedianRow(str(raw.get("district_id") or "").strip(), month, med,
                              raw.get("period") or "", parse_number(raw.get("n_obs")), raw.get("method") or ""))
    return MarketPrices(rows)


@dataclass
class Anomaly:
    price_kzt: float
    area_m2: float
    price_per_m2: float
    median_kzt_m2: float
    district_id: str
    month: str


def price_anomaly(kind: str, price_kzt: Optional[float], area_m2: Optional[float],
                  district_id: Optional[str], date: Optional[dt.date], prices: MarketPrices) -> Optional[Anomaly]:
    if kind != "full" or not price_kzt or not area_m2 or area_m2 <= 0 or date is None:
        return None
    month = date.strftime("%Y-%m")
    row = prices.median(district_id, month)
    if row is None or row.median_kzt_m2 <= 0:
        return None
    # exact decimal comparison, before any rounding; exactly 75 % is NOT an anomaly
    ppm = Decimal(repr(price_kzt)) / Decimal(repr(area_m2))
    if ppm < ANOMALY_RATIO * Decimal(repr(row.median_kzt_m2)):
        return Anomaly(price_kzt, area_m2, float(ppm), row.median_kzt_m2, str(district_id), month)
    return None
