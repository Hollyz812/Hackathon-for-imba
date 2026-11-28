# Adal Baspana — «Рентген сделки» · техническое задание для Claude Code

Положи этот файл в корень репозитория как `CLAUDE.md`. Это контракт проекта: при расхождении с твоими идеями прав этот файл, а при расхождении этого файла с брифом трека — бриф (`docs/brief.pdf`, положить в репо).

## 0. Контекст и жёсткие рамки

- Хакатон AI Hackathon 2026, Актау, трек **Adal Baspana**: предварительная проверка объявлений о продаже квартир в новостройках.
- **Дедлайн: 30.11.2026, 12:00 (UTC+5).** Сдаём в 11:00. Всё, что не успевает, режется (порядок — §13).
- Жюри клонирует репо, собирает Docker и запускает `make predict` **на своих объявлениях и на своём registry.csv**. Ничего не хардкодить, пути — только через переменные.
- Лимит: **600 объявлений ≤ 30 минут** (≤ 3 с на объявление) в чистом контейнере.
- Любой вывод без доказательства (точная цитата, запись реестра, расчёт) считается ошибкой.
- **Никогда не заполняй registry.csv, market_prices.csv или разметку из своей памяти.** Данные собирает команда. Ты пишешь код, схемы, валидаторы и шаблоны.
- Язык кода и идентификаторов — английский. Пользовательские тексты — русский и казахский.

## 1. Стек

- Python 3.11, `pydantic` v2, `rapidfuzz`, `orjson`, `typer` (CLI), `pytest`.
- LLM через HTTP API, провайдер настраивается (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` в `.env`). Async-клиент `httpx`.
- OCR: `pytesseract` + системные пакеты `tesseract-ocr tesseract-ocr-rus tesseract-ocr-kaz tesseract-ocr-eng`. Рисование: `Pillow`.
- STT: интерфейс `stt.transcribe(path) -> str` с реализацией через API (alem.plus или Whisper API — выбор команды, ключ в `.env`).
- Бот: `aiogram` 3. Веб: `FastAPI` + Jinja2 + чистый CSS/JS, без тяжёлых фреймворков. Карта: Leaflet + OSM-тайлы. Excel: `openpyxl`.

## 2. Структура репозитория

```
adal/
  __init__.py
  cli.py            # typer: check, validate, metrics, baseline
  models.py         # pydantic-модели входа/выхода (§4)
  io.py             # чтение jsonl/csv, запись jsonl
  normalize.py      # нормализация текста и названий (§6)
  registry.py       # загрузка реестра, активная запись на дату (§5)
  matching.py       # сопоставление объявления с корпусом (§6)
  flags_rules.py    # правила для текстовых флагов ru+kk (§7)
  flags_llm.py      # LLM-проход для перефразировок + кэш (§7)
  price.py          # price_kind и price_anomaly (§8)
  engine.py         # итоговый уровень риска, порядок правил (§9)
  evidence.py       # сборка и проверка доказательств (§10)
  advice.py         # шаблоны советов ru/kk (§11)
  pipeline.py       # одно объявление -> Prediction
  baseline.py       # базовый вариант на ключевых словах (§12)
  metrics.py        # метрики из брифа (§12)
xray/
  ocr.py            # OCR со словами и bbox
  render.py         # маркер + штамп на изображении
  stt.py
bot/
  main.py           # aiogram
web/
  app.py            # FastAPI: страница покупателя + журнал специалиста
  templates/ static/
data/
  registry.csv  market_prices.csv
  listings_train.jsonl  listings_val.jsonl
  labels_train.jsonl  labels_val.jsonl   # эталон отдельно от входа
  llm_cache/                             # кэш ответов LLM (коммитится для val)
schemas/            # JSON Schema входа и выхода (генерировать из pydantic)
tests/
  fixtures/         # контрольные случаи (§14)
  test_cases.py
Makefile  Dockerfile  .env.example  README.md  SUBMISSION.md
```

## 3. CLI и Makefile

```
adal check --listings L --registry R --prices P --out O
adal validate --listings L --predictions O        # цитаты = точные подстроки, коды из таксономии, все listing_id на месте
adal metrics --predictions O --labels LABELS      # §12
adal baseline --listings L --registry R --prices P --out O
```

Makefile (все пути переопределяемы):

```make
LISTINGS ?= data/listings_val.jsonl
REGISTRY ?= data/registry.csv
PRICES   ?= data/market_prices.csv
OUT      ?= predictions_val.jsonl
LABELS   ?= data/labels_val.jsonl

predict:   ; python -m adal.cli check --listings $(LISTINGS) --registry $(REGISTRY) --prices $(PRICES) --out $(OUT) && python -m adal.cli validate --listings $(LISTINGS) --predictions $(OUT)
test:      ; pytest -q
metrics:   ; python -m adal.cli metrics --predictions $(OUT) --labels $(LABELS)
baseline:  ; python -m adal.cli baseline --listings $(LISTINGS) --registry $(REGISTRY) --prices $(PRICES) --out baseline_val.jsonl
bot:       ; python -m bot.main
web:       ; uvicorn web.app:app --host 0.0.0.0 --port 8000
```

Docker: `python:3.11-slim`, apt `make tesseract-ocr tesseract-ocr-rus tesseract-ocr-kaz tesseract-ocr-eng`, `pip install -r requirements.txt`, `WORKDIR /app`, `CMD ["make","predict"]`. Запуск у жюри: `docker build -t adal . && docker run --rm --env-file .env -v "$PWD":/app adal make predict LISTINGS=... REGISTRY=...`. `make predict` **никогда не падает**: нет ключа или API лёг → режим «только правила» и предупреждение в stderr.

## 4. Форматы (из брифа, обязательны)

**Вход `listings_*.jsonl`:** `listing_id, source, date (YYYY-MM-DD), text, price_kzt, area_m2, address_raw, district_id`. Любое поле, кроме `listing_id` и `text`, может быть null.

**`registry.csv`:** `complex_id, address, land_plot, names, developer, developer_bin, construction_status (building|problem|completed|unknown), basis_status (permit|guarantee|confirmed_absent|unknown), valid_from, valid_to, source_ref, document_ref`. В `names` варианты через `|`. Для одного complex_id несколько строк с непересекающимися периодами. Ещё нужно поле ЖК, чтобы группировать корпуса: `complex_group` (название ЖК) — **добавь его и задокументируй**; если в CSV жюри его нет, выводи группу из `names`.

**`market_prices.csv`:** `district_id, month (YYYY-MM), median_kzt_m2, period, n_obs, method`.

**Выход (одна строка на каждый входной listing_id, порядок как во входе):**

```json
{"listing_id": "...", "complex_id": "...|null", "match_status": "matched|not_found|insufficient_data",
 "match_confidence": 0.0, "construction_scope": "pre_completion|completed|unknown",
 "price_kind": "full|deposit|monthly|unknown", "flags": ["..."],
 "risk": "red|yellow|green|insufficient_data|not_applicable",
 "evidence": [...], "advice_ru": "...", "advice_kk": "..."}
```

Эталон (DEMO-01 из брифа) — тест №1, совпадение побайтно по полям, кроме текстов advice:

```json
{"listing_id":"DEMO-01","complex_id":"DEMO-C1","match_status":"matched","match_confidence":1,
 "construction_scope":"pre_completion","price_kind":"unknown","flags":["no_permit","early_booking"],"risk":"red",
 "evidence":[{"flag":"early_booking","type":"text","quote":"бронь за 500 000 тенге"},
  {"flag":"no_permit","type":"registry","complex_id":"DEMO-C1","source_ref":"DEMO-R1","field":"basis_status","value":"confirmed_absent"}]}
```

Вход DEMO-01: текст «ЖК Демо, корпус 1: бронь за 500 000 тенге», дата 2026-11-27; строка реестра DEMO-R1: DEMO-C1, building, confirmed_absent, valid_from 2026-11-01.

## 5. Реестр на дату

- Активная строка: `valid_from <= date < valid_to`; пустой `valid_to` = открытый период.
- Нет активной строки → `construction_status = unknown`, `basis_status = unknown`.
- `construction_status`: building|problem → `pre_completion`; completed → `completed`; unknown → `unknown`.
- `confirmed_absent` только из CSV. Код никогда не выводит его сам.

## 6. Нормализация и сопоставление

**normalize(text):** lower, `ё→е`, унификация кавычек и дефисов, схлопывание пробелов, транслит латиница↔кириллица для названий (таблица в коде, включая казахские буквы ә ғ қ ң ө ұ ү һ і с вариантами «а/г/к/н/о/у/у/х/и»). Стоп-слова названий: «жк», «жилой комплекс», «тұрғын үй кешені», «ук», «residence», «complex» и т.п. Числа: «32а мкр», «32 А микрорайон», «32а шағын аудан» → `mkr:32a`.

**Извлечение ключей из объявления:** название ЖК (фаззи по всем `names`), БИН (`\b\d{12}\b`), микрорайон и дом, корпус/блок/очередь/башня + номер, включая порядковые слова («вторая башня», «екінші блок») и kk-формы («блок», «кезек», «корпус»).

**Решение (`matching.py`):**

1. Кандидаты: БИН точно → фаззи по названию (`rapidfuzz.token_set_ratio` по нормализованным строкам, порог подобрать на train, стартовать с 88) → адрес (микрорайон + дом).
2. Ровно один complex_id → `matched`, `match_confidence` = функция от силы совпадения (1.0 при названии + корпус, ниже при одном названии).
3. Несколько корпусов одного ЖК и корпус не указан, или несколько ЖК → `insufficient_data`, `complex_id = null`.
4. Есть достаточные реквизиты (название ЖК **или** полный адрес с домом), но совпадений нет → `not_found`, `complex_id = null`, флаг `unknown_object`.
5. Реквизитов мало (нет ни названия, ни полного адреса) → `insufficient_data` без `unknown_object`.

Решение по «единственному корпусу ЖК без явного номера корпуса» вынести в константу и задокументировать в README (по умолчанию: matched с confidence 0.7 и вопросом о корпусе в совете).

## 7. Текстовые флаги

Четыре схемы оплаты: `preliminary_contract`, `early_booking`, `direct_installment`, `share_scheme`. Плюс `developer_mismatch` (нужна цитата с именем застройщика).

**Правило разметки:** флаг ставится, только если продавец **сам предлагает** схему. Отрицания («не берём бронь», «бронь не требуется», «бронь жасамаймыз»), цитаты чужих слов, предупреждения («остерегайтесь предварительных договоров»), информационные сообщения и голое упоминание слова — **не флаг**. Бесплатная запись на просмотр — не `early_booking`. «Ипотека» сама по себе не флаг. «Рассрочка» → `direct_installment` только если платёж идёт застройщику до ввода.

**Слой 1 — правила (`flags_rules.py`):** словари паттернов ru + kk + транслит для каждого флага. Каждое срабатывание возвращает span предложения. Отдельный детектор отрицаний в окне вокруг совпадения (ru: не, нет, без, не требуется, не принимаем; kk: -ма/-ме/-ба/-бе/-па/-пе + «емес», «жоқ», «қажет емес»). Примеры kk: «алдын ала келісімшарт», «үлестік құрылыс», «бронь жасау», «брондау», «пайлық жарна», «бөліп төлеу». Выход: `{flag, quote, confidence}`.

**Слой 2 — LLM (`flags_llm.py`):** вызывается **только** если правила нашли кандидата с низкой уверенностью или текст содержит триггерные слова без однозначного правила. Промпт: таксономия + правила разметки + 6–8 примеров (включая отрицания и kk). Ответ — строго JSON `[{"flag":..., "quote":...}]`, `temperature=0`. Каждая цитата проверяется как точная подстрока исходного текста (после нормализации пробелов искать исходный span); не нашлась — флаг отбрасывается. Кэш на диске: ключ `sha256(model + prompt_version + text)`. Async, параллельно 8 запросов, таймаут 20 с, 2 ретрая, потом откат на правила.

`developer_mismatch`: в тексте прямо назван застройщик (по словарю застройщиков из реестра + паттерны «застройщик ...», «ТОО ...», «құрылыс салушы ...»), и он ≠ `developer` сопоставленного корпуса. Агентство, посредник, собственник от своего имени — не расхождение.

## 8. Цена

**price_kind:** по тексту вокруг суммы из карточки. Слова «первый взнос», «бастапқы жарна», «от N% взнос» → `deposit`; «в месяц», «айына», «ежемесячно» → `monthly`; сумма прямо названа ценой квартиры и цена за м² правдоподобна → `full`; противоречие или нет данных → `unknown`. Диапазон правдоподобия ₸/м² — константа, подобрать на train и задокументировать.

**price_anomaly:** только при `price_kind == full`, `area_m2 > 0` и найденной медиане. Медиана: строка `market_prices.csv` с тем же `district_id` и `month` = месяц объявления, чей `period` — 12 полных месяцев до этого месяца (задокументировать интерпретацию). Флаг, если `price_kzt / area_m2 < 0.75 * median` **строго**. Сравнение до округления. Ровно 75% — флага нет.

## 9. Движок уровней (`engine.py`) — порядок строго сверху вниз

```
SCHEMES = {preliminary_contract, early_booking, direct_installment, share_scheme}
INDEPENDENT = {developer_mismatch, price_anomaly}

1. scope = completed → advice содержит «Дом введён. Проверка долевого строительства неприменима»;
   flags += completed;  risk = yellow если flags ∩ INDEPENDENT, иначе not_applicable.  STOP
2. matched & pre_completion & no_permit & flags ∩ SCHEMES                → red
3. flags ∩ INDEPENDENT  или  status == problem  или  no_permit
   или (matched & status == building & flags ∩ SCHEMES)                  → yellow
4. не определены объект / стадия / основание (basis unknown)             → insufficient_data
5. matched & building & basis ∈ {permit, guarantee}                      → green
```

- Для введённого корпуса схемы оплаты в уровне не участвуют (но текстовые флаги остаются в `flags`).
- `no_permit` ставится только при matched + активная строка + `confirmed_absent`.
- Красный при `problem` + `confirmed_absent` + схема: считать `problem` подтверждённым строительством (pre_completion). Задокументировать.
- Текстовые флаги сохраняются при любом уровне, в том числе при insufficient_data и not_found.
- Уровень считает только код. LLM на уровень не влияет.

## 10. Доказательства (`evidence.py`)

| Флаг | Доказательство |
|---|---|
| 4 схемы | `{"flag","type":"text","quote"}` — точная подстрока `text` |
| no_permit, completed | `{"flag","type":"registry","complex_id","source_ref","field","value"}` |
| developer_mismatch | registry-запись (`field":"developer"`) **и** text-цитата с именем |
| unknown_object | `{"flag","type":"lookup","keys":{...},"match_status":"not_found"}` |
| price_anomaly | `{"flag","type":"calculation","price_kzt","area_m2","price_per_m2","median_kzt_m2","district_id","month"}` |

`adal validate` падает с ненулевым кодом, если хоть одна цитата не является подстрокой, есть неизвестный код флага/уровня или пропущен listing_id. Запускается в конце `make predict`.

## 11. Советы (`advice.py`)

- **Шаблоны, не LLM** — детерминированно, быстро, без выдумок. Структура: 1–2 предложения вывода + 3–5 конкретных вопросов застройщику/продавцу (адрес корпуса, вид договора, сумма и получатель платежа, документ-основание с номером и датой).
- Вопросы выбираются по флагам и уровню. Для insufficient_data совет на обоих языках **называет недостающее**: ЖК, корпус/очередь, адрес, полная цена, площадь.
- Для not_found: показать ключи поиска и дату реестра.
- Казахские шаблоны в отдельном файле `adal/advice_kk.py`. Помечены TODO для проверки носителем языка.

## 12. Метрики и базовый вариант

`labels_*.jsonl`: `listing_id, match_status, complex_id, flags, risk`.

`adal metrics` выводит таблицу (и пишет `metrics_val.json`):

- точность match_status и complex_id;
- recall(red), FPR(red);
- macro-F1 по 9 флагам;
- взвешенный F1 риска: `(2·F1_red + F1_yellow + F1_green + F1_insufficient_data + F1_not_applicable) / 6`, где `F1 = 2TP / (2TP + FP + FN)`;
- всё то же отдельно для подмножеств: kk/смешанные (поле `lang` в labels), real/synthetic (поле `source`);
- время обработки и число LLM-вызовов, оценка стоимости на 1000 объявлений.

`baseline`: только поиск ключевых слов (ru) без отрицаний, сопоставление по точному названию, тот же движок уровней. Нужен для сравнения в README и презентации.

Val фиксируется командой до настройки правил. **Никогда не подбирай пороги и промпты по val.** Только train.

## 13. Рентген, бот, веб — после того как ядро зелёное

**xray/ocr.py:** `ocr(image) -> (text, words)`, где `words = [{text, bbox, char_start, char_end}]` с отображением на склеенный `text`. Язык `kaz+rus+eng`.

**xray/render.py:** `render(image, prediction, words) -> image`. Для каждой text-цитаты из evidence найти слова, перекрывающие span цитаты, и нарисовать полупрозрачный маркер `#FFE14D` (alpha ~60%) под ними. Штамп: круг/прямоугольник с двойной рамкой, повёрнут ~−8°, цвет и текст по уровню:

| risk | Цвет | Текст ru / kk |
|---|---|---|
| red | #C8102E | РАЗРЕШЕНИЯ НЕТ / РҰҚСАТ ЖОҚ |
| yellow | #D98E04 | ПРОВЕРЬТЕ / ТЕКСЕРІҢІЗ |
| green | #1F7A4D | ОСНОВАНИЕ ПОДТВЕРЖДЕНО / НЕГІЗ РАСТАЛДЫ |
| insufficient_data | #1D4E89 | УТОЧНИТЕ ДАННЫЕ / ДЕРЕКТЕРДІ НАҚТЫЛАҢЫЗ |
| not_applicable | #7A7A7A | ДОМ ВВЕДЁН / ҮЙ ПАЙДАЛАНУҒА БЕРІЛДІ |

Под текстом штампа мелко — `source_ref` и дата записи. Казахские надписи — TODO на проверку носителем. Маркер рисуется **только** по цитатам, прошедшим validate.

**bot/main.py:** принимает текст, фото, документ-картинку, voice. Фото → OCR → pipeline → render → отправить картинку + совет + inline-кнопки «Скопировать вопросы», «ҚАЗ/РУС», «Переслать семье» (отдаёт картинку как отдельное сообщение для пересылки). Voice → STT → pipeline → карточка расшифровки с подсветкой (render текста на «бумажном» фоне). Если OCR дал мусор — показать распознанный текст и попросить прислать исправленный. Реестр и цены бот берёт из `data/`, дата = сегодня (или указанная пользователем).

**web/app.py:**
- `/` — страница покупателя: вставить текст или перетащить скриншот → тот же результат, что в боте, вёрстка «дело»: слева оригинал с маркером, справа реквизиты, сверху штамп. Переключатель ҚАЗ/РУС.
- `/journal` — журнал специалиста: загрузка `predictions.jsonl` + исходного `listings.jsonl`; счётчики по уровням; карта Leaflet с точками ЖК (координаты — опциональная колонка `lat,lon` в реестре; нет координат — карта не показывается); таблица: уровень, ЖК/корпус, флаги, цитата с маркером, source_ref, дата; сортировка red → yellow → insufficient_data → green → not_applicable; фильтр по флагам; кнопка «Excel» (`openpyxl`, те же колонки, цвет строки по уровню).
- Дизайн: фон «бумага» #F4EFE6, текст #1B1B1F, заголовки и штампы узким жирным шрифтом с кириллицей, тело Inter, реквизиты моноширинным. Проверить отображение ә ғ қ ң ө ұ ү һ і. Анимации: штамп scale 1.3→1 за 250 мс + поворот, маркер слева направо за 400 мс.

## 14. Тесты (`tests/test_cases.py`) — должны быть зелёными до любой работы над §13

Фикстуры: маленький registry и prices в `tests/fixtures/`.

1. DEMO-01 → как в §4.
2. Корпус найден, guarantee, предлагают ДДУ, иных признаков нет → matched / green.
3. Строится, confirmed_absent, платная бронь → matched / red, два доказательства (registry + text).
4. «Вторая башня, внесите бронь», ЖК и адреса нет → insufficient_data / insufficient_data, flags содержит early_booking, советы просят ЖК и адрес башни.
5. Название и полный адрес есть, совпадения нет, схемы нет → not_found / insufficient_data, unknown_object, совет просит реквизиты корпуса.
6. В карточке 3 000 000, в тексте это первый взнос, строится, permit → matched / green, price_kind = deposit, price_anomaly не считается.
7. Полная цена 15 000 000, 50 м², медиана 400 000, permit → green (ровно 75%); при 14 900 000 → yellow + price_anomaly.
8. Дом введён, назван другой застройщик → matched / yellow, flags ⊇ {completed, developer_mismatch}; без расхождения → not_applicable.
9. Отрицания: «мы не принимаем бронь», «бронь жасамаймыз» → нет early_booking.
10. Цитата чужих слов / предупреждение: «прокуратура предупреждает о предварительных договорах» → нет preliminary_contract.
11. Граница реестра: объявление в день valid_to → строка неактивна.
12. Пустой ключ LLM → `make predict` отрабатывает в режиме правил, validate проходит.

## 15. Порядок работы

1. Скелет: структура, pydantic-модели, CLI, Makefile, Dockerfile, schemas, фикстуры и тесты §14 (сначала красные).
2. registry + matching + engine + evidence + validate → тесты 1–8, 11 зелёные **без LLM**.
3. flags_rules ru+kk с отрицаниями → тесты 9–10.
4. price → тесты 6–7.
5. advice-шаблоны ru/kk.
6. flags_llm + кэш + откат → тест 12; замер 600 объявлений.
7. metrics + baseline.
8. xray (OCR + render) → бот → веб-страница покупателя → журнал + Excel → карта.
9. Этап 2 «Защита сделки» (§17), по порядку 17.1 → 17.6.

После каждого шага: `make test`, коммит с понятным сообщением. Не переходить к шагу 8, пока шаги 1–7 не зелёные. Не добавлять зависимости и фичи сверх этого файла без запроса.

## 16. README (генерировать по мере работы)

Что сделано; как запустить (Docker, переменные Makefile); источники данных и метод сбора; кто и как размечал, спорные случаи; модели, провайдер LLM, его условия по данным и лицензии; стоимость LLM на 1000 объявлений и время; метрики на val против baseline, отдельно kk/смешанные и real/synthetic; все задокументированные интерпретации (§6, §8, §9); ограничения с реальным примером ошибки; список всех сторонних компонентов и AI-инструментов.

## 17. Этап 2 «Защита сделки» — только после зелёного ядра

Позиционирование: «Защита сделки на всех этапах — от объявления до договора и после покупки». Покупатель: проверка объявления → проверка договора → наблюдение за домом. Госорган: радар вместо ручного мониторинга.

**Инварианты этапа 2 (нарушать нельзя):**

- `make predict`, формат `predictions_*.jsonl` и тесты §14 не меняются. Новые поля в выход предсказаний не добавлять. Всё новое живёт в боте, вебе, БД и отдельных CLI-командах.
- `make predict` не должен зависеть от OCR, БД, Telegram или сети (кроме опционального LLM).
- Правило доказательств действует везде: ни одного утверждения пользователю без цитаты, записи реестра или расчёта.
- Никаких юридических выводов вида «договор законный» или «застройщик честный». Только факты: тип документа, найденные и отсутствующие реквизиты, цитаты, записи реестра.
- Хранилище для этапа 2 — один файл SQLite `var/adal.db`, схема в `adal/db.py`, миграции простыми SQL-скриптами.

### 17.1 Ход проверки (trace)

- `pipeline.check(listing) -> (Prediction, Trace)`. `Trace` — упорядоченный список шагов `{kind, title_ru, title_kk, detail, evidence_ref}`, `kind ∈ {match, registry, text_flag, price, verdict}`. В `predictions.jsonl` trace не пишется.
- Шаги строятся только из уже посчитанных данных и evidence. Пример цепочки: «Нашёл ЖК …, корпус 2» → «Застройщик ТОО …, БИН …» → «Реестр на 27.11.2026: основание отсутствует (source_ref)» → «В тексте: „бронь за 500 000“» → вердикт.
- Веб: шаги появляются по одному (~350 мс), в конце анимация штампа. Бот: одно сообщение, которое редактируется по шагам (`edit_message_text`), затем картинка-рентген.

### 17.2 Паспорт дома

- Страница `/complex/{complex_id}`: текущий статус на сегодня; все строки реестра этого корпуса на линии времени (valid_from → valid_to) со ссылками source_ref и document_ref; все проверенные объявления по этому корпусу из БД; ссылка на страницу застройщика.
- Страница `/developer/{bin}`: все корпуса застройщика из реестра, объявления за 7 и 30 дней по уровням и флагам. Только данные юрлица (ТОО, БИН). Никаких данных физлиц.
- Ссылки на паспорт ведут из «Дела» и из журнала.

### 17.3 Закон за каждым флагом

- `adal/law.py`: словарь `flag -> {articles: [...], explanation_ru, explanation_kk, source_url}`.
- Бриф называет Закон РК от 07.04.2016 № 486-V «О долевом участии в жилищном строительстве», статьи 7, 8, 18. **Не выдумывай номера статей, пунктов и формулировки.** Создай структуру с полями `TODO: сверить с Әділет` — команда заполнит сама. Пока поле пустое, UI его не показывает.
- В «Деле» под каждым флагом: строка «Почему это важно» + ссылка на статью.

### 17.4 Проверка договора

- Вход: фото или PDF (несколько страниц). PDF → изображения (`pdf2image`, apt `poppler-utils`) → OCR `kaz+rus+eng`.
- `adal/contract.py` → `ContractCheck {contract_type, type_quote, developer_name, developer_bin, registry_complex_id, basis_refs_found, missing, quotes, questions_ru, questions_kk}`.
- `contract_type ∈ {equity_participation (ДДУ), preliminary_sale, booking, investment_or_share, sale (ДКП готового жилья), unknown}`. Определяется сначала правилами по заголовку и первым абзацам (ru + kk словари, по аналогии с §7), LLM — только как запасной слой с обязательной точной цитатой.
- Извлечь БИН (12 цифр), название застройщика, ссылки на основание: номер и дата разрешения на привлечение денег, упоминание гарантии Единого оператора. Сверить застройщика и основание с реестром на дату договора (дата из текста, иначе сегодня).
- Результат: тип договора + цитата, найденные и отсутствующие реквизиты, совпадение с реестром, 3–5 вопросов. Рендер — тот же рентген: маркер на цитатах, штамп с типом документа (не с оценкой законности).
- Тесты: 5 синтетических договоров (по одному на тип, ru и kk) в `tests/fixtures/contracts/`.

### 17.5 Подписка на дом

- В «Деле» и в боте кнопка «Следить за этим домом» → таблица `subscriptions(chat_id, complex_id, created_at)`.
- `adal registry-diff --old A.csv --new B.csv` → события `{complex_id, field, old, new, valid_from, source_ref}` по каждой изменившейся активной записи.
- `adal registry-apply --new B.csv`: сохраняет новую версию реестра в `data/registry_history/`, считает diff, кладёт события в таблицу `events`, бот рассылает подписчикам: «ЖК …, корпус …: основание изменилось на „разрешение“ с 03.12.2026. Источник: …».
- Для демо: `make demo-registry-update` применяет заранее подготовленную командой версию реестра `data/demo/registry_next.csv`. Реестр меняется **только** из CSV команды.

### 17.6 Радар для госоргана

- Интерфейс источника: `Source.fetch(since) -> Iterable[RawListing]`. Реализации:
  1. `ManualImport` — загрузка JSONL/CSV через веб.
  2. `TelegramChannels` — чтение **открытых** каналов из списка в конфиге через официальный Telegram API (Telethon), ключи в `.env`. Без обхода авторизации и ограничений, без закрытых чатов. Если ключей нет — источник выключен.
- При приёме объявления сразу анонимизируются (`<phone>`, `<name>`, `<url>`), в БД исходные контакты не попадают.
- `adal radar run` → новые объявления → pipeline → таблица `listings_checked` с датой приёма.
- Журнал: вкладка «Сегодня» (новые с последнего входа, красные сверху), вкладка «Застройщики» (сводка по БИН за неделю), всё остальное как в §13.
- Кнопка «Сформировать справку» по объявлению или по застройщику → PDF (WeasyPrint, HTML-шаблон в стиле «дела»): реквизиты, цитаты с маркером, записи реестра с source_ref и датами, дата формирования, пометка «Предварительная проверка, не является юридическим заключением».

### 17.7 Страницы веба (итог)

`/` проверка · `/case/{id}` дело (trace + рентген + вопросы + закон) · `/contract` проверка договора · `/complex/{complex_id}` паспорт дома · `/developer/{bin}` застройщик · `/journal` радар и журнал специалиста. Без регистрации, без лендинга, без чата.
