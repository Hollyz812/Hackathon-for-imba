"""Listing → registry complex matching (CLAUDE.md §6)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

from rapidfuzz import fuzz, process

from .keys import ListingKeys, extract_keys
from .normalize import skeleton, strip_name_stopwords
from .registry import Complex, Registry

# Tuned on TRAIN only (start value from CLAUDE.md). Override with ADAL_NAME_THRESHOLD.
NAME_THRESHOLD = float(os.getenv("ADAL_NAME_THRESHOLD", "88"))
# Names whose skeleton is shorter than this must match a whole token exactly.
SHORT_NAME_LEN = 4
# Brief §4.2: «при … единственном кандидате без достоверной привязки к блоку требуется уточнение».
# One registry candidate found by name / BIN only (no building number confirmed by the registry and no address with
# a house) → match_status insufficient_data, complex_id null (like «several buildings»); advice names the
# candidate and asks for the building. False restores the old policy: matched with NAME_ONLY_CONFIDENCE.
SINGLE_CANDIDATE_NEEDS_BUILDING = True
NAME_ONLY_CONFIDENCE = 0.7

CONF = {
    ("name", "building"): 1.0,
    ("name", "address"): 0.95,
    ("address", "building"): 0.9,
    ("bin", "building"): 0.9,
    ("address",): 0.8,
    ("name",): NAME_ONLY_CONFIDENCE,
    ("bin",): 0.6,
}


@dataclass
class MatchResult:
    status: str                       # matched | not_found | insufficient_data
    complex_id: Optional[str] = None
    confidence: float = 0.0
    keys: ListingKeys = field(default_factory=ListingKeys)
    candidates: list[str] = field(default_factory=list)
    name_hit: Optional[str] = None    # registry name variant that matched
    name_score: float = 0.0
    via: tuple = ()
    building_missing: bool = False    # matched/ambiguous without an explicit building number
    reason: str = ""

    def lookup_keys(self) -> dict:
        k = self.keys
        d: dict = {}
        if k.names:
            d["name"] = k.names[0]
        elif self.name_hit:
            d["name"] = self.name_hit
        if k.designators:
            d["building"] = ", ".join(f"{x.kind}:{x.num}" for x in k.designators)
        if k.mkr:
            d["mkr"] = k.mkr[0]
        if k.streets:
            d["street"] = k.streets[0]
        if k.houses:
            d["house"] = k.houses[0]
        if k.bins:
            d["bin"] = k.bins[0]
        return d


class Matcher:
    def __init__(self, registry: Registry):
        self.reg = registry
        # (base_name, complex_id) pairs grouped by token count
        self.by_len: dict[int, list[tuple[str, str]]] = {}
        for c in registry.complexes.values():
            for b in c.base_names:
                n = len(b.split())
                self.by_len.setdefault(n, []).append((b, c.complex_id))

    # ------------------------------------------------------------- name search
    def name_candidates(self, text: str) -> dict[str, float]:
        """complex_id → best name score (0..100) using token_set_ratio over text windows."""
        toks = skeleton(text).split()
        scores: dict[str, float] = {}
        if not toks:
            return scores
        tokset = set(toks)
        for n, pairs in self.by_len.items():
            names = [p[0] for p in pairs]
            windows = set()
            for size in (n, n + 1):
                for i in range(0, max(0, len(toks) - size) + 1):
                    windows.add(" ".join(toks[i:i + size]))
            windows = list(windows)
            if not windows:
                continue
            for name, cid in pairs:
                if len(name.replace(" ", "")) < SHORT_NAME_LEN:
                    best = 100.0 if all(t in tokset for t in name.split()) else 0.0
                else:
                    hit = process.extractOne(name, windows, scorer=fuzz.token_set_ratio, score_cutoff=NAME_THRESHOLD)
                    best = float(hit[1]) if hit else 0.0
                if best >= NAME_THRESHOLD and best > scores.get(cid, 0):
                    scores[cid] = best
        return scores

    # ------------------------------------------------------------- filters
    @staticmethod
    def _desig_ok(c: Complex, want: dict[str, set[str]]) -> Optional[bool]:
        """True = compatible and confirmed, False = contradicts, None = registry has no info."""
        confirmed = False
        for kind, nums in want.items():
            have = c.designators.get(kind)
            if not have:
                continue
            if not (have & nums):
                return False
            confirmed = True
        return True if confirmed else None

    @staticmethod
    def _addr_ok(c: Complex, k: ListingKeys) -> bool:
        if not k.houses or not c.houses:
            return False
        if not (set(k.houses) & c.houses):
            return False
        if k.mkr and c.mkr:
            return bool(set(k.mkr) & c.mkr)
        if k.streets and c.streets:
            return any(fuzz.ratio(a, b) >= 85 for a in k.streets for b in c.streets)
        return bool(k.mkr or k.streets)

    # ------------------------------------------------------------- main
    def match(self, text: str) -> MatchResult:
        k = extract_keys(text)
        res = MatchResult(status="insufficient_data", keys=k)
        cx = self.reg.complexes
        want = k.desig_map()

        name_scores = self.name_candidates(text)
        if name_scores:  # keep only the best tier (e.g. exact over fuzzy)
            top = max(name_scores.values())
            name_scores = {c: s for c, s in name_scores.items() if s >= top - 2}
        bin_c = {cid for cid, c in cx.items() if c.bins & set(k.bins)} if k.bins else set()
        addr_c = {cid for cid, c in cx.items() if self._addr_ok(c, k)} if k.full_address else set()

        via: list[str] = []
        if name_scores:
            cands = set(name_scores)
            via.append("name")
            if bin_c and cands & bin_c:
                cands &= bin_c
        elif bin_c:
            cands = set(bin_c)
            via.append("bin")
        elif addr_c:
            cands = set(addr_c)
            via.append("address")
        else:
            cands = set()

        if cands and want:
            ok = {cid for cid in cands if self._desig_ok(cx[cid], want) is True}
            unk = {cid for cid in cands if self._desig_ok(cx[cid], want) is None}
            if ok:
                cands = ok
                via.append("building")
            else:
                cands = unk  # registry carries no designator info for these
        if len(cands) > 1 and addr_c and "address" not in via:
            inter = cands & addr_c
            if inter:
                cands = inter
                via.append("address")

        res.candidates = sorted(cands)
        sufficient = bool(k.names) or bool(name_scores) or k.full_address

        if len(cands) == 1:
            cid = next(iter(cands))
            res.status, res.complex_id = "matched", cid
            has_name, has_bld = "name" in via, "building" in via
            has_addr = "address" in via or cid in addr_c
            has_bin = "bin" in via or cid in bin_c
            if has_name and has_bld:
                conf = CONF[("name", "building")]
            elif has_name and has_addr:
                conf = CONF[("name", "address")]
            elif (has_addr or has_bin) and has_bld:
                conf = CONF[("address", "building")]
            elif has_addr:
                conf = CONF[("address",)]
            elif has_name:
                conf = CONF[("name",)]
            else:
                conf = CONF[("bin",)]
            if "name" in via:
                res.name_score = name_scores.get(cid, 100.0)
                conf *= res.name_score / 100.0
                res.name_hit = cx[cid].label
            res.confidence = round(conf, 2)
            res.building_missing = not has_bld and not has_addr
            res.via = tuple(via)
            res.reason = "+".join(via)
            if res.building_missing and SINGLE_CANDIDATE_NEEDS_BUILDING:
                res.name_hit = cx[cid].label
                res.status, res.complex_id, res.confidence = "insufficient_data", None, 0.0
                res.reason = "single candidate without a building binding"
        elif len(cands) > 1:
            res.status = "insufficient_data"
            groups = {cx[c].group for c in cands}
            res.reason = "several buildings of one complex" if len(groups) == 1 else "several complexes"
            res.building_missing = len(groups) == 1
            res.name_hit = cx[res.candidates[0]].label if len(groups) == 1 else None
        elif sufficient:
            res.status = "not_found"
            res.reason = "keys present, no registry match"
        else:
            res.status = "insufficient_data"
            res.reason = "not enough keys"
        return res


def exact_name_match(registry: Registry, text: str) -> list[str]:
    """Baseline matcher: a registry name (stop words removed) appears verbatim in the text."""
    sk = " " + strip_name_stopwords(text) + " "
    hits = []
    for c in registry.complexes.values():
        for n in c.names:
            b = strip_name_stopwords(n)
            if b and (" " + b + " ") in sk:
                hits.append(c.complex_id)
                break
    return hits
