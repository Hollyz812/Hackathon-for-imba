"""Metrics from the brief (CLAUDE.md §12)."""
from __future__ import annotations

import json
import os
from typing import Optional

from .config import env
from .models import FLAG_ORDER, RISKS, Label

RISK_WEIGHTS = {"red": 2, "yellow": 1, "green": 1, "insufficient_data": 1, "not_applicable": 1}


def f1(tp: int, fp: int, fn: int) -> Optional[float]:
    d = 2 * tp + fp + fn
    return None if d == 0 else 2 * tp / d


def compute(preds: dict[str, dict], labels: list[Label]) -> dict:
    n = len(labels)
    res: dict = {"n": n}
    if n == 0:
        return res
    missing = [lb.listing_id for lb in labels if lb.listing_id not in preds]
    res["missing_predictions"] = len(missing)
    P = {lb.listing_id: preds.get(lb.listing_id, {}) for lb in labels}

    res["match_status_acc"] = sum(P[lb.listing_id].get("match_status") == lb.match_status for lb in labels) / n
    res["complex_id_acc"] = sum((P[lb.listing_id].get("complex_id") or None) == (lb.complex_id or None) for lb in labels) / n

    # red recall / FPR
    tp = sum(1 for lb in labels if lb.risk == "red" and P[lb.listing_id].get("risk") == "red")
    fn = sum(1 for lb in labels if lb.risk == "red" and P[lb.listing_id].get("risk") != "red")
    fp = sum(1 for lb in labels if lb.risk != "red" and P[lb.listing_id].get("risk") == "red")
    tn = sum(1 for lb in labels if lb.risk != "red" and P[lb.listing_id].get("risk") != "red")
    res["red_recall"] = tp / (tp + fn) if tp + fn else None
    res["red_fpr"] = fp / (fp + tn) if fp + tn else None

    # flags macro-F1 (flags with neither gold nor predicted positives are excluded from the mean)
    per_flag = {}
    for fl in FLAG_ORDER:
        tp = sum(1 for lb in labels if fl in lb.flags and fl in (P[lb.listing_id].get("flags") or []))
        fp = sum(1 for lb in labels if fl not in lb.flags and fl in (P[lb.listing_id].get("flags") or []))
        fn = sum(1 for lb in labels if fl in lb.flags and fl not in (P[lb.listing_id].get("flags") or []))
        per_flag[fl] = f1(tp, fp, fn)
    vals = [v for v in per_flag.values() if v is not None]
    res["flags_f1"] = per_flag
    res["flags_macro_f1"] = sum(vals) / len(vals) if vals else None

    # weighted risk F1 – undefined class F1 (no gold, no predicted) counted as 1.0
    per_risk = {}
    for r in RISKS:
        tp = sum(1 for lb in labels if lb.risk == r and P[lb.listing_id].get("risk") == r)
        fp = sum(1 for lb in labels if lb.risk != r and P[lb.listing_id].get("risk") == r)
        fn = sum(1 for lb in labels if lb.risk == r and P[lb.listing_id].get("risk") != r)
        per_risk[r] = f1(tp, fp, fn)
    res["risk_f1"] = per_risk
    res["risk_weighted_f1"] = sum(RISK_WEIGHTS[r] * (per_risk[r] if per_risk[r] is not None else 1.0)
                                  for r in RISKS) / 6
    return res


def subsets(labels: list[Label]) -> dict[str, list[Label]]:
    out: dict[str, list[Label]] = {"all": labels}
    kk = [lb for lb in labels if (lb.lang or "").lower() in ("kk", "kz", "mixed", "kk+ru", "ru+kk", "mix")]
    if kk:
        out["kk_or_mixed"] = kk
    for src in sorted({(lb.source or "").lower() for lb in labels if lb.source}):
        out[f"source={src}"] = [lb for lb in labels if (lb.source or "").lower() == src]
    return out


def cost_per_1000(stats: dict) -> Optional[float]:
    """USD per 1000 listings from token counts. Prices per 1M tokens from env (defaults: claude-opus-5-5)."""
    n = stats.get("n_listings") or 0
    if not n:
        return None
    pin = float(env("LLM_PRICE_IN_PER_1M") or 4.0)
    pout = float(env("LLM_PRICE_OUT_PER_1M") or 20.0)
    usd = stats.get("llm_input_tokens", 0) / 1e6 * pin + stats.get("llm_output_tokens", 0) / 1e6 * pout
    return usd / n * 1000


def run(pred_path: str, preds: dict[str, dict], labels: list[Label]) -> dict:
    out = {name: compute(preds, subset) for name, subset in subsets(labels).items()}
    stats_path = pred_path + ".stats.json"
    if os.path.exists(stats_path):
        with open(stats_path, encoding="utf-8") as f:
            st = json.load(f)
        st["usd_per_1000_listings"] = cost_per_1000(st)
        out["run"] = st
    return out


def fmt(v) -> str:
    if v is None:
        return "  n/a"
    if isinstance(v, float):
        return f"{v:5.3f}"
    return str(v)


def table(m: dict) -> str:
    rows = ["match_status_acc", "complex_id_acc", "red_recall", "red_fpr", "flags_macro_f1", "risk_weighted_f1", "n"]
    cols = [k for k in m if k != "run"]
    w = max(len(c) for c in cols) + 2
    lines = ["metric".ljust(20) + "".join(c.rjust(w) for c in cols)]
    for r in rows:
        lines.append(r.ljust(20) + "".join(fmt(m[c].get(r)).rjust(w) for c in cols))
    lines.append("")
    lines.append("per-flag F1 (all): " + ", ".join(f"{k}={fmt(v).strip()}" for k, v in m["all"].get("flags_f1", {}).items()))
    lines.append("per-risk F1 (all): " + ", ".join(f"{k}={fmt(v).strip()}" for k, v in m["all"].get("risk_f1", {}).items()))
    if "run" in m:
        st = m["run"]
        lines.append(f"run: {st.get('n_listings')} listings in {st.get('seconds', 0):.1f}s "
                     f"({st.get('seconds_per_listing', 0):.3f}s/listing), LLM calls={st.get('llm_calls')}, "
                     f"cache hits={st.get('llm_cache_hits')}, mode={st.get('mode')}, "
                     f"≈${fmt(st.get('usd_per_1000_listings')).strip()} per 1000 listings")
    return "\n".join(lines)
