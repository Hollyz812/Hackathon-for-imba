"""CLI (CLAUDE.md §3): check, validate, metrics, baseline."""
from __future__ import annotations

import json
import sys
import time
from typing import Optional

import typer
from pydantic import ValidationError

from . import baseline as baseline_mod
from . import flags_llm, flags_rules, metrics as metrics_mod
from .evidence import check_prediction
from .io import read_jsonl, warn, write_jsonl
from .models import Label, Listing
from .pipeline import Context, safe_predict
from .price import load_prices
from .registry import load_registry

app = typer.Typer(add_completion=False, help="Adal Baspana — «Рентген сделки»")


def _load_listings(path: str) -> list[Listing]:
    out = []
    for i, raw in enumerate(read_jsonl(path), 1):
        try:
            out.append(Listing.model_validate(raw))
        except ValidationError as e:
            warn(f"{path}: record {i} skipped (invalid: {e.errors()[0].get('msg')})")
    return out


def _context(registry: Optional[str], prices: Optional[str]) -> Context:
    return Context(registry=load_registry(registry), prices=load_prices(prices))


@app.command()
def check(
    listings: str = typer.Option(..., help="listings jsonl"),
    registry: str = typer.Option("data/registry.csv"),
    prices: str = typer.Option("data/market_prices.csv"),
    out: str = typer.Option("predictions.jsonl"),
    no_llm: bool = typer.Option(False, "--no-llm", help="rules only"),
):
    """Run the pipeline. Never fails because of the LLM."""
    t0 = time.monotonic()
    try:
        items = _load_listings(listings)
    except OSError as e:
        warn(f"cannot read listings: {e}")
        raise typer.Exit(2)
    ctx = _context(registry, prices)

    # LLM pre-pass only for ambiguous texts
    need = {}
    for it in items:
        if flags_rules.needs_llm(it.text, flags_rules.detect(it.text, keep_rejected=True)):
            need[it.listing_id] = it.text
    cfg = flags_llm.LLMConfig.from_env()
    if no_llm:
        cfg.api_key = ""
    llm_hits, st = flags_llm.classify(need, cfg)
    ctx.llm_hits = llm_hits

    preds = [safe_predict(it, ctx).to_json_dict() for it in items]
    write_jsonl(out, preds)
    secs = time.monotonic() - t0
    used = sum(1 for v in llm_hits.values() if v is not None)
    stats = {
        "n_listings": len(items), "seconds": round(secs, 3),
        "seconds_per_listing": round(secs / max(1, len(items)), 4),
        "llm_candidates": len(need), "llm_answered": used, "llm_calls": st.calls,
        "llm_cache_hits": st.cache_hits, "llm_failures": st.failures,
        "llm_input_tokens": st.input_tokens, "llm_output_tokens": st.output_tokens,
        "llm_model": cfg.model if cfg.enabled else None,
        "mode": "rules+llm" if cfg.enabled or st.cache_hits else "rules_only",
    }
    with open(out + ".stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    counts: dict[str, int] = {}
    for p in preds:
        counts[p["risk"]] = counts.get(p["risk"], 0) + 1
    print(f"[adal] {len(preds)} predictions → {out} in {secs:.1f}s; mode={stats['mode']}; "
          f"llm candidates={len(need)} answered={used}; risks={counts}", file=sys.stderr)


@app.command()
def validate(listings: str = typer.Option(...), predictions: str = typer.Option(...)):
    """Exit 1 if any quote is not a substring, a code is unknown or a listing_id is missing."""
    src = {}
    order = []
    for raw in read_jsonl(listings):
        lid = raw.get("listing_id")
        if lid is None:
            continue
        lid = str(lid)
        order.append(lid)
        src[lid] = "" if raw.get("text") is None else str(raw.get("text"))
    preds = read_jsonl(predictions)
    errs: list[str] = []
    seen = set()
    for p in preds:
        lid = str(p.get("listing_id"))
        if lid in seen:
            errs.append(f"{lid}: duplicate prediction")
        seen.add(lid)
        if lid not in src:
            errs.append(f"{lid}: prediction for an unknown listing_id")
            continue
        errs.extend(check_prediction(p, src[lid]))
    for lid in order:
        if lid not in seen:
            errs.append(f"{lid}: missing prediction")
    if [str(p.get("listing_id")) for p in preds] != [l for l in order if l in seen]:
        errs.append("predictions are not in input order")
    if errs:
        for e in errs[:50]:
            print("INVALID:", e, file=sys.stderr)
        print(f"[adal] validate: {len(errs)} error(s)", file=sys.stderr)
        raise typer.Exit(1)
    print(f"[adal] validate: OK ({len(preds)} predictions)", file=sys.stderr)


@app.command()
def metrics(predictions: str = typer.Option(...), labels: str = typer.Option(...),
            out: Optional[str] = typer.Option(None, help="json path (default metrics_<name>.json)")):
    preds = {str(p.get("listing_id")): p for p in read_jsonl(predictions)}
    lbs = [Label.model_validate(r) for r in read_jsonl(labels)]
    m = metrics_mod.run(predictions, preds, lbs)
    print(metrics_mod.table(m))
    if out is None:
        stem = predictions.rsplit("/", 1)[-1].replace("predictions_", "").replace(".jsonl", "")
        out = f"metrics_{stem}.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    print(f"[adal] metrics → {out}", file=sys.stderr)


@app.command()
def baseline(listings: str = typer.Option(...), registry: str = typer.Option("data/registry.csv"),
             prices: str = typer.Option("data/market_prices.csv"), out: str = typer.Option("baseline.jsonl")):
    t0 = time.monotonic()
    items = _load_listings(listings)
    ctx = _context(registry, prices)
    preds = [baseline_mod.predict(it, ctx).to_json_dict() for it in items]
    write_jsonl(out, preds)
    secs = time.monotonic() - t0
    with open(out + ".stats.json", "w", encoding="utf-8") as f:
        json.dump({"n_listings": len(items), "seconds": round(secs, 3),
                   "seconds_per_listing": round(secs / max(1, len(items)), 4),
                   "llm_calls": 0, "llm_cache_hits": 0, "mode": "baseline"}, f)
    print(f"[adal] baseline: {len(preds)} predictions → {out}", file=sys.stderr)


@app.command("db-import")
def db_import(listings: str = typer.Option(...), predictions: str = typer.Option(...),
              registry: Optional[str] = typer.Option(None), db: Optional[str] = typer.Option(None),
              source: str = typer.Option("import")):
    """Store predictions + their listings (anonymized) in var/adal.db for the passport pages (§17.2)."""
    from .db import Store
    lst = {it.listing_id: it for it in _load_listings(listings)}
    reg = load_registry(registry) if registry else None
    store = Store(db)
    n = skipped = 0
    for p in read_jsonl(predictions):
        it = lst.get(str(p.get("listing_id")))
        if it is None:
            skipped += 1
            continue
        store.save_check(it.text, p, source=source, registry=reg, listing_date=it.date)
        n += 1
    if skipped:
        warn(f"db-import: {skipped} prediction(s) without a listing text skipped")
    print(f"[adal] db-import: {n} checks → {store.path}", file=sys.stderr)


@app.command("registry-diff")
def registry_diff(old: str = typer.Option(...), new: str = typer.Option(...)):
    """§17.5: events between two registry versions, one JSON per line on stdout."""
    from .registry_diff import diff
    for e in diff(load_registry(old), load_registry(new)):
        print(json.dumps(e, ensure_ascii=False))


@app.command("registry-apply")
def registry_apply(new: str = typer.Option(..., help="new registry CSV from the team"),
                   registry: str = typer.Option("data/registry.csv", help="working registry (replaced)"),
                   history: str = typer.Option("data/registry_history"),
                   db: Optional[str] = typer.Option(None)):
    """§17.5: archive both versions, store events for subscribers, replace the working registry."""
    import os
    from .db import Store, utcnow
    from .registry_diff import archive, diff, replace_file
    if not os.path.exists(new):
        warn(f"registry-apply: new registry not found: {new}")
        raise typer.Exit(2)
    new_reg = load_registry(new)
    if not new_reg.rows:
        warn(f"registry-apply: {new} has no rows – nothing applied")
        raise typer.Exit(2)
    now = utcnow()
    old_reg = load_registry(registry) if os.path.exists(registry) else load_registry(None)
    if os.path.exists(registry):
        archive(registry, history, now)
    version = archive(new, history, now)
    events = diff(old_reg, new_reg)
    labels = {cid: c.label for cid, c in {**old_reg.complexes, **new_reg.complexes}.items()}
    store = Store(db)
    store.add_events(events, version, labels, now)
    if os.path.abspath(new) != os.path.abspath(registry):
        replace_file(new, registry)
    subs = sum(len(store.subscribers(cid)) for cid in {e["complex_id"] for e in events})
    for e in events:
        print(json.dumps(e, ensure_ascii=False))
    print(f"[adal] registry-apply: {len(events)} event(s), version {version}, {subs} subscription(s) to notify; "
          f"working registry → {registry}", file=sys.stderr)


@app.command()
def schemas(out_dir: str = "schemas"):
    """Regenerate JSON Schemas from the pydantic models."""
    from .models import write_schemas
    write_schemas(out_dir)


# ---------------------------------------------------------------------------------------------- team data (§6)
def _read_rows(path: str) -> list[dict]:
    from .io import read_csv
    return read_csv(path) if path.lower().endswith(".csv") else read_jsonl(path)


@app.command()
def anonymize(input_: str = typer.Option(..., "--in", help="collected listings: JSONL or CSV"),
              out: Optional[str] = typer.Option(None, help="anonymized JSONL (omit with --check)"),
              check_only: bool = typer.Option(False, "--check", help="only report what still looks like a contact")):
    """Brief §6.2: phones / names / links → <phone> <name> <url>; only listing fields are kept.
    Exit 1 if something still looks like a contact – check those lines by hand."""
    import os
    from .datatools import anonymize_listings, check_listings
    if not os.path.exists(input_):
        warn(f"anonymize: file not found: {input_}")
        raise typer.Exit(2)
    rows = _read_rows(input_)
    if check_only:
        left = check_listings(rows)
    else:
        if not out:
            warn("anonymize: --out is required (or use --check)")
            raise typer.Exit(2)
        if os.path.abspath(out) == os.path.abspath(input_):
            warn("anonymize: --out must differ from --in (keep the raw file outside the repository)")
            raise typer.Exit(2)
        anon, st = anonymize_listings(rows)
        write_jsonl(out, anon)
        left = st["leftovers"]
        rep = ", ".join(f"{k} {v}" for k, v in st["replaced"].items())
        print(f"[adal] anonymize: {st['rows']} listings → {out}; replaced: {rep}"
              + (f"; dropped fields: {', '.join(st['dropped_fields'])}" if st["dropped_fields"] else ""),
              file=sys.stderr)
    for lid, field, frag in left:
        print(f"{lid}\t{field}\t{frag}")
    if left:
        warn(f"anonymize: {len(left)} fragment(s) still look like contacts (listed on stdout) – fix them by hand")
        raise typer.Exit(1)
    if check_only:
        print(f"[adal] anonymize --check: {len(rows)} listings, nothing that looks like a contact", file=sys.stderr)


@app.command()
def prices(listings: list[str] = typer.Option(..., help="team listings (JSONL/CSV); repeat for several files"),
           out: str = typer.Option("data/market_prices.csv"),
           month: Optional[list[str]] = typer.Option(None, help="YYYY-MM to compute (repeatable); default: every "
                                                               "month a listing was published"),
           min_obs: int = typer.Option(5, help="fewer observations in the 12-month window → no median"),
           include_synthetic: bool = typer.Option(False, "--include-synthetic")):
    """Brief §6.3: median ₸/m² by district_id and month from full-price listings of the 12 months before."""
    import csv
    import os
    import re as _re
    from .datatools import medians
    rows: list[dict] = []
    for p in listings:
        if not os.path.exists(p):
            warn(f"prices: file not found: {p}")
            raise typer.Exit(2)
        rows += _read_rows(p)
    bad = [m for m in (month or []) if not _re.fullmatch(r"\d{4}-\d{2}", m)]
    if bad:
        warn(f"prices: --month must be YYYY-MM: {bad}")
        raise typer.Exit(2)
    out_rows, st = medians(rows, month or None, min_obs, include_synthetic)
    d = os.path.dirname(os.path.abspath(out))
    os.makedirs(d, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["district_id", "month", "median_kzt_m2", "period", "n_obs", "method"])
        w.writeheader()
        w.writerows(out_rows)
    for dist, m, n in st["skipped_months"]:
        warn(f"prices: {dist} {m}: only {n} observation(s) < {min_obs} – no median")
    print(f"[adal] prices: {st['listings']} listings, used {st['used']} full prices (not full {st['not_full']}, "
          f"synthetic {st['synthetic']}, duplicates {st['duplicates']}, no price/area/district/date "
          f"{st['no_area_or_district_or_date']}) → {len(out_rows)} median row(s) → {out}", file=sys.stderr)


# ---------------------------------------------------------------------------------------------- §17.6 radar
radar_app = typer.Typer(add_completion=False, help="§17.6 radar: open Telegram channels / file import → journal")
app.add_typer(radar_app, name="radar")


@radar_app.command("run")
def radar_run(import_: Optional[str] = typer.Option(None, "--import", help="JSONL/CSV file of listings to take in"),
              registry: str = typer.Option("data/registry.csv"),
              prices: str = typer.Option("data/market_prices.csv"),
              db: Optional[str] = typer.Option(None),
              no_llm: bool = typer.Option(False, "--no-llm", help="rules only")):
    """New listings from the sources → anonymize → pipeline → listings_checked. Telegram is off without keys."""
    import os
    from . import radar
    from .db import Store
    store = Store(db)
    sources: list = []
    if import_:
        if not os.path.exists(import_):
            warn(f"radar: file not found: {import_}")
            raise typer.Exit(2)
        with open(import_, "rb") as f:
            sources.append(radar.ManualImport(f.read(), os.path.basename(import_)))
    tg, why = radar.TelegramChannels.from_env(store)
    if tg is not None:
        sources.append(tg)
    else:
        warn(f"radar: Telegram source is off – {why}")
    cfg = flags_llm.LLMConfig.from_env()
    if no_llm:
        cfg.api_key = ""
    for s in radar.run(sources, _context(registry, prices), store, llm_cfg=cfg):
        for e in s.get("errors") or []:
            warn(f"radar: {s['source']}: {e}")
        if "error" in s:
            continue
        print(f"[adal] radar {s['source']}: received {s['received']}, new {s['new']}, already taken "
              f"{s['duplicates']}, invalid {s['invalid']}; risks={s['risks']} → {store.path}", file=sys.stderr)


@radar_app.command("login")
def radar_login():
    """Create TELEGRAM_SESSION once (phone + code are typed by the operator; nothing is stored by this command)."""
    from .config import env
    api_id, api_hash = env("TELEGRAM_API_ID") or "", env("TELEGRAM_API_HASH") or ""
    if not api_id.strip().isdigit() or not api_hash.strip():
        warn("radar login: set TELEGRAM_API_ID and TELEGRAM_API_HASH in .env (https://my.telegram.org)")
        raise typer.Exit(2)
    try:
        from telethon.sessions import StringSession
        from telethon.sync import TelegramClient
    except ImportError:
        warn("radar login: telethon is not installed")
        raise typer.Exit(2)
    with TelegramClient(StringSession(), int(api_id), api_hash.strip()) as client:
        session = client.session.save()
    print("Add this line to .env (it is a secret: do not commit or share it):", file=sys.stderr)
    print(f"TELEGRAM_SESSION={session}")


if __name__ == "__main__":
    app()
