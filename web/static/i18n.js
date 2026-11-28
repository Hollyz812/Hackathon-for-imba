// UI strings ru / kk. TODO(kk-review): Kazakh texts to be checked by a native speaker.
const I18N = {
  ru: {
    brand_sub: "Рентген сделки", nav_buyer: "Покупателю", nav_journal: "Журнал специалиста",
    reg_label: "Реестр", reg_objects: "корпусов", reg_latest: "последняя запись",
    reg_empty: "Реестр не загружен — проверка по реестру недоступна (ADAL_REGISTRY)",
    foot: "Предварительная проверка по открытым данным. Не является юридическим заключением.",
    intake_title: "Проверить объявление",
    intake_lead: "Вставьте текст объявления или перетащите скриншот. Сверим с реестром на дату и покажем доказательства.",
    text_ph: "Например: ЖК Демо, корпус 1. Бронь за 500 000 тенге, успейте!",
    drop: "Перетащите скриншот сюда, вставьте (Ctrl+V) или нажмите", clear_file: "убрать картинку",
    extra: "Дата проверки, цена, площадь, район", f_date: "Дата", f_price: "Цена, ₸", f_area: "Площадь, м²",
    f_district: "Район (district_id)", check: "Проверить", case_no: "ДЕЛО №", original: "Оригинал",
    hint_marks: "Жёлтым выделены точные цитаты, на которых основан вывод.", requisites: "Реквизиты",
    flags: "Признаки", evidence: "Доказательства", questions: "Вопросы продавцу и застройщику",
    copy_q: "Скопировать вопросы", copied: "Скопировано", download: "Скачать карточку", trace: "Ход проверки", ev_short: "док.", why: "Почему это важно:", law_link: "Статья закона",
    st_checking: "Проверяем…", st_ocr: "Распознаём текст на картинке…", st_need: "Вставьте текст или добавьте картинку.",
    st_garbage: "Текст на картинке распознан неуверенно. Исправьте его в поле слева и нажмите «Проверить».",
    st_ocr_off: "Распознавание картинок недоступно на сервере. Вставьте текст.", st_err: "Ошибка проверки: ",
    no_flags: "Признаков риска в тексте не найдено", no_evidence: "—",
    r_obj: "ЖК / корпус", r_cid: "complex_id", r_match: "Сопоставление", r_scope: "Стадия", r_price: "Тип цены",
    r_date: "Дата проверки", r_record: "Запись реестра",
    journal_title: "Журнал специалиста",
    journal_lead: "Загрузите predictions.jsonl (выход make predict) и исходный listings.jsonl — получите реестр дел, отсортированный по уровню риска.",
    optional: "необязательно", open: "Открыть журнал", filter_flags: "Фильтр по признакам:",
    th_risk: "Уровень", th_obj: "ЖК / корпус", th_flags: "Признаки", th_quote: "Цитата", th_date: "Дата",
    empty: "Нет строк под выбранный фильтр.", st_loading: "Загружаем…", st_rows: "строк",
  },
  kk: {
    brand_sub: "Мәміле рентгені", nav_buyer: "Сатып алушыға", nav_journal: "Маман журналы",
    reg_label: "Тізілім", reg_objects: "корпус", reg_latest: "соңғы жазба",
    reg_empty: "Тізілім жүктелмеген — тізілім бойынша тексеру қолжетімсіз (ADAL_REGISTRY)",
    foot: "Ашық деректер бойынша алдын ала тексеру. Заңгерлік қорытынды емес.",
    intake_title: "Хабарландыруды тексеру",
    intake_lead: "Хабарландыру мәтінін қойыңыз немесе скриншотты сүйреп әкеліңіз. Күнге сай тізіліммен салыстырып, дәлелдерін көрсетеміз.",
    text_ph: "Мысалы: Демо ТҮК, 1-корпус. 500 000 теңгеге бронь, үлгеріп қалыңыз!",
    drop: "Скриншотты осында сүйреңіз, қойыңыз (Ctrl+V) немесе басыңыз", clear_file: "суретті алып тастау",
    extra: "Тексеру күні, баға, аудан, аймақ", f_date: "Күні", f_price: "Бағасы, ₸", f_area: "Ауданы, м²",
    f_district: "Аймақ (district_id)", check: "Тексеру", case_no: "ІС №", original: "Түпнұсқа",
    hint_marks: "Сары түспен қорытындыға негіз болған нақты дәйексөздер белгіленген.", requisites: "Деректемелер",
    flags: "Белгілер", evidence: "Дәлелдер", questions: "Сатушы мен құрылыс салушыға сұрақтар",
    copy_q: "Сұрақтарды көшіру", copied: "Көшірілді", download: "Карточканы жүктеу", trace: "Тексеру барысы", ev_short: "дәл.", why: "Бұл неге маңызды:", law_link: "Заң бабы",
    st_checking: "Тексеріп жатырмыз…", st_ocr: "Суреттегі мәтінді танып жатырмыз…", st_need: "Мәтінді қойыңыз немесе сурет қосыңыз.",
    st_garbage: "Суреттегі мәтін сенімсіз танылды. Сол жақтағы өрісте түзетіп, «Тексеру» батырмасын басыңыз.",
    st_ocr_off: "Серверде суретті тану қолжетімсіз. Мәтінді қойыңыз.", st_err: "Тексеру қатесі: ",
    no_flags: "Мәтіннен тәуекел белгілері табылмады", no_evidence: "—",
    r_obj: "ТҮК / корпус", r_cid: "complex_id", r_match: "Сәйкестендіру", r_scope: "Кезеңі", r_price: "Баға түрі",
    r_date: "Тексеру күні", r_record: "Тізілім жазбасы",
    journal_title: "Маман журналы",
    journal_lead: "predictions.jsonl (make predict нәтижесі) мен бастапқы listings.jsonl жүктеңіз — тәуекел деңгейі бойынша сұрыпталған істер тізілімін аласыз.",
    optional: "міндетті емес", open: "Журналды ашу", filter_flags: "Белгілер бойынша сүзгі:",
    th_risk: "Деңгей", th_obj: "ТҮК / корпус", th_flags: "Белгілер", th_quote: "Дәйексөз", th_date: "Күні",
    empty: "Таңдалған сүзгіге сай жолдар жоқ.", st_loading: "Жүктеп жатырмыз…", st_rows: "жол",
  },
};

const LABELS = {
  risk: {
    red: ["Высокий риск", "Жоғары тәуекел"], yellow: ["Нужна проверка", "Тексеру қажет"],
    green: ["Основание подтверждено", "Негіз расталды"], insufficient_data: ["Недостаточно данных", "Деректер жеткіліксіз"],
    not_applicable: ["Дом введён", "Үй пайдалануға берілді"],
  },
  stamp: {
    red: ["РАЗРЕШЕНИЯ НЕТ", "РҰҚСАТ ЖОҚ"], yellow: ["ПРОВЕРЬТЕ", "ТЕКСЕРІҢІЗ"],
    green: ["ОСНОВАНИЕ ПОДТВЕРЖДЕНО", "НЕГІЗ РАСТАЛДЫ"], insufficient_data: ["УТОЧНИТЕ ДАННЫЕ", "ДЕРЕКТЕРДІ НАҚТЫЛАҢЫЗ"],
    not_applicable: ["ДОМ ВВЕДЁН", "ҮЙ ПАЙДАЛАНУҒА БЕРІЛДІ"],
  },
  flag: {
    no_permit: ["Нет разрешения", "Рұқсат жоқ"], completed: ["Дом введён", "Үй берілген"],
    unknown_object: ["Нет в реестре", "Тізілімде жоқ"], preliminary_contract: ["Предварительный договор", "Алдын ала шарт"],
    early_booking: ["Платная бронь", "Ақылы бронь"], direct_installment: ["Рассрочка застройщику", "Құрылыс салушыға бөліп төлеу"],
    share_scheme: ["Долевая / паевая схема", "Үлестік / пайлық схема"], developer_mismatch: ["Другой застройщик", "Басқа құрылыс салушы"],
    price_anomaly: ["Цена ниже рынка", "Баға нарықтан төмен"],
  },
  kind: { match: ["Объект", "Нысан"], registry: ["Реестр", "Тізілім"], text_flag: ["Текст", "Мәтін"], price: ["Цена", "Баға"], verdict: ["Итог", "Қорытынды"] },
  match: { matched: ["найден в реестре", "тізілімде табылды"], not_found: ["не найден", "табылмады"], insufficient_data: ["мало данных", "деректер аз"] },
  scope: { pre_completion: ["строится", "салынып жатыр"], completed: ["введён", "пайдалануға берілген"], unknown: ["неизвестно", "белгісіз"] },
  price: { full: ["полная цена", "толық баға"], deposit: ["первый взнос", "бастапқы жарна"], monthly: ["ежемесячный платёж", "ай сайынғы төлем"], unknown: ["не определён", "анықталмаған"] },
};
const SCHEME_FLAGS = ["preliminary_contract", "early_booking", "direct_installment", "share_scheme"];

let LANG = "ru";
try { LANG = localStorage.getItem("adal_lang") === "kk" ? "kk" : "ru"; } catch (e) { /* storage blocked */ }

function t(key) { return (I18N[LANG] && I18N[LANG][key]) || I18N.ru[key] || key; }
function lbl(group, key) { const v = LABELS[group] && LABELS[group][key]; return v ? v[LANG === "kk" ? 1 : 0] : (key || "—"); }

function applyI18n() {
  document.documentElement.lang = LANG === "kk" ? "kk" : "ru";
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-ph]").forEach((el) => { el.placeholder = t(el.dataset.i18nPh); });
  const b = document.getElementById("langBtn");
  if (b) b.textContent = LANG === "kk" ? "РУС" : "ҚАЗ";
}

document.addEventListener("DOMContentLoaded", () => {
  applyI18n();
  const b = document.getElementById("langBtn");
  if (b) b.addEventListener("click", () => {
    LANG = LANG === "kk" ? "ru" : "kk";
    try { localStorage.setItem("adal_lang", LANG); } catch (e) { /* ignore */ }
    applyI18n();
    document.dispatchEvent(new CustomEvent("langchange"));
  });
});

function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null) continue;
    if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else n.setAttribute(k, v);
  }
  for (const c of kids) if (c != null) n.append(c);
  return n;
}

// text with <mark class="hl"> at [start, end) spans; textContent only (no HTML injection)
function markedText(text, spans) {
  const frag = document.createDocumentFragment();
  const ss = [...(spans || [])].sort((a, b) => a[0] - b[0]);
  let pos = 0;
  for (const [a, b] of ss) {
    if (a < pos) continue;
    frag.append(text.slice(pos, a));
    frag.append(el("mark", { class: "hl", text: text.slice(a, b) }));
    pos = b;
  }
  frag.append(text.slice(pos));
  return frag;
}

function animateMarks(root) {
  const ms = root.querySelectorAll("mark.hl, .marks i");
  ms.forEach((m, i) => setTimeout(() => m.classList.add("on"), 260 + i * 120));
}
