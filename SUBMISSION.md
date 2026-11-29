# Submission — Adal Baspana «Рентген сделки»

* Репозиторий: https://github.com/Hollyz812/Hackathon-for-imba (финальный коммит — TODO(команда) перед сдачей)
* Запуск у жюри:
  ```bash
  docker build -t adal .
  docker run --rm --env-file .env -v "$PWD":/app adal make predict LISTINGS=<listings.jsonl> REGISTRY=<registry.csv> PRICES=<market_prices.csv> OUT=<predictions.jsonl>
  ```
  Без `.env`/ключа LLM работает режим «только правила»; `validate` выполняется в конце `make predict`.
* Формат выхода: одна JSON-строка на каждый `listing_id`, порядок как во входе (`schemas/prediction.schema.json`).
* Метрики на val и сравнение с baseline: README → «Метрики на val» (TODO после прогона).
* Демо (бот/веб): TODO после шага 8.
