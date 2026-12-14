#!/usr/bin/env python3
"""audit.py — independent recomputation audit for Run 2 outputs.

Recomputes audit items (a)-(f) of spec section 7 from the saved files and the
frozen inputs only (case, ledger, rates). It never imports from or copies
simulate.py and never reads a PASS/FAIL written by another program.

Usage:
  audit.py --case CASE.json --rates RATES.csv --run RUN_FOLDER
           [--out OUT_FOLDER] [--expect-runs N]

  --run    folder holding journal.csv, weekly_balances.csv, summary.csv
  --rates  the rates file that produced that run (e.g. c1-r2/rates_constant.csv)
  --out    folder for AUDIT.json (default: RUN_FOLDER)
  --expect-runs N   fail if the number of runs differs from N (A7)

Writes AUDIT.json with pass/fail, number of items tested and the largest
difference per section. Exits 0 on pass, 1 on any failure. No absolute path
or user name is written to any output file.

Extra rules (A1-A7, in addition to spec section 7):
  A1. USD as a foreign currency: with base CNY, USD_per_USD = 1 (spec
      section 1). Never skip a currency because its rate is missing; a
      missing rate is a failure.
  A2. Receipts: the receipt rows must match the ledger after the scenario
      exactly: same ids, week and amount, one row each, none missing or
      extra. Receipts outside the horizon must have no row.
  A3. Penalties: exactly one penalty_accrual row for every deferral row
      (same invoice and week), and none without a deferral.
  A4. Funding gaps: replay each run's journal rows in order. For each
      deferral, missing = outstanding - currency balance at that moment
      (for base: outstanding - (balance - minimum buffer)), and funding gap
      = missing / r. Compare both with the row.
  A5. Every journal row: date and rate_date equal that week's decision day,
      and rate_used equals the mid rate of account on that day (1 for base).
  A6. Signs must match the spec's journal table. Use the saved signs; do not
      apply abs() to amounts.
  A7. --expect-runs N: fail if the number of runs differs from N, if a run
      is missing from any of the three files, or if summary.csv has a
      duplicate run_id.
"""
import argparse
import csv
import json
import math
import os
import sys
from datetime import datetime, timedelta

TOL = 1e-6  # audit tolerance


def die(msg):
    print("AUDIT ERROR:", msg)
    sys.exit(1)


def parse_date(s):
    return datetime.strptime(s.strip(), "%Y-%m-%d").date()


def load_case(path):
    with open(path, encoding="utf-8") as fh:
        case = json.load(fh)
    req = ["base_currency", "foreign_currencies", "window_start",
           "horizon_weeks", "opening_balances", "spread_per_side",
           "partial_payments", "late_penalty_rule", "ledger_file"]
    for k in req:
        if k not in case:
            die("case missing key '%s'" % k)
    base = case["base_currency"]
    if base == "USD":
        for k in ("fixed_fee_usd", "min_usd_buffer"):
            if k not in case:
                die("case missing key '%s'" % k)
        case["_fee"] = float(case["fixed_fee_usd"])
        case["_buffer"] = float(case["min_usd_buffer"])
    else:
        for k in ("fixed_fee_base", "min_base_buffer"):
            if k not in case:
                die("case missing key '%s'" % k)
        case["_fee"] = float(case["fixed_fee_base"])
        case["_buffer"] = float(case["min_base_buffer"])
    case["_ledger_path"] = os.path.join(
        os.path.dirname(os.path.abspath(path)), case["ledger_file"])
    return case


def load_rates(path):
    """Column names like 'EUR_per_USD'; key by currency code. USD_per_USD = 1
    and never appears as a column (A1)."""
    rates = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            d = parse_date(row["Date"])
            rates[d] = {}
            for k, v in row.items():
                if k == "Date":
                    continue
                ccy = k.strip().replace("_per_USD", "")
                rates[d][ccy] = float(v)
    return rates


def load_ledger(path):
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            rows.append(row)
    return rows


def scenario_adjust(rows, scenario):
    """Scenarios apply to receipts only (S0 none; S1 x0.85; S2 offset+30;
    S3 = S1 then S2). Payables keep their ledger amounts and offsets."""
    adj = []
    for row in rows:
        r = dict(row)
        amount = float(r["amount"])
        offset = int(r["due_offset_days"])
        if r["kind"] == "AR":
            if scenario in ("S1", "S3"):
                amount = amount * 0.85
            if scenario in ("S2", "S3"):
                offset = offset + 30
        r["_amount"] = amount
        r["_offset"] = offset
        adj.append(r)
    return adj


def parse_run_id(rid):
    parts = rid.split("-")
    if len(parts) != 3:
        return None
    policy, priority, scenario = parts
    if policy not in ("P1", "P2"):
        return None
    if priority not in ("FIFO", "CRIT"):
        return None
    if scenario not in ("S0", "S1", "S2", "S3"):
        return None
    return policy, priority, scenario


def cash_deltas(jr):
    """Signed cash deltas of a journal row per the spec table (A6). Returns a
    list of (currency, delta); [] for non-cash rows; None for unknown type."""
    et = jr["event_type"]
    amt = float(jr["amount"])
    if et == "receipt":
        return [(jr["account"], amt)]                       # +amount
    if et == "payment":
        return [(jr["account"], amt)]                       # -outstanding
    if et == "convert_sell":
        return [(jr["account"], amt),                       # -X
                (jr["counter_account"], float(jr["counter_amount"]))]  # +proceeds
    if et in ("convert_buy", "preconvert_buy"):
        return [(jr["account"], amt),                       # +X
                (jr["counter_account"], float(jr["counter_amount"]))]  # -cost
    if et == "fee":
        return [(jr["account"], amt)]                       # -f
    if et in ("deferral", "penalty_accrual"):
        return []                                           # not cash
    return None


CONVERT_TYPES = ("convert_sell", "convert_buy", "preconvert_buy")
PAYABLE_EVENTS = ("payment", "deferral")
SECTION_KEYS = ("a", "b", "c", "d", "e", "f", "a2", "a3", "a4")


class Section(object):
    def __init__(self, name):
        self.name = name
        self.items = 0          # items tested
        self.zero_ok = False    # legitimately zero items ("0 items")
        self.max_diff = 0.0
        self.failures = []

    def add(self, diff=0.0, n=1):
        self.items += n
        if diff is not None:
            self.max_diff = max(self.max_diff, abs(diff))

    def fail(self, msg, diff=None):
        self.failures.append(msg)
        if diff is not None:
            self.max_diff = max(self.max_diff, abs(diff))


def audit_folder(args):
    case = load_case(args.case)
    rates = load_rates(args.rates)
    ledger = load_ledger(case["_ledger_path"])
    base = case["base_currency"]
    foreign = list(case["foreign_currencies"])
    all_ccy = [base] + foreign
    H = int(case["horizon_weeks"])
    s = float(case["spread_per_side"])
    f = case["_fee"]
    buffer = case["_buffer"]
    opening = {c: float(case["opening_balances"].get(c, 0.0)) for c in all_ccy}

    jpath = os.path.join(args.run, "journal.csv")
    wpath = os.path.join(args.run, "weekly_balances.csv")
    spath = os.path.join(args.run, "summary.csv")
    for p, tag in ((jpath, "journal.csv"), (wpath, "weekly_balances.csv"),
                   (spath, "summary.csv")):
        if not os.path.isfile(p):
            die("missing file %s in run folder" % tag)

    journal = {}
    with open(jpath, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            journal.setdefault(row["run_id"], []).append(row)
    weekly = {}
    wheader = None
    with open(wpath, newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        wheader = rd.fieldnames
        for row in rd:
            weekly.setdefault(row["run_id"], []).append(row)
    summary = {}
    sheader = None
    summary_counts = {}
    with open(spath, newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        sheader = rd.fieldnames
        for row in rd:
            rid = row["run_id"]
            summary_counts[rid] = summary_counts.get(rid, 0) + 1
            summary[rid] = row

    run_ids = sorted(set(journal) | set(weekly) | set(summary))
    if not run_ids:
        die("no runs found: journal/weekly/summary are all empty")

    # ---- A7: global run-set integrity -------------------------------------
    any_fail = False
    all_failures = []
    dup = [rid for rid, n in summary_counts.items() if n > 1]
    if dup:
        any_fail = True
        all_failures.append("A7: summary.csv duplicate run_id(s): %s" % dup)
    for rid in run_ids:
        missing = [tag for tag, d in (("journal", journal), ("weekly", weekly),
                                      ("summary", summary)) if rid not in d]
        if missing:
            any_fail = True
            all_failures.append("A7: run %s missing from: %s" % (rid, missing))
    if args.expect_runs is not None and len(run_ids) != args.expect_runs:
        any_fail = True
        all_failures.append("A7: expected %d run(s), found %d: %s"
                            % (args.expect_runs, len(run_ids), run_ids))

    rdates = sorted(rates)
    wstart = parse_date(case["window_start"])

    def decision_day(k):
        target = wstart + timedelta(days=7 * (k - 1))
        for d in rdates:
            if d >= target:
                return d
        return None

    def rate_of(c, d):
        if c == "USD":
            return 1.0                     # USD_per_USD = 1 (A1)
        if d not in rates or c not in rates[d]:
            return None
        return rates[d][c]

    def mid(c, d):
        rc = rate_of(c, d)
        rb = rate_of(base, d)
        if rc is None or rb is None:
            return None
        return rc / rb

    exp_wcols = ["run_id", "week", "date"] + all_ccy + ["total_base"]
    sections_all = {}


    for run_id in run_ids:
        meta = parse_run_id(run_id)
        if meta is None:
            any_fail = True
            all_failures.append("run_id '%s' does not parse as "
                                "P1|P2-FIFO|CRIT-S0..S3" % run_id)
            continue
        policy, priority, scenario = meta
        rows = journal.get(run_id, [])
        if not rows:
            any_fail = True
            all_failures.append("run %s: journal has no rows" % run_id)
            continue
        secs = {k: Section(k) for k in SECTION_KEYS}
        adj_ledger = scenario_adjust(ledger, scenario)
        ap_inv = [r for r in adj_ledger if r["kind"] == "AP"]
        ar_rec = [r for r in adj_ledger if r["kind"] == "AR"]
        ap_by_id = {r["id"]: r for r in ap_inv}
        ar_by_id = {r["id"]: r for r in ar_rec}
        outside_horizon = sum(1 for r in ar_rec if r["_offset"] > 7 * H - 1)

        # ---------------- (a) weekly balances -------------------------------
        wrows = weekly.get(run_id, [])
        if list(wheader) != exp_wcols:
            secs["a"].fail("weekly_balances header %s != expected %s"
                           % (list(wheader), exp_wcols))
        byweek = {}
        for wr in wrows:
            wk = int(wr["week"])
            if wk in byweek:
                secs["a"].fail("weekly_balances: duplicate week %d" % wk)
            byweek[wk] = wr
        missing_weeks = [k for k in range(1, H + 1) if k not in byweek]
        extra_weeks = [k for k in byweek if not (1 <= k <= H)]
        if missing_weeks:
            secs["a"].fail("weekly_balances: missing week(s) %s" % missing_weeks)
        if extra_weeks:
            secs["a"].fail("weekly_balances: extra week(s) %s" % extra_weeks)

        cash = {}                      # (week, ccy) -> signed sum (A6)
        for jr in rows:
            wk = int(jr["week"])
            dels = cash_deltas(jr)
            if dels is None:
                secs["a"].fail("unknown event_type '%s'" % jr["event_type"])
                continue
            for cc, dd in dels:
                if cc not in all_ccy:
                    secs["a"].fail("row uses unknown currency '%s'" % cc)
                    continue
                cash[(wk, cc)] = cash.get((wk, cc), 0.0) + dd
        bal = {}
        cum = {c: opening[c] for c in all_ccy}
        for wk in range(1, H + 1):
            for c in all_ccy:
                cum[c] += cash.get((wk, c), 0.0)
                bal.setdefault(wk, {})[c] = cum[c]
            d = decision_day(wk)
            if d is None:
                secs["a"].fail("week %d: no decision day in rates file" % wk)
            if wk not in byweek:
                continue
            wr = byweek[wk]
            if wr.get("date") != (d.isoformat() if d else None):
                secs["a"].fail("week %d: date %s != decision day %s"
                               % (wk, wr.get("date"), d))
            for c in all_ccy:
                v = bal[wk][c]
                got = float(wr[c])
                secs["a"].add(abs(got - v))
                if abs(got - v) > TOL:
                    secs["a"].fail("week %d %s balance %.12g != recomputed %.12g"
                                   % (wk, c, got, v), abs(got - v))
            # total_base; a missing rate is a failure, never skipped (A1)
            parts, ok = [], True
            for c in all_ccy:
                m = mid(c, d)
                if m is None:
                    secs["a"].fail("week %d: missing mid rate for %s (A1)" % (wk, c))
                    ok = False
                else:
                    parts.append(bal[wk][c] / m)
            if ok:
                tb = math.fsum(parts)
                got_tb = float(wr["total_base"])
                secs["a"].add(abs(got_tb - tb))
                if abs(got_tb - tb) > TOL:
                    secs["a"].fail("week %d total_base %.12g != recomputed %.12g"
                                   % (wk, got_tb, tb), abs(got_tb - tb))
        if secs["a"].items == 0:
            secs["a"].zero_ok = True

        # ---------------- (b) conversions (signed, A6) ----------------------
        convert_rows = [jr for jr in rows if jr["event_type"] in CONVERT_TYPES]
        fee_rows = [jr for jr in rows if jr["event_type"] == "fee"]
        spread_paid = 0.0
        for jr in convert_rows:
            c = jr["account"]
            try:
                rd = parse_date(jr["rate_date"])
            except Exception:
                secs["b"].fail("convert %s: bad rate_date '%s'"
                               % (jr.get("invoice_id", ""), jr["rate_date"]))
                continue
            r = mid(c, rd)
            if r is None:
                secs["b"].fail("convert %s: no mid rate for %s at %s (A1)"
                               % (jr.get("invoice_id", ""), c, rd))
                continue
            amt = float(jr["amount"])
            if jr["event_type"] == "convert_sell":
                if amt >= 0:
                    secs["b"].fail("convert_sell amount %.12g must be negative (A6)"
                                   % amt)
                    continue
                X = -amt
                eb = X / r * (1.0 - s)
                got = float(jr["counter_amount"])
                secs["b"].add(abs(got - eb))
                if abs(got - eb) > TOL:
                    secs["b"].fail("sell %s: base leg %.12g != recomputed +%.12g (A6)"
                                   % (jr.get("invoice_id", ""), got, eb),
                                   abs(got - eb))
            else:
                if amt <= 0:
                    secs["b"].fail("buy amount %.12g must be positive (A6)" % amt)
                    continue
                X = amt
                eb = X / r * (1.0 + s)
                got = float(jr["counter_amount"])
                secs["b"].add(abs(got + eb))
                if abs(got + eb) > TOL:
                    secs["b"].fail("buy %s: base cost %.12g != recomputed -%.12g (A6)"
                                   % (jr.get("invoice_id", ""), got, eb),
                                   abs(got + eb))
            spread_paid += abs(eb - X / r)   # spread per ticket = |base leg - X/r|
        if len(convert_rows) == 0 and len(fee_rows) == 0:
            secs["b"].zero_ok = True
        if len(fee_rows) != len(convert_rows):
            secs["b"].fail("tickets=%d but fee rows=%d (one fee per ticket)"
                           % (len(convert_rows), len(fee_rows)))
        for fr in fee_rows:
            got = float(fr["amount"])
            secs["b"].add(abs(got + f))
            if abs(got + f) > TOL:
                secs["b"].fail("fee amount %.12g != -%.12g (A6)" % (got, f),
                               abs(got + f))

        # ---------------- (c) payments & penalties (signed, A6) --------------
        payment_rows = [jr for jr in rows if jr["event_type"] == "payment"]
        penalty_rows = [jr for jr in rows if jr["event_type"] == "penalty_accrual"]
        pen_by_inv = {}
        for pr in penalty_rows:
            inv = pr.get("invoice_id", "")
            pen_by_inv.setdefault(inv, []).append(pr)
        if len(penalty_rows) == 0 and len(payment_rows) == 0:
            secs["c"].zero_ok = True
        for pr in penalty_rows:
            inv = pr.get("invoice_id", "")
            ap = ap_by_id.get(inv)
            if ap is None:
                secs["c"].fail("penalty for unknown invoice '%s'" % inv)
                continue
            exp_pen = ap["_amount"] * float(ap["late_penalty_annual"]) * 7.0 / 365.0
            got_pen = float(pr["amount"])
            secs["c"].add(abs(got_pen - exp_pen))
            if abs(got_pen - exp_pen) > TOL:
                secs["c"].fail("invoice %s week %s penalty %.12g != +%.12g (A6)"
                               % (inv, pr["week"], got_pen, exp_pen),
                               abs(got_pen - exp_pen))
            try:
                prd = parse_date(pr["rate_date"])
            except Exception:
                prd = None
            r = mid(pr["account"], prd) if prd else None
            if pr.get("counter_amount", "").strip() != "":
                if r is None:
                    secs["c"].fail("penalty %s: missing mid rate for %s (A1)"
                                   % (inv, pr["account"]))
                    continue
                got_base = float(pr["counter_amount"])
                exp_base = exp_pen / r
                secs["c"].add(abs(got_base - exp_base))
                if abs(got_base - exp_base) > TOL:
                    secs["c"].fail("invoice %s penalty base %.12g != +%.12g (A6)"
                                   % (inv, got_base, exp_base),
                                   abs(got_base - exp_base))
        for pay in payment_rows:
            inv = pay.get("invoice_id", "")
            ap = ap_by_id.get(inv)
            if ap is None:
                secs["c"].fail("payment for unknown invoice '%s'" % inv)
                continue
            wk = int(pay["week"])
            accrued = math.fsum(float(p["amount"])
                                for p in pen_by_inv.get(inv, [])
                                if int(p["week"]) < wk)
            exp_out = ap["_amount"] + accrued
            got = float(pay["amount"])
            secs["c"].add(abs(got + exp_out))
            if abs(got + exp_out) > TOL:
                secs["c"].fail("payment %s week %d outstanding %.12g != -%.12g "
                               "(ledger + penalties) (A6)" % (inv, wk, got, exp_out),
                               abs(got + exp_out))

        # ---------------- (d) A5: date/rate_date == decision day -------------
        for jr in rows:
            wk = int(jr["week"])
            d = decision_day(wk)
            if d is None:
                secs["d"].fail("week %d: no decision day in rates file" % wk)
                continue
            got_date = jr.get("date", "").strip()
            if got_date != d.isoformat():
                secs["d"].fail("date %s != decision day %s (week %d) (A5)"
                               % (got_date, d, wk))
            rd = jr.get("rate_date", "").strip()
            if not rd:
                secs["d"].fail("row lacks rate_date (A5)")
                continue
            try:
                rdate = parse_date(rd)
            except Exception:
                secs["d"].fail("bad rate_date '%s' (A5)" % rd)
                continue
            if rdate != d:
                secs["d"].fail("rate_date %s != decision day %s (week %d) (A5)"
                               % (rd, d, wk))
            exp_rate = mid(jr["account"], d)
            if exp_rate is None:
                secs["d"].fail("row: missing mid rate for account %s (A1)" % jr["account"])
                continue
            got_rate = float(jr["rate_used"])
            secs["d"].add(abs(got_rate - exp_rate))
            if abs(got_rate - exp_rate) > TOL:
                secs["d"].fail("rate_used %.12g != mid %.12g for %s (A5)"
                               % (got_rate, exp_rate, jr["account"]),
                               abs(got_rate - exp_rate))

        # ---------------- (e) summary metrics from the journal ----------------
        defer_rows = [jr for jr in rows if jr["event_type"] == "deferral"]
        late_inv = sorted({jr.get("invoice_id", "") for jr in defer_rows})
        crit_late = [i for i in late_inv
                     if i in ap_by_id and ap_by_id[i]["critical"] == "1"]
        paid_inv = {jr.get("invoice_id", "") for jr in payment_rows}
        unpaid_inv = sorted(i for i in ap_by_id if i not in paid_inv)
        dH = decision_day(H)
        fees_paid = math.fsum(-float(fr["amount"]) for fr in fee_rows)  # signed
        penalties_base = math.fsum(float(p["counter_amount"]) for p in penalty_rows
                                   if p.get("counter_amount", "").strip() != "")
        ending = 0.0
        if dH is None:
            secs["e"].fail("week %d: no decision day in rates file (A1)" % H)
        else:
            parts, ok = [], True
            for c in all_ccy:
                m = mid(c, dH)
                if m is None:
                    secs["e"].fail("ending: missing mid rate for %s (A1)" % c)
                    ok = False
                else:
                    parts.append(bal[H][c] / m)
            if ok:
                ending = math.fsum(parts)
            for inv in unpaid_inv:
                ap = ap_by_id[inv]
                out = ap["_amount"] + math.fsum(
                    float(p["amount"]) for p in pen_by_inv.get(inv, []))
                r = mid(ap["currency"], dH)
                if r is None:
                    secs["e"].fail("ending: missing mid rate for %s (A1)"
                                   % ap["currency"])
                else:
                    ending -= out / r
        gap_by_wk = {}
        for dr in defer_rows:
            wk = int(dr["week"])
            c = dr["account"]
            gap_by_wk.setdefault(wk, {})
            gap_by_wk[wk][c] = gap_by_wk[wk].get(c, 0.0) + float(dr["counter_amount"])
        max_gap = {}
        max_gap_total = 0.0
        for wk, gc in gap_by_wk.items():
            tot = 0.0
            for c, v in gc.items():
                max_gap[c] = max(max_gap.get(c, 0.0), v)
                tot += v
            max_gap_total = max(max_gap_total, tot)
        idle, idle_ok = 0.0, True
        for wk in range(1, H + 1):
            d = decision_day(wk)
            if d is None:
                idle_ok = False
                continue
            for c in foreign:
                m = mid(c, d)
                if m is None:
                    secs["e"].fail("avg_idle: missing mid rate for %s (A1)" % c)
                    idle_ok = False
                else:
                    idle += bal[wk][c] / m
        avg_idle = (idle / H) if (idle_ok and H) else idle
        comp = {"ending_value": ending, "fees_paid": fees_paid,
                "spread_paid": spread_paid, "tickets": len(convert_rows),
                "penalties_accrued": penalties_base, "late_invoices": len(late_inv),
                "critical_misses": len(crit_late), "unpaid_invoices": len(unpaid_inv),
                "avg_idle_foreign": avg_idle, "outside_horizon": outside_horizon,
                "max_gap": max_gap, "max_gap_total": max_gap_total}
        srow = summary.get(run_id)
        if srow is None:
            secs["e"].fail("summary.csv missing row for run %s" % run_id)
        else:
            for k, exp in (("run_id", run_id), ("policy", policy),
                           ("priority", priority), ("scenario", scenario)):
                if srow.get(k) != exp:
                    secs["e"].fail("summary %s column mismatch: %s" % (k, srow.get(k)))
            base_pays = any(ap["currency"] == base for ap in ap_inv)
            need_gap = [c for c in foreign] + ([base] if base_pays else [])
            for c in need_gap:
                col = "max_gap_" + c
                if col not in sheader:
                    secs["e"].fail("summary.csv missing column %s" % col)
                    continue
                got = float(srow[col])
                exp = max_gap.get(c, 0.0)
                secs["e"].add(abs(got - exp))
                if abs(got - exp) > TOL:
                    secs["e"].fail("summary %s %.12g != recomputed %.12g"
                                   % (col, got, exp), abs(got - exp))
            if "max_gap_total" in sheader:
                got = float(srow["max_gap_total"])
                secs["e"].add(abs(got - max_gap_total))
                if abs(got - max_gap_total) > TOL:
                    secs["e"].fail("summary max_gap_total %.12g != %.12g"
                                   % (got, max_gap_total), abs(got - max_gap_total))
            for col, exp in (("ending_value", ending), ("fees_paid", fees_paid),
                             ("spread_paid", spread_paid), ("tickets", len(convert_rows)),
                             ("penalties_accrued", penalties_base),
                             ("late_invoices", len(late_inv)),
                             ("critical_misses", len(crit_late)),
                             ("unpaid_invoices", len(unpaid_inv)),
                             ("avg_idle_foreign", avg_idle),
                             ("outside_horizon", outside_horizon)):
                if col not in sheader:
                    secs["e"].fail("summary.csv missing column %s" % col)
                    continue
                got = float(srow[col])
                secs["e"].add(abs(got - exp))
                if abs(got - exp) > TOL:
                    secs["e"].fail("summary %s %.12g != recomputed %.12g"
                                   % (col, got, exp), abs(got - exp))
        if secs["e"].items == 0:
            secs["e"].zero_ok = True

        # ---------------- (f) one payment/deferral per week ------------------
        pay_week = {}
        defer_cnt = {}
        for jr in rows:
            if jr["event_type"] in PAYABLE_EVENTS:
                inv = jr.get("invoice_id", "")
                wk = int(jr["week"])
                if inv not in ap_by_id:
                    secs["f"].fail("payable row for unknown invoice '%s'" % inv)
                    continue
                if jr["event_type"] == "payment":
                    if inv in pay_week:
                        secs["f"].fail("invoice %s: more than one payment" % inv)
                    pay_week[inv] = wk
                else:
                    defer_cnt[(inv, wk)] = defer_cnt.get((inv, wk), 0) + 1
        for inv, ap in ap_by_id.items():
            due = ap["_offset"] // 7 + 1
            if due > H:
                secs["f"].fail("invoice %s due beyond horizon (week %d)"
                               % (inv, due))
                continue
            paid = pay_week.get(inv)
            if paid is not None and paid < due:
                secs["f"].fail("invoice %s paid before due week" % inv)
                continue
            for w in range(due, H + 1):
                cnt = defer_cnt.get((inv, w), 0) + (1 if paid == w else 0)
                expected = 1 if (paid is None or w <= paid) else 0
                secs["f"].add()
                if cnt != expected:
                    secs["f"].fail("invoice %s week %d: %d payment/deferral "
                                   "rows, expected %d" % (inv, w, cnt, expected))
            for w in range(1, due):
                if defer_cnt.get((inv, w), 0) > 0 or (paid == w):
                    secs["f"].fail("invoice %s: payable row before due week %d"
                                   % (inv, due))
        if secs["f"].items == 0:
            secs["f"].zero_ok = True

        # ---------------- A2: receipts match the ledger ----------------------
        receipt_rows = [jr for jr in rows if jr["event_type"] == "receipt"]
        rec_seen = {}
        for r in receipt_rows:
            key = (r.get("invoice_id", ""), int(r["week"]), float(r["amount"]))
            rec_seen[key] = rec_seen.get(key, 0) + 1
        inside = [ar for ar in ar_rec if ar["_offset"] <= 7 * H - 1]
        for ar in inside:
            wk = ar["_offset"] // 7 + 1
            key = (ar["id"], wk, ar["_amount"])
            secs["a2"].add()
            if rec_seen.get(key, 0) != 1:
                secs["a2"].fail("receipt %s week %d amount %.12g: got %d row(s), "
                                "expected exactly 1 (A2)"
                                % (ar["id"], wk, ar["_amount"],
                                   rec_seen.get(key, 0)))
        for r in receipt_rows:
            inv = r.get("invoice_id", "")
            if inv not in ar_by_id:
                secs["a2"].fail("receipt for unknown id '%s' (A2)" % inv)
            elif ar_by_id[inv]["_offset"] > 7 * H - 1:
                secs["a2"].fail("receipt %s outside the horizon must have no row (A2)"
                                % inv)
        if not inside:
            secs["a2"].zero_ok = True

        # ---------------- A3: penalty per deferral ---------------------------
        pen_cnt = {}
        for jr in rows:
            if jr["event_type"] == "deferral":
                key = (jr.get("invoice_id", ""), int(jr["week"]))
                defer_cnt[key] = defer_cnt.get(key, 0)
            elif jr["event_type"] == "penalty_accrual":
                key = (jr.get("invoice_id", ""), int(jr["week"]))
                pen_cnt[key] = pen_cnt.get(key, 0) + 1
        keys = sorted(set(defer_cnt) | set(pen_cnt))
        for key in keys:
            d = defer_cnt.get(key, 0)
            p = pen_cnt.get(key, 0)
            secs["a3"].add()
            if d == 0:
                secs["a3"].fail("penalty_accrual without deferral for %s week %d (A3)"
                                % key)
            elif p != d:
                secs["a3"].fail("invoice %s week %d: %d deferral(s), %d penalty "
                                "row(s); expected one penalty per deferral (A3)"
                                % (key[0], key[1], d, p))
        if not keys:
            secs["a3"].zero_ok = True

        # ---------------- A4: funding-gap replay -----------------------------
        running = {c: opening[c] for c in all_ccy}
        seen_pen = {}
        for jr in rows:
            et = jr["event_type"]
            if et == "deferral":
                inv = jr.get("invoice_id", "")
                ap = ap_by_id.get(inv)
                if ap is None:
                    secs["a4"].fail("deferral for unknown invoice '%s'" % inv)
                    continue
                c = jr["account"]
                try:
                    rd = parse_date(jr["rate_date"])
                except Exception:
                    secs["a4"].fail("deferral %s: bad rate_date" % inv)
                    continue
                r = mid(c, rd)
                if r is None:
                    secs["a4"].fail("deferral %s: missing mid rate for %s (A1)"
                                    % (inv, c))
                    continue
                outstanding = ap["_amount"] + math.fsum(seen_pen.get(inv, []))
                missing = (outstanding - (running[c] - buffer) if c == base
                           else outstanding - running[c])
                gap = missing / r
                got_m = float(jr["amount"])
                got_g = float(jr["counter_amount"])
                secs["a4"].add(abs(got_m - missing))
                if abs(got_m - missing) > TOL:
                    secs["a4"].fail("deferral %s week %s missing %.12g != "
                                    "replayed %.12g (A4)" % (inv, jr["week"],
                                                             got_m, missing),
                                    abs(got_m - missing))
                secs["a4"].add(abs(got_g - gap))
                if abs(got_g - gap) > TOL:
                    secs["a4"].fail("deferral %s week %s funding gap %.12g != "
                                    "replayed %.12g (A4)" % (inv, jr["week"],
                                                             got_g, gap),
                                    abs(got_g - gap))
            elif et == "penalty_accrual":
                seen_pen.setdefault(jr.get("invoice_id", ""),
                                    []).append(float(jr["amount"]))
            else:
                dels = cash_deltas(jr)
                if dels is None:
                    secs["a4"].fail("unknown event_type '%s'" % et)
                    continue
                for cc, dd in dels:
                    if cc in running:
                        running[cc] += dd
        if secs["a4"].items == 0:
            secs["a4"].zero_ok = True

        # ---------------- per-run wrap-up -------------------------------------
        for k in SECTION_KEYS:
            sec = secs[k]
            if sec.failures:
                any_fail = True
                all_failures.extend("run %s [%s] %s" % (run_id, k, m)
                                    for m in sec.failures)
            sections_all.setdefault(run_id, {})[k] = sec

    # ---------------- AUDIT.json ---------------------------------------------
    json_sections = {}
    for run_id, secs in sorted(sections_all.items()):
        json_sections[run_id] = {}
        for k in SECTION_KEYS:
            sec = secs[k]
            items = ("0 items" if sec.zero_ok and sec.items == 0 else sec.items)
            json_sections[run_id][k] = {
                "pass": not sec.failures,
                "items": items,
                "max_diff": sec.max_diff,
            }
    out_dir = args.out if args.out else args.run
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    result = {
        "audit": "audit.py",
        "run": os.path.basename(os.path.normpath(args.run)),
        "tolerance": TOL,
        "expect_runs": args.expect_runs,
        "pass": not any_fail,
        "sections": json_sections,
        "failures": all_failures,
    }
    with open(os.path.join(out_dir, "AUDIT.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)

    # ---------------- stdout summary ------------------------------------------
    print("AUDIT run folder: %s" % os.path.basename(os.path.normpath(args.run)))
    if args.expect_runs is not None:
        print("  expect-runs: %d" % args.expect_runs)
    for run_id in sorted(sections_all):
        for k in SECTION_KEYS:
            sec = sections_all[run_id][k]
            items = ("0 items" if sec.zero_ok and sec.items == 0
                     else "%d items" % sec.items)
            print("  [%s] %s: %s (%s, max diff %.3e)"
                  % (run_id, k, "PASS" if not sec.failures else "FAIL",
                     items, sec.max_diff))
    if any_fail:
        print("AUDIT FAIL: %d failure(s) - see AUDIT.json" % len(all_failures))
        for m in all_failures[:25]:
            print("  - %s" % m)
        sys.exit(1)
    print("AUDIT PASS")
    sys.exit(0)


def main():
    ap = argparse.ArgumentParser(description="Run 2 audit (a)-(f) + A1-A7")
    ap.add_argument("--case", required=True)
    ap.add_argument("--rates", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--expect-runs", type=int, default=None)
    args = ap.parse_args()
    audit_folder(args)


if __name__ == "__main__":
    main()






