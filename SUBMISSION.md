# Submission — Adal Baspana «Рентген сделки»

* Репозиторий для сдачи: https://github.com/Alem-AI-Hackathon/hack-f0d7a7a8-beyond-the-limits (ветка `main`)
* Финальный коммит кода: [`e0f5283`](https://github.com/Alem-AI-Hackathon/hack-f0d7a7a8-beyond-the-limits/commit/e0f5283f050ca4aed039cb96658996963f64531c)
  (следующий за ним коммит меняет только этот файл)
* Рабочий репозиторий команды: https://github.com/Hollyz812/Hackathon-for-imba
* Запуск у жюри:
  ```bash
  docker build -t adal .
  docker run --rm -v "$PWD":/app adal make predict LISTINGS=<listings.jsonl> REGISTRY=<registry.csv> PRICES=<market_prices.csv> OUT=<predictions.jsonl>
  ```
  Файл `.env` не нужен: без ключа LLM работает режим «только правила» (ответы LLM для нашего val — из кэша
  `data/llm_cache/`); `validate` выполняется в конце `make predict`. Со своим ключом: `cp .env.example .env`,
  заполнить `LLM_API_KEY` и добавить `--env-file .env` в `docker run`.
* Формат выхода: одна JSON-строка на каждый `listing_id`, порядок как во входе (`schemas/prediction.schema.json`).
* Метрики на val и сравнение с baseline: README → «Метрики на val» (TODO после прогона).
* Демо (веб): `make web` → http://localhost:8000 — `/` проверка объявления, `/contract` проверка договора,
  `/journal` журнал специалиста (Excel, карта), `/complex/{id}` паспорт дома, `/developer/{bin}` застройщик, `/case/{id}` дело.
  Бот: `make bot` (нужен `TELEGRAM_BOT_TOKEN` в `.env`).
* Демо-видео (до 3 минут): https://youtu.be/MfgdO7SGGeI
* Презентация: TODO(команда) — ссылка или `docs/presentation.pdf`.
