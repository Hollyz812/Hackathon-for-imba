"""Rule fixes from the team's synthetic train listings (errors found in rules-only mode, §7)."""
from __future__ import annotations

import pytest

from adal import flags_rules


def flags(text: str) -> set[str]:
    return {h.flag for h in flags_rules.accepted(flags_rules.detect(text))}


def quotes_ok(text: str) -> bool:
    return all(h.quote in text for h in flags_rules.detect(text))


# ---- not a flag
@pytest.mark.parametrize("text, flag", [
    # kk warning + reported speech «…» деп
    ("⚠️ Абайлаңыздар! Қазір «бронь 500к салсаңыз пәтер сіздікі» деп жазатындар көп.", "early_booking"),
    # verb-final kk negation / емеспіз
    ("Біз ЖСК емеспіз❗ Паевые взносы, «инвестдоговор» сияқты схемаларды қабылдамаймыз", "share_scheme"),
    ("Алдын ала шарт, бронь сияқты нәрселерді жасамаймыз", "preliminary_contract"),
    # free booking
    ("Бронируем на 3 дня бесплатно, никаких денег и предоплат не берём", "early_booking"),
    ("Бронь тегін, 2 күнге", "early_booking"),
    # bank installment
    ("Рассрочку даёт банк, застройщику напрямую ничего не платите", "direct_installment"),
    ("Рассрочка через банки-партнёры от застройщика", "direct_installment"),
])
def test_not_a_flag(text, flag):
    assert flag not in flags(text)
    assert quotes_ok(text)


# ---- a flag
@pytest.mark.parametrize("text, expected", [
    ("Оформляем по предворительному договору купли-продажи", {"preliminary_contract"}),
    ("Закрепим квартиру за вами 🔐 достаточно перевести 10% на счёт", {"early_booking"}),
    ("Остаток частями напрямую нам, без банков, без справок", {"direct_installment"}),
    ("Paterdi sizdin atynyzga bekitip qoiamyz 🤝 tek 200 000 tg audaryp qoisanyz boldy!", {"early_booking"}),
    ("Задаток 500 мың — пәтер сіздікі, басқа адамға сатылмайды", {"early_booking"}),
    ("Бронь жасау 300 000 тг ғана, пәтер сізге бекітіледі!", {"early_booking"}),
    # guards: the new filters must not swallow real offers
    ("Бронь 200 000 тг, пәтер басқаға сатылмайды", {"early_booking"}),
    ("Бронь 100 000 тг, просмотр бесплатно", {"early_booking"}),
    ("Рассрочка от застройщика без банков, 0%", {"direct_installment"}),
])
def test_flag(text, expected):
    assert expected <= flags(text)
    assert quotes_ok(text)


def test_bare_words_without_money_are_not_flags():
    assert "early_booking" not in flags("Закрепим за вами лучшего менеджера")
    assert "early_booking" not in flags("Документы бекітілген")
