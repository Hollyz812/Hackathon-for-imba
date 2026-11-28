"""The law behind each flag (CLAUDE.md §17.3).

The brief names the Law of the Republic of Kazakhstan of 07.04.2016 No. 486-V «О долевом участии в жилищном
строительстве», articles 7, 8, 18. **Which article / point applies to which flag, and every wording, is filled in
by the team after checking the official text on Әділет (adilet.zan.kz). Nothing here is written from memory.**

How to fill one flag (all fields optional; an empty or TODO field is never shown in the UI):

    "early_booking": {
        "articles": ["ст. …, п. …"],               # as written in the official text
        "explanation_ru": "…",                      # «Почему это важно», plain language
        "explanation_kk": "…",
        "source_url": "https://adilet.zan.kz/…",    # link to the article
    },
"""
from __future__ import annotations

from .models import FLAG_ORDER

TODO = "TODO: сверить с Әділет"

# Law named in the brief (CLAUDE.md §17.3). Shown only next to a filled article.
LAW_TITLE_RU = "Закон РК от 07.04.2016 № 486-V «О долевом участии в жилищном строительстве»"
LAW_TITLE_KK = TODO   # official Kazakh title – TODO: сверить с Әділет


def _todo() -> dict:
    return {"articles": [], "explanation_ru": TODO, "explanation_kk": TODO, "source_url": TODO}


# flag -> {articles, explanation_ru, explanation_kk, source_url}; TODO: сверить с Әділет (every entry)
LAW: dict[str, dict] = {flag: _todo() for flag in FLAG_ORDER}

FIELDS = ("articles", "explanation_ru", "explanation_kk", "source_url")


def filled(v) -> bool:
    """A value the UI may show: non-empty and not a TODO placeholder."""
    if isinstance(v, (list, tuple)):
        return any(filled(x) for x in v)
    return isinstance(v, str) and bool(v.strip()) and not v.strip().upper().startswith("TODO")


def law_for(flags, law: dict | None = None) -> dict[str, dict]:
    """Only the filled fields of the given flags; flags with nothing filled are left out."""
    law = LAW if law is None else law
    out: dict[str, dict] = {}
    for f in flags:
        e = law.get(f) or {}
        shown = {}
        arts = [a for a in (e.get("articles") or []) if filled(a)]
        if arts:
            shown["articles"] = arts
            if filled(LAW_TITLE_RU):
                shown["law_ru"] = LAW_TITLE_RU
            if filled(LAW_TITLE_KK):
                shown["law_kk"] = LAW_TITLE_KK
        for k in ("explanation_ru", "explanation_kk"):
            if filled(e.get(k)):
                shown[k] = e[k].strip()
        url = e.get("source_url")
        if filled(url) and str(url).startswith("https://"):
            shown["source_url"] = url.strip()
        if shown:
            out[f] = shown
    return out


def problems(law: dict | None = None) -> list[str]:
    """Structure check for the team after filling (also run by the tests)."""
    law = LAW if law is None else law
    errs = []
    for f, e in law.items():
        if f not in FLAG_ORDER:
            errs.append(f"{f}: unknown flag")
        for k in FIELDS:
            if k not in e:
                errs.append(f"{f}: missing field {k}")
        if not isinstance(e.get("articles", []), list):
            errs.append(f"{f}: articles must be a list")
        url = e.get("source_url")
        if filled(url) and not str(url).startswith("https://"):
            errs.append(f"{f}: source_url must be an https link")
    for f in FLAG_ORDER:
        if f not in law:
            errs.append(f"{f}: no entry")
    return errs
