"""Team-data helpers (brief §6): `adal anonymize`, `adal prices`. Network-free."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import subprocess
import sys

from adal.anonymize import anonymize
from adal.datatools import anonymize_listings, check_listings, medians
from adal.price import load_prices

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = [{"listing_id": "K1", "source": "krisha", "date": "2026-11-20",
        "text": "ЖК Демо, 15 000 000 тг. Звоните +7 701 123 45 67, Айгуль; insta: aktau_flats",
        "price_kzt": 15000000, "area_m2": 50, "district_id": "34", "author": "Айгуль",
        "url": "https://krisha.kz/a/show/1"},
       {"listing_id": "K2", "text": "ТОО «Демо Строй», БИН 111111111111, тел 87011234567"}]


def _cli(*args):
    return subprocess.run([sys.executable, "-m", "adal.cli", *args], cwd=ROOT, capture_output=True, text=True)


def test_anonymize_listings_keeps_schema_fields_only():
    out, st = anonymize_listings(RAW)
    assert out[0]["text"] == "ЖК Демо, 15 000 000 тг. Звоните <phone>, <name>; insta: <url>"
    assert out[1]["text"] == "ТОО «Демо Строй», БИН 111111111111, тел <phone>"      # legal entity and BIN stay
    assert "author" not in out[0] and "url" not in out[0] and st["dropped_fields"] == ["author", "url"]
    assert st["replaced"] == {"<phone>": 2, "<name>": 1, "<url>": 1} and st["leftovers"] == []
    assert out[0]["price_kzt"] == 15000000 and out[0]["district_id"] == "34"


def test_profile_names_and_tenge():
    assert anonymize("инстаграм aktau.flats.")[0] == "инстаграм <url>."
    assert anonymize("Telegram — kv_aktau")[0] == "Telegram — <url>"
    assert anonymize("Цена 15 млн тг, подписывайтесь в Instagram!")[0] == "Цена 15 млн тг, подписывайтесь в Instagram!"


def test_check_finds_leftovers():
    left = check_listings([{"listing_id": "A", "text": "звоните 8 (701) 123-45-67 или mail@x.kz", "note": "wa.me/7701"}])
    assert [x[2] for x in left][:2] == ["8 (701) 123-45-67", "mail@x.kz"] and left[-1][1] == "note"
    assert check_listings([{"listing_id": "B", "text": "БИН 711111111111, 15 000 000 тг, <phone>"}]) == []


def test_cli_anonymize(tmp_path):
    raw, out = tmp_path / "raw.jsonl", tmp_path / "listings.jsonl"
    raw.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in RAW), encoding="utf-8")
    r = _cli("anonymize", "--in", str(raw), "--out", str(out))
    assert r.returncode == 0, r.stderr
    assert "701" not in out.read_text(encoding="utf-8") and "dropped fields: author, url" in r.stderr
    assert _cli("anonymize", "--in", str(out), "--check").returncode == 0
    assert _cli("anonymize", "--in", str(raw), "--check").returncode == 1
    assert _cli("anonymize", "--in", str(raw), "--out", str(raw)).returncode == 2


def _listing(i, ppm, month, **kw):
    return {"listing_id": f"P{i}", "source": "krisha", "date": f"{month}-10", "district_id": "34", "area_m2": 50,
            "price_kzt": ppm * 50, "text": f"Продам квартиру 50 м², цена {ppm * 50:,} тенге".replace(",", " "), **kw}


def test_medians_window_full_price_and_min_obs():
    rows = [_listing(i, p, f"2026-{3 + i:02d}") for i, p in enumerate([380_000, 390_000, 400_000, 410_000,
                                                                         420_000, 430_000])]
    rows += [_listing(10, 100_000, "2026-05", source="synthetic"),                       # invented price
             {**_listing(11, 60_000, "2026-06"), "text": "Первый взнос 3 000 000 тенге"},  # deposit, not full
             {**rows[0], "listing_id": "DUP"},                                           # same text again
             _listing(12, 999_000, "2026-11")]                                           # the month itself
    out, st = medians(rows, ["2026-11", "2026-05"])
    (row,) = out
    assert row == {"district_id": "34", "month": "2026-11", "median_kzt_m2": 405000.0, "period": "2025-11..2026-10",
                   "n_obs": 6, "method": row["method"]}
    assert (st["synthetic"], st["not_full"], st["duplicates"]) == (1, 1, 1)
    assert st["skipped_months"] == [("34", "2026-05", 2)]
    assert medians(rows, ["2026-11"], include_synthetic=True)[0][0]["n_obs"] == 7


def test_cli_prices_output_is_read_by_the_pipeline(tmp_path):
    rows = [_listing(i, p, f"2026-{3 + i:02d}") for i, p in enumerate([380_000, 390_000, 400_000, 410_000, 420_000])]
    f = tmp_path / "l.jsonl"
    f.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    out = tmp_path / "market_prices.csv"
    r = _cli("prices", "--listings", str(f), "--out", str(out), "--month", "2026-11")
    assert r.returncode == 0, r.stderr
    assert list(csv.DictReader(open(out, encoding="utf-8")))[0]["n_obs"] == "5"
    m = load_prices(str(out)).median("34", "2026-11")
    assert m is not None and m.median_kzt_m2 == 400000.0
    assert _cli("prices", "--listings", str(f), "--month", "2026-1").returncode == 2
