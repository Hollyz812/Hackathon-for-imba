# Submission — Adal Baspana «Рентген сделки»

* Репозиторий: https://github.com/Hollyz812/Hackathon-for-imba (финальный коммит — TODO(команда) перед сдачей)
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
* Демо (бот/веб): TODO после шага 8.
