"""Kazakh advice templates (CLAUDE.md §11).

TODO(kk-review): every string in this file must be checked by a native Kazakh speaker before the demo.
"""
from __future__ import annotations

from .models import SCHEMES

COMPLETED_KK = "Үй пайдалануға берілді. Үлестік құрылысты тексеру қолданылмайды."  # TODO(kk-review)

SCHEME_KK = {  # TODO(kk-review)
    "preliminary_contract": "алдын ала шарт",
    "early_booking": "ақылы бронь",
    "direct_installment": "үй пайдалануға берілгенге дейін құрылыс салушыға тікелей бөліп төлеу",
    "share_scheme": "ҮҚШ-дан тыс пайлық/үлестік схема",
}
BASIS_KK = {  # TODO(kk-review)
    "permit": "үлескерлердің ақшасын тартуға рұқсат",
    "guarantee": "Тұрғын үй құрылысының бірыңғай операторының кепілдігі",
}
MISSING_KK = {  # TODO(kk-review)
    "name": "ТҮК атауы",
    "building": "корпус/блок/кезек нөмірі",
    "address": "корпустың мекенжайы (шағын аудан немесе көше және үй нөмірі)",
    "price": "пәтердің толық бағасы",
    "area": "пәтердің ауданы",
}
Q_KK = {  # TODO(kk-review)
    "address": "Сатылатын пәтердің нақты мекенжайы және корпус/кезек нөмірі қандай?",
    "building": "Корпус/блок нөмірі қандай? Тізілімде бұл ТҮК-тің бірнеше корпусы бар.",
    "building_one": "Корпус/блок нөмірі қандай? Оны құжатпен растаңыз: корпус нөмірінсіз тізілім бойынша негізді "
                    "салыстыру мүмкін емес.",
    "contract": "Қандай шартқа қол қоямыз (кепілдігі бар ҮҚШ, сатып алу-сату шарты) және онда сатушы тарап кім?",
    "payment": "Қанша соманы, кімге және қай шотқа аудару керек — құрылыс салушыға, банкке (эскроу) немесе делдалға ма?",
    "basis": "Негіздеме құжатын атаңыз: әкімдіктің үлескерлердің ақшасын тартуға рұқсаты немесе Бірыңғай "
             "оператордың кепілдігі — нөмірі мен күні.",
    "developer": "Хабарландырудағы құрылыс салушы неге тізілімдегіден өзгеше? Сатушының осы үйдің "
                 "пәтерлерін сатуға құқығы бар екенін растайтын шартты көрсетіңіз.",
    "price": "Баға неге нарықтан төмен? Пәтердің толық құны қанша және оған не кірмейді?",
    "fullprice": "Пәтердің толық құны мен ауданы қандай?",
    "completed": "Үйді пайдалануға қабылдау актісін және сатушының пәтерге құқығын растайтын құжаттарды көрсетіңіз.",
    "problem": "Құрылыс қашан аяқталады және қазір үйді кім салып жатыр?",
}


def _date(d) -> str:
    return d.strftime("%d.%m.%Y") if d else "хабарландыру күні"


def _obj(c) -> str:
    if c.complex_label and c.complex_label != c.complex_id:
        return f"«{c.complex_label}» ({c.complex_id})"
    return c.complex_id or "нысан"


def _money(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def _reasons(c) -> list[str]:  # TODO(kk-review)
    fl = set(c.flags)
    r = []
    if "no_permit" in fl:
        r.append(f"{_date(c.date)} күнгі тізілім бойынша {_obj(c)} үшін үлескерлердің ақшасын тартуға негіз жоқ"
                 + (f" ({c.source_ref} жазбасы)" if c.source_ref else ""))
    if c.construction_status == "problem":
        r.append("нысан тізілімде проблемалы деп белгіленген")
    if "price_anomaly" in fl and c.anomaly is not None:
        a = c.anomaly
        r.append(f"1 м² бағасы {_money(a.price_per_m2)} ₸ — аудан медианасының ({_money(a.median_kzt_m2)} ₸, "
                 f"{a.month}) 75%-ынан төмен")
    if "developer_mismatch" in fl:
        r.append(f"хабарландыруда құрылыс салушы «{c.dev_text}» деп көрсетілген, ал тізілімде — «{c.dev_registry}»")
    sch = [SCHEME_KK[s] for s in SCHEMES if s in fl]
    if sch and "no_permit" not in fl and c.risk == "yellow":
        r.append("сатушы " + ", ".join(sch) + " ұсынады — үй пайдалануға берілгенге дейін бұл тек расталған "
                 "негізі бар ҮҚШ бойынша рұқсат етіледі")
    return r


def build_kk(c, qkeys: list[str]) -> str:  # TODO(kk-review)
    fl = set(c.flags)
    sch = [SCHEME_KK[s] for s in SCHEMES if s in fl]
    if "completed" in fl:
        head = COMPLETED_KK
        if c.risk == "yellow":
            head += " Бірақ тексеретін нәрсе бар: " + "; ".join(_reasons(c)) + "."
    elif c.risk == "red":
        head = (f"Жоғары тәуекел: {_date(c.date)} күнгі тізілім бойынша {_obj(c)} үшін үлескерлердің ақшасын "
                f"тартуға негіздеме құжаты жоқ ({c.source_ref} жазбасы), ал сатушы {', '.join(sch)} ұсынады. "
                "Төмендегі сұрақтарға жауап алмайынша ақша аудармаңыз.")
    elif c.risk == "yellow":
        head = "Тексеру қажет: " + "; ".join(_reasons(c)) + "."
    elif c.risk == "green":
        head = (f"Негіз расталды: {_date(c.date)} күнгі тізілім бойынша {_obj(c)} салынып жатыр, негізі — "
                f"{BASIS_KK.get(c.basis_status, c.basis_status)} ({c.source_ref} жазбасы). Мәтінде айқын тәуекел "
                "белгілері табылмады; төлем алдында құжаттарды салыстырыңыз.")
        if c.building_missing:
            head += " Хабарландыруда корпус нөмірі көрсетілмеген — оны нақтылаңыз."
    elif c.match_status == "not_found":
        keys = ", ".join(f"{k}: {v}" for k, v in c.lookup_keys.items()) or "—"
        head = (f"Нысан тізілімде табылмады ({_date(c.registry_date or c.date)} күнгі тізілім). "
                f"Іздеу кілттері: {keys}. Сатушыдан корпустың нақты деректемелерін сұраңыз.")
    else:
        miss = ", ".join(MISSING_KK[m] for m in c.missing if m in MISSING_KK) or "корпус туралы деректер"
        if c.candidate_label:
            head = (f"Тексеру үшін деректер жеткіліксіз: тізілімде «{c.candidate_label}» табылды, бірақ хабарландыруда "
                    f"корпус көрсетілмеген — онсыз негізді тексеру мүмкін емес. Нақтылаңыз: {miss}.")
        else:
            head = f"Тексеру үшін деректер жеткіліксіз. Нақтылаңыз: {miss}."
    if sch and c.risk == "insufficient_data":
        head += f" Сатушы {', '.join(sch)} ұсынады — корпус тексерілмейінше төлемеңіз."
    return head + "\nСатушыға сұрақтар:\n" + "\n".join(f"{i}. {Q_KK[k]}" for i, k in enumerate(qkeys, 1))
