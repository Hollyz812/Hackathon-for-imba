"""Baseline (CLAUDE.md §12): ru keywords without negation handling, exact-name matching, same engine."""
from __future__ import annotations

import re

from .flags_rules import Hit
from .keys import extract_keys
from .matching import MatchResult, exact_name_match
from .models import Listing, Prediction
from .normalize import clause_span, fold
from .pipeline import Context, safe_predict

KEYWORDS = {
    "preliminary_contract": r"предварительн\w*\s+договор\w*",
    "early_booking": r"брон\w*",
    "direct_installment": r"рассроч\w*",
    "share_scheme": r"паев\w*|долев\w*",
}


def keyword_hits(text: str) -> list[Hit]:
    f = fold(text)
    out = []
    for flag, rx in KEYWORDS.items():
        m = re.search(rx, f)
        if m:
            a, b = clause_span(text, m.start())
            out.append(Hit(flag, text[a:b], 1.0, m.start(), m.end()))
    return out


def baseline_match(ctx: Context, text: str) -> MatchResult:
    keys = extract_keys(text)
    hits = exact_name_match(ctx.registry, text)
    if len(hits) == 1:
        return MatchResult(status="matched", complex_id=hits[0], confidence=1.0, keys=keys, via=("name",))
    if not hits and keys.names:
        return MatchResult(status="not_found", keys=keys)
    return MatchResult(status="insufficient_data", keys=keys, candidates=hits)


def predict(listing: Listing, ctx: Context) -> Prediction:
    search = listing.text + ("\n" + listing.address_raw if listing.address_raw else "")
    return safe_predict(listing, ctx, hits=keyword_hits(listing.text), match=baseline_match(ctx, search))
