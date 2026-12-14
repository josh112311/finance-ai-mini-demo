#!/usr/bin/env python3
"""gen_ledger.py — Option (B): generate the synthetic invoice ledger for Run 2.

Everything produced here is SYNTHETIC test data (fictional counterparties,
randomised amounts). Deterministic: seed = 20261116. No network, stdlib only.

Outputs:
  final-project/data/ledgers/ledger_v1.csv       (the ledger)
  final-project/data/ledgers/ledger_v1_spec.json (spec + seed + provenance)
"""
import csv
import hashlib
import json
import os
import random
from pathlib import Path

SEED = 20261116
BASE = Path(__file__).resolve().parent.parent          # final-project
LEDGER_DIR = BASE / "data" / "ledgers"
LEDGER_CSV = LEDGER_DIR / "ledger_v1.csv"
SPEC_JSON = LEDGER_DIR / "ledger_v1_spec.json"

# --- fixed structure: id, kind, currency, due_offset_days ---------------------
# Offsets span 3..90 (all 13 weekly buckets covered). Weeks 5 and 9 are the two
# "busy weeks": week 5 has AP-EUR-04/05/06 together, week 9 has AP-JPY-05/06
# plus AP-EUR-08 -> at least three payables due in the same week.
PLAN = [
    ("AR-USD-01", "AR", "USD", 4),
    ("AR-USD-02", "AR", "USD", 13),
    ("AR-USD-03", "AR", "USD", 16),
    ("AR-USD-04", "AR", "USD", 33),
    ("AR-USD-05", "AR", "USD", 45),
    ("AR-USD-06", "AR", "USD", 62),
    ("AR-USD-07", "AR", "USD", 71),
    ("AR-USD-08", "AR", "USD", 89),
    ("AR-EUR-01", "AR", "EUR", 8),
    ("AR-EUR-02", "AR", "EUR", 24),
    ("AR-EUR-03", "AR", "EUR", 55),
    ("AR-EUR-04", "AR", "EUR", 79),
    ("AP-EUR-01", "AP", "EUR", 5),
    ("AP-EUR-02", "AP", "EUR", 14),
    ("AP-EUR-03", "AP", "EUR", 27),
    ("AP-EUR-04", "AP", "EUR", 29),
    ("AP-EUR-05", "AP", "EUR", 31),
    ("AP-EUR-06", "AP", "EUR", 34),
    ("AP-EUR-07", "AP", "EUR", 37),
    ("AP-EUR-08", "AP", "EUR", 56),
    ("AP-EUR-09", "AP", "EUR", 67),
    ("AP-EUR-10", "AP", "EUR", 84),
    ("AP-JPY-01", "AP", "JPY", 11),
    ("AP-JPY-02", "AP", "JPY", 22),
    ("AP-JPY-03", "AP", "JPY", 40),
    ("AP-JPY-04", "AP", "JPY", 51),
    ("AP-JPY-05", "AP", "JPY", 58),
    ("AP-JPY-06", "AP", "JPY", 60),
    ("AP-JPY-07", "AP", "JPY", 76),
    ("AP-JPY-08", "AP", "JPY", 82),
]

# Amount sub-ranges in hundreds (final amounts are rounded to hundreds).
# Amounts are drawn uniformly from the full spec range for their currency,
# independent of due date. No liquidity shaping: deferrals, penalties and
# critical misses are allowed outcomes.
AMOUNT_RANGE_HUNDREDS = {
    ("AR", "USD"): (200, 900),       # 20,000 - 90,000
    ("AR", "EUR"): (150, 400),       # 15,000 - 40,000
    ("AP", "EUR"): (80, 350),        # 8,000 - 35,000
    ("AP", "JPY"): (15000, 60000),   # 1,500,000 - 6,000,000
}

CRITICAL_IDS = ["AP-EUR-04", "AP-EUR-08", "AP-JPY-06"]   # 2 EUR + 1 JPY, exactly
PENALTY_SET = [0.0, 0.06, 0.12, 0.18, 0.24]

COUNTERPARTIES = {
    ("AR", "USD"): ["Keystone Instruments Inc.", "Bluewave Trading LLC",
                    "Harborline Logistics Co.", "Northgate Apparel Ltd",
                    "Silverpeak Consumer Goods", "Crestline Home Products",
                    "Oakhill Distribution Inc.", "Brightpath Retail Group"],
    ("AR", "EUR"): ["Mueller & Sohne GmbH", "Atelier Fontaine SARL",
                    "Nordwind Elektronik AG", "Casa Verde Imports BV"],
    ("AP", "EUR"): ["Rossi Componenti S.p.A.", "De Vries Machinery B.V.",
                    "Lemaire Packaging SAS", "Bergstrom Industrier AB",
                    "Azzurri Logistics Srl", "Van der Meer Tooling BV",
                    "Schmidt Werkzeug GmbH", "Fontaine Freight SAS",
                    "Oliveira Parts Lda.", "Kowalski Steel Sp. z o.o."],
    ("AP", "JPY"): ["Tanaka Precision K.K.", "Yamashita Electronics Co.",
                    "Fujiwara Components Ltd", "Sakamoto Robotics K.K.",
                    "Ishikawa Auto Parts Co.", "Nakamura Circuit Works",
                    "Kobayashi Metals Ltd", "Sato Packaging K.K."],
}


def main():
    rng = random.Random(SEED)

    # Penalty rates: guarantee every value of the set appears, then shuffle.
    penalty_pool = PENALTY_SET + rng.choices(PENALTY_SET, k=len(PLAN) - len(PENALTY_SET))
    rng.shuffle(penalty_pool)

    rows = []
    for idx, (inv_id, kind, ccy, due) in enumerate(PLAN):
        lo, hi = AMOUNT_RANGE_HUNDREDS[(kind, ccy)]
        amount = rng.randint(lo, hi) * 100                      # rounded to hundreds
        cparty = rng.choice(COUNTERPARTIES[(kind, ccy)])
        critical = 1 if inv_id in CRITICAL_IDS else 0
        penalty = 0.0 if kind == "AR" else penalty_pool[idx]    # AR: penalty 0 always
        rows.append({
            "id": inv_id, "kind": kind, "currency": ccy, "amount": amount,
            "due_offset_days": due, "counterparty": cparty,
            "critical": critical, "late_penalty_annual": penalty,
        })

    rows.sort(key=lambda r: r["id"])                            # deterministic file order

    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    with open(LEDGER_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "kind", "currency", "amount",
                                          "due_offset_days", "counterparty",
                                          "critical", "late_penalty_annual"])
        w.writeheader()
        w.writerows(rows)

    sha = hashlib.sha256(LEDGER_CSV.read_bytes()).hexdigest()

    busy = {}
    for r in rows:
        if r["kind"] == "AP":
            wk = r["due_offset_days"] // 7 + 1
            busy.setdefault(wk, []).append(r["id"])
    busy_weeks = {str(k): v for k, v in sorted(busy.items()) if len(v) >= 3}

    spec = {
        "synthetic": True,
        "label": "Synthetic invoice ledger (Option B) for Run 2 — fictional counterparties",
        "seed": SEED,
        "generator_script": "scripts/gen_ledger.py",
        "generated_date": "2026-11-18",
        "filename": "ledger_v1.csv",
        "columns": ["id", "kind", "currency", "amount", "due_offset_days",
                    "counterparty", "critical", "late_penalty_annual"],
        "counts": {
            "AR_USD": sum(1 for r in rows if (r["kind"], r["currency"]) == ("AR", "USD")),
            "AR_EUR": sum(1 for r in rows if (r["kind"], r["currency"]) == ("AR", "EUR")),
            "AP_EUR": sum(1 for r in rows if (r["kind"], r["currency"]) == ("AP", "EUR")),
            "AP_JPY": sum(1 for r in rows if (r["kind"], r["currency"]) == ("AP", "JPY")),
            "total": len(rows),
        },
        "amount_ranges": {
            "AR_USD": "20,000-90,000 (drawn uniformly from the full spec range)",
            "AR_EUR": "15,000-40,000 (drawn uniformly from the full spec range)",
            "AP_EUR": "8,000-35,000 (drawn uniformly from the full spec range)",
            "AP_JPY": "1,500,000-6,000,000 (drawn uniformly from the full spec range)",
        },
        "amount_drawing": "amounts drawn uniformly from the spec ranges; no liquidity shaping",
        "rounding": "amounts rounded to hundreds",
        "due_offset_range_days": [min(r["due_offset_days"] for r in rows),
                                  max(r["due_offset_days"] for r in rows)],
        "busy_weeks_at_least_3_payables": busy_weeks,
        "critical_ids": CRITICAL_IDS,
        "penalty_rate_set": PENALTY_SET,
        "penalty_rule": "AR rows carry critical=0 and late_penalty_annual=0",
        "ledger_sha256": sha,
    }
    with open(SPEC_JSON, "w") as f:
        json.dump(spec, f, indent=2)
        f.write("\n")

    # --- console report -------------------------------------------------------
    print("Generated SYNTHETIC ledger ->", LEDGER_CSV)
    print("Spec + seed          ->", SPEC_JSON)
    print()
    with open(LEDGER_CSV, newline="") as f:
        print(f.read(), end="")

    print("--- Totals per currency ---")
    totals = {}
    for r in rows:
        k = (r["kind"], r["currency"])
        t = totals.setdefault(k, {"count": 0, "sum": 0})
        t["count"] += 1
        t["sum"] += r["amount"]
    for k in sorted(totals):
        t = totals[k]
        print(f"  {k[0]:2s} {k[1]:3s}  count={t['count']:2d}  sum={t['sum']:>12,.0f}")
    usd = totals[("AR", "USD")]["sum"]
    eur = totals[("AR", "EUR")]["sum"]
    print(f"  (reference EUR/USD ~0.96, JPY/USD ~157 -> EUR AR ~USD {eur/0.96:,.0f}, "
          f"total AR ~USD {usd + eur/0.96:,.0f})")
    print(f"  SHA-256 ledger_v1.csv: {sha}")


if __name__ == "__main__":
    main()