"""Risk level (CLAUDE.md §9). Rules are applied strictly top to bottom. Only code decides."""
from __future__ import annotations

from .models import INDEPENDENT, SCHEMES, sort_flags

_SCHEMES = set(SCHEMES)
_INDEP = set(INDEPENDENT)


def decide(match_status: str, scope: str, construction_status: str, basis_status: str,
           flags: set[str]) -> tuple[str, list[str]]:
    """Returns (risk, flags). `flags` must already contain no_permit / unknown_object / text flags."""
    flags = set(flags)
    matched = match_status == "matched"

    # 1. completed building: payment schemes do not count
    if scope == "completed":
        flags.add("completed")
        return ("yellow" if flags & _INDEP else "not_applicable"), sort_flags(flags)

    no_permit = "no_permit" in flags
    schemes = bool(flags & _SCHEMES)

    # 2. «problem» counts as confirmed construction (pre_completion) – README §interpretations
    if matched and scope == "pre_completion" and no_permit and schemes:
        return "red", sort_flags(flags)

    # 3.
    if (flags & _INDEP) or construction_status == "problem" or no_permit or \
            (matched and construction_status == "building" and schemes):
        return "yellow", sort_flags(flags)

    # 4. object / stage / basis not determined
    if not matched or scope == "unknown" or basis_status == "unknown":
        return "insufficient_data", sort_flags(flags)

    # 5.
    if matched and construction_status == "building" and basis_status in ("permit", "guarantee"):
        return "green", sort_flags(flags)

    return "insufficient_data", sort_flags(flags)
