PYTHON   ?= python
LISTINGS ?= data/listings_val.jsonl
REGISTRY ?= data/registry.csv
PRICES   ?= data/market_prices.csv
OUT      ?= predictions_val.jsonl
LABELS   ?= data/labels_val.jsonl
BASELINE_OUT ?= baseline_val.jsonl

.PHONY: predict test metrics baseline metrics-baseline schemas bot web db-import registry-apply demo-registry-update radar anonymize data-check prices

predict:   ; "$(PYTHON)" -m adal.cli check --listings "$(LISTINGS)" --registry "$(REGISTRY)" --prices "$(PRICES)" --out "$(OUT)" && "$(PYTHON)" -m adal.cli validate --listings "$(LISTINGS)" --predictions "$(OUT)"
test:      ; "$(PYTHON)" -m pytest -q
metrics:   ; "$(PYTHON)" -m adal.cli metrics --predictions "$(OUT)" --labels "$(LABELS)"
baseline:  ; "$(PYTHON)" -m adal.cli baseline --listings "$(LISTINGS)" --registry "$(REGISTRY)" --prices "$(PRICES)" --out "$(BASELINE_OUT)"
metrics-baseline: ; "$(PYTHON)" -m adal.cli metrics --predictions "$(BASELINE_OUT)" --labels "$(LABELS)"
db-import: ; "$(PYTHON)" -m adal.cli db-import --listings "$(LISTINGS)" --predictions "$(OUT)" --registry "$(REGISTRY)"
schemas:   ; "$(PYTHON)" -m adal.cli schemas
PORT     ?= 8000
bot:       ; ADAL_REGISTRY="$(REGISTRY)" ADAL_PRICES="$(PRICES)" "$(PYTHON)" -m bot.main
web:       ; ADAL_REGISTRY="$(REGISTRY)" ADAL_PRICES="$(PRICES)" "$(PYTHON)" -m uvicorn web.app:app --host 0.0.0.0 --port $(PORT)
# §17.5: the registry changes only from the team's CSV (NEW=...); web/bot reload it, the bot notifies subscribers
NEW      ?= data/demo/registry_next.csv
registry-apply: ; "$(PYTHON)" -m adal.cli registry-apply --new "$(NEW)" --registry "$(REGISTRY)"
demo-registry-update: ; "$(PYTHON)" -m adal.cli registry-apply --new data/demo/registry_next.csv --registry "$(REGISTRY)"
# §17.6 radar: open Telegram channels (RADAR_CHANNELS, Telethon session in .env) and/or a file (IMPORT=...)
IMPORT   ?=
radar:     ; "$(PYTHON)" -m adal.cli radar run --registry "$(REGISTRY)" --prices "$(PRICES)" $(if $(IMPORT),--import "$(IMPORT)")
# brief §6: team data. RAW = collected listings (keep the raw file outside the repository)
RAW      ?=
anonymize:  ; "$(PYTHON)" -m adal.cli anonymize --in "$(RAW)" --out "$(LISTINGS)"
data-check: ; "$(PYTHON)" -m adal.cli anonymize --in data/listings_train.jsonl --check && "$(PYTHON)" -m adal.cli anonymize --in data/listings_val.jsonl --check
prices:     ; "$(PYTHON)" -m adal.cli prices --listings data/listings_train.jsonl --listings data/listings_val.jsonl --out "$(PRICES)"
