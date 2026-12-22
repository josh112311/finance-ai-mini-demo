#!/usr/bin/env python3
"""Run 2 FX & liquidity stress tester (engine only).

Implements sections 2-7 of run2_spec.md: time grid, conversions, P1/P2
policies, payment queue and shortage rules, scenarios S0-S3, and the four
output files (journal.csv, weekly_balances.csv, summary.csv, summary.md).
Engine only: no checks, no expected values, no audit logic."""

import argparse
import csv
import json
import math
import os
import sys
from datetime import datetime, timedelta

EPS = 1e-6


def fail(msg):
    sys.exit("ERROR: " + msg)


def parse_date(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def load_rates(path):
    dates, by_date = [], {}
    with open(path, newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        if not rd.fieldnames or rd.fieldnames[0] != "Date":
            fail("rates file must have a Date column first")
        for row in rd:
            d = parse_date(row["Date"])
            by_date[d] = {k: float(v) for k, v in row.items() if k != "Date"}
            dates.append(d)
    dates.sort()
    return dates, by_date


def decision_days(dates, window_start, horizon):
    """Decision day of week k = first rates date on/after window_start + 7*(k-1).

    Holiday convention: if the week's first day has no quote (a weekend or a
    TARGET holiday such as Easter Monday), the next quoted day of the same week
    is used. A week with no quote at all is an error, so a later week's rate
    is never used silently.
    """
    out = []
    for k in range(1, horizon + 1):
        target = window_start + timedelta(days=7 * (k - 1))
        week_end = target + timedelta(days=6)
        chosen = next((x for x in dates if x >= target), None)
        if chosen is None or chosen > week_end:
            fail("no rate date in week %d (%s to %s); add the missing quotes "
                 "to the rates file" % (k, target, week_end))
        out.append(chosen)
    return out


class Rates:
    def __init__(self, by_date, base):
        self.by_date, self.base = by_date, base

    def mid(self, ccy, d):
        """Mid rate, units of ccy per 1 base. USD_per_USD = 1."""
        if ccy == self.base:
            return 1.0
        rec = self.by_date[d]
        if ccy == "USD":
            bkey = self.base + "_per_USD"
            if bkey not in rec:
                fail("no rate for base %s on %s" % (self.base, d))
            return 1.0 / rec[bkey]
        key = ccy + "_per_USD"
        if key not in rec:
            fail("no rate for %s on %s" % (ccy, d))
        if self.base == "USD":
            return rec[key]
        bkey = self.base + "_per_USD"
        if bkey not in rec:
            fail("no rate for base %s on %s" % (self.base, d))
        return rec[key] / rec[bkey]


REQUIRED_CASE = ["base_currency", "foreign_currencies", "window_start",
                 "horizon_weeks", "opening_balances", "spread_per_side",
                 "partial_payments", "late_penalty_rule", "ledger_file"]


def load_case(path):
    with open(path, encoding="utf-8") as fh:
        case = json.load(fh)
    for key in REQUIRED_CASE:
        if key not in case:
            fail("case missing required key: %s" % key)
    base = case["base_currency"]
    if base == "USD":
        for key in ("fixed_fee_usd", "min_usd_buffer"):
            if key not in case:
                fail("case missing required key: %s" % key)
        case["_fee"] = float(case["fixed_fee_usd"])
        case["_buffer"] = float(case["min_usd_buffer"])
    else:
        for key in ("fixed_fee_base", "min_base_buffer"):
            if key not in case:
                fail("case missing required key: %s" % key)
        case["_fee"] = float(case["fixed_fee_base"])
        case["_buffer"] = float(case["min_base_buffer"])
    case["_window_start"] = parse_date(case["window_start"])
    return case


def load_ledger(case, case_path):
    ledger_file = case["ledger_file"]
    cand = os.path.join(os.path.dirname(os.path.abspath(case_path)),
                        ledger_file)
    if not os.path.exists(cand):
        cand = ledger_file
    if not os.path.exists(cand):
        fail("ledger file not found: %s" % ledger_file)
    base = case["base_currency"]
    known = {base} | set(case["foreign_currencies"])
    max_offset = 7 * int(case["horizon_weeks"]) - 1
    rows, seen = [], set()
    with open(cand, newline="", encoding="utf-8") as fh:
        for rec in csv.DictReader(fh):
            iid = rec["id"]
            if iid in seen:
                fail("duplicate id: %s" % iid)
            seen.add(iid)
            kind = rec["kind"]
            if kind not in ("AR", "AP"):
                fail("unknown kind %r for id %s" % (kind, iid))
            ccy = rec["currency"]
            if ccy not in known:
                fail("unknown currency: %s" % ccy)
            amt = float(rec["amount"])
            if amt <= 0:
                fail("amount <= 0 for id %s" % iid)
            off = int(rec["due_offset_days"])
            if off < 0 or off > max_offset:
                fail("due_offset_days %d outside [0, %d] for id %s"
                     % (off, max_offset, iid))
            rows.append({"id": iid, "kind": rec["kind"], "currency": ccy,
                         "amount": amt, "offset": off,
                         "critical": int(rec.get("critical", 0) or 0),
                         "penalty": float(rec.get("late_penalty_annual", 0)
                                          or 0)})
    return rows


def apply_scenario(rows, scenario, horizon):
    """Scenarios affect receipts only (S1 x0.85, S2 offset+30, S3 both)."""
    max_offset = 7 * horizon - 1
    outside = []
    for r in rows:
        if r["kind"] != "AR":
            continue
        if scenario in ("S1", "S3"):
            r["amount"] *= 0.85
        if scenario in ("S2", "S3"):
            r["offset"] += 30
        if r["offset"] > max_offset:
            outside.append(r)
    return outside


def simulate(case, rows, rates, days, policy, priority, scenario, run_id,
             outside):
    base = case["base_currency"]
    foreign = list(case["foreign_currencies"])
    horizon = int(case["horizon_weeks"])
    spread = float(case["spread_per_side"])
    fee, buffer = case["_fee"], case["_buffer"]
    currencies = [base] + foreign
    max_offset = 7 * horizon - 1
    balances = {c: float(case["opening_balances"].get(c, 0.0))
                for c in currencies}
    invoices = [{"id": r["id"], "currency": r["currency"],
                 "original": r["amount"], "offset": r["offset"],
                 "critical": r["critical"], "penalty_rate": r["penalty"],
                 "accrued": 0.0, "paid": False, "deferred": False}
                for r in rows if r["kind"] == "AP"]
    for inv in invoices:
        inv["due_week"] = inv["offset"] // 7 + 1
    journal, weekly = [], []
    metrics = {"fee_items": [], "spread_items": [], "penalty_items": [],
               "idle_items": [], "tickets": 0, "late": 0,
               "critical_misses": 0, "unpaid": 0,
               "gap_by_week": [], "prebuys": []}

    def jr(week, d, ev, acct, amt, c_acct="", c_amt=None, inv_id="", note=""):
        journal.append({"run_id": run_id, "policy": policy,
                        "priority": priority, "scenario": scenario,
                        "week": week, "date": d.isoformat(),
                        "event_type": ev, "account": acct, "amount": amt,
                        "counter_account": c_acct,
                        "counter_amount": "" if c_amt is None else c_amt,
                        "rate_used": rates.mid(acct, d),
                        "rate_date": d.isoformat(),
                        "invoice_id": inv_id, "note": note})

    def defer_invoice(inv, k, d, rmid):
        penalty = inv["original"] * inv["penalty_rate"] * 7.0 / 365.0
        inv["accrued"] += penalty
        jr(k, d, "penalty_accrual", inv["currency"], penalty, base,
           penalty / rmid, inv_id=inv["id"])
        metrics["penalty_items"].append(penalty / rmid)
        if not inv["deferred"]:
            inv["deferred"] = True
            metrics["late"] += 1
            if inv["critical"]:
                metrics["critical_misses"] += 1

    for k in range(1, horizon + 1):
        d = days[k - 1]
        # (1) receipts
        for r in rows:
            if r["kind"] != "AR" or r["offset"] > max_offset:
                continue
            if r["offset"] // 7 + 1 != k:
                continue
            c, amt = r["currency"], r["amount"]
            balances[c] += amt
            jr(k, d, "receipt", c, amt, inv_id=r["id"])
            if policy == "P1" and c != base:
                rmid = rates.mid(c, d)
                proceeds = amt / rmid * (1.0 - spread)
                balances[c] -= amt
                balances[base] += proceeds
                jr(k, d, "convert_sell", c, -amt, base, proceeds,
                   inv_id=r["id"])
                jr(k, d, "fee", base, -fee)
                balances[base] -= fee
                metrics["spread_items"].append(abs(proceeds - amt / rmid))
                metrics["fee_items"].append(fee)
                metrics["tickets"] += 1
        # (2) payment queue
        queue = [inv for inv in invoices
                 if not inv["paid"]
                 and (inv["due_week"] == k or inv["deferred"])]
        if priority == "CRIT":
            queue.sort(key=lambda v: (-v["critical"], -v["penalty_rate"],
                                      v["offset"], v["currency"], v["id"]))
        else:
            queue.sort(key=lambda v: (v["offset"], v["currency"], v["id"]))
        week_gap = {c: 0.0 for c in currencies}
        for inv in queue:
            c = inv["currency"]
            outstanding = inv["original"] + inv["accrued"]
            if c == base:
                avail = balances[base] - buffer
                if outstanding <= avail + EPS:
                    balances[base] -= outstanding
                    jr(k, d, "payment", base, -outstanding, inv_id=inv["id"])
                    inv["paid"] = True
                else:
                    missing = max(outstanding - avail, 0.0)
                    week_gap[base] += missing
                    jr(k, d, "deferral", base, missing, base, missing,
                       inv_id=inv["id"])
                    defer_invoice(inv, k, d, 1.0)
            else:
                rmid = rates.mid(c, d)
                if balances[c] >= outstanding - EPS:
                    balances[c] -= outstanding
                    jr(k, d, "payment", c, -outstanding, inv_id=inv["id"])
                    inv["paid"] = True
                else:
                    missing = outstanding - balances[c]
                    cost = missing / rmid * (1.0 + spread)
                    if balances[base] - cost - fee >= buffer - EPS:
                        balances[base] -= cost
                        balances[c] += missing
                        jr(k, d, "convert_buy", c, missing, base, -cost,
                           inv_id=inv["id"])
                        jr(k, d, "fee", base, -fee)
                        balances[base] -= fee
                        metrics["spread_items"].append(abs(cost - missing / rmid))
                        metrics["fee_items"].append(fee)
                        metrics["tickets"] += 1
                        balances[c] -= outstanding
                        jr(k, d, "payment", c, -outstanding, inv_id=inv["id"])
                        inv["paid"] = True
                    else:
                        week_gap[c] += missing / rmid
                        jr(k, d, "deferral", c, missing, base, missing / rmid,
                           inv_id=inv["id"])
                        defer_invoice(inv, k, d, rmid)
        # (3) P2 pre-buying for next week
        if policy == "P2" and k < horizon:
            for c in sorted(foreign):
                need = 0.0
                for inv in invoices:
                    if inv["paid"] or inv["currency"] != c:
                        continue
                    if inv["due_week"] == k + 1:
                        need += inv["original"]
                    elif inv["deferred"]:
                        need += inv["original"] + inv["accrued"]
                need -= balances[c]
                if need <= EPS:
                    continue
                rmid = rates.mid(c, d)
                afford = (balances[base] - buffer - fee) * rmid / (1.0 + spread)
                if afford <= EPS:
                    metrics["prebuys"].append((k, c, need, 0.0, "zero"))
                    continue
                buy = min(need, afford)
                cost = buy / rmid * (1.0 + spread)
                balances[base] -= cost
                balances[c] += buy
                status, note = "full", ""
                if buy < need - EPS:
                    status = "partial"
                    note = "partial pre-buy: %s of %s" % (buy, need)
                metrics["prebuys"].append((k, c, need, buy, status))
                jr(k, d, "preconvert_buy", c, buy, base, -cost, note=note)
                jr(k, d, "fee", base, -fee)
                balances[base] -= fee
                metrics["spread_items"].append(abs(cost - buy / rmid))
                metrics["fee_items"].append(fee)
                metrics["tickets"] += 1
        # closing balances
        row = {"run_id": run_id, "week": k, "date": d.isoformat()}
        for c in currencies:
            row[c] = balances[c]
        row["total_base"] = math.fsum(balances[c] / rates.mid(c, d)
                                      for c in currencies)
        weekly.append(row)
        metrics["idle_items"].append(math.fsum(balances[c] / rates.mid(c, d)
                                               for c in foreign))
        metrics["gap_by_week"].append(week_gap)

    d_last = days[horizon - 1]
    unpaid = [inv for inv in invoices if not inv["paid"]]
    ending = math.fsum(balances[c] / rates.mid(c, d_last) for c in currencies)
    ending -= math.fsum((inv["original"] + inv["accrued"])
                        / rates.mid(inv["currency"], d_last)
                        for inv in unpaid)
    metrics["unpaid"] = len(unpaid)
    has_base_payables = any(r["kind"] == "AP" and r["currency"] == base
                            for r in rows)
    gap_currencies = ([base] if has_base_payables else []) + foreign
    max_gap = {}
    total_max = 0.0
    for wk in metrics["gap_by_week"]:
        tot = sum(wk.get(c, 0.0) for c in gap_currencies)
        if tot > total_max:
            total_max = tot
    for c in gap_currencies:
        max_gap[c] = max((wk.get(c, 0.0) for wk in metrics["gap_by_week"]),
                         default=0.0)
    fees_paid = math.fsum(metrics["fee_items"])
    spread_paid = math.fsum(metrics["spread_items"])
    penalties = math.fsum(metrics["penalty_items"])
    summary = {"run_id": run_id, "policy": policy, "priority": priority,
               "scenario": scenario, "ending_value": ending,
               "fees_paid": fees_paid, "spread_paid": spread_paid,
               "tickets": metrics["tickets"],
               "penalties_accrued": penalties,
               "late_invoices": metrics["late"],
               "critical_misses": metrics["critical_misses"],
               "unpaid_invoices": metrics["unpaid"]}
    for c in gap_currencies:
        summary["max_gap_" + c] = max_gap[c]
    summary["max_gap_total"] = total_max
    summary["avg_idle_foreign"] = math.fsum(metrics["idle_items"]) / horizon
    summary["outside_horizon"] = len(outside)
    return journal, weekly, summary, metrics["prebuys"]


def write_outputs(out, journal, weekly, summaries, notes):
    jcols = ["run_id", "policy", "priority", "scenario", "week", "date",
             "event_type", "account", "amount", "counter_account",
             "counter_amount", "rate_used", "rate_date", "invoice_id", "note"]
    with open(os.path.join(out, "journal.csv"), "w", newline="",
              encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=jcols)
        writer.writeheader()
        writer.writerows(journal)
    wcols = list(weekly[0].keys())
    with open(os.path.join(out, "weekly_balances.csv"), "w", newline="",
              encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=wcols)
        writer.writeheader()
        writer.writerows(weekly)
    scols = list(summaries[0].keys())
    with open(os.path.join(out, "summary.csv"), "w", newline="",
              encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=scols)
        writer.writeheader()
        writer.writerows(summaries)
    lines = ["# Run 2 summary", "",
             "Executed at: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "",
             "The ledger is synthetic; the exchange rates are real ECB "
             "reference rates.", "", "## Runs", "",
             "| " + " | ".join(scols) + " |",
             "|" + "---|" * len(scols)]
    for rec in summaries:
        lines.append("| " + " | ".join(str(rec[c]) for c in scols) + " |")
    lines += ["", "## Outside-horizon receipts", ""]
    if not any(n[1] for n in notes):
        lines.append("none")
    else:
        for run_id, outside, _ in notes:
            for r in outside:
                lines.append("%s: %s %s %s offset %d"
                             % (run_id, r["id"], r["currency"], r["amount"],
                                r["offset"]))
    lines += ["", "## Partial or zero pre-buys", ""]
    if not any(p[4] != "full" for _, _, pre in notes for p in pre):
        lines.append("none")
    else:
        for run_id, _, pre in notes:
            for p in pre:
                if p[4] == "full":
                    continue
                lines.append("%s week %d %s: need %s, bought %s (%s)"
                             % (run_id, p[0], p[1], p[2], p[3], p[4]))
    with open(os.path.join(out, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(
        description="Run 2 FX & liquidity stress tester (engine only)")
    parser.add_argument("--case", required=True)
    parser.add_argument("--rates", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--policy", choices=["P1", "P2"])
    parser.add_argument("--priority", choices=["FIFO", "CRIT"])
    parser.add_argument("--scenario", choices=["S0", "S1", "S2", "S3"])
    args = parser.parse_args()
    case = load_case(args.case)
    rows = load_ledger(case, args.case)
    dates, by_date = load_rates(args.rates)
    horizon = int(case["horizon_weeks"])
    days = decision_days(dates, case["_window_start"], horizon)
    rates = Rates(by_date, case["base_currency"])
    for name in ("journal.csv", "weekly_balances.csv", "summary.csv",
                 "summary.md"):
        if os.path.exists(os.path.join(args.out, name)):
            fail("output folder already holds " + name)
    os.makedirs(args.out, exist_ok=True)
    policies = ["P1", "P2"] if args.policy is None else [args.policy]
    priorities = (["FIFO", "CRIT"] if args.priority is None
                  else [args.priority])
    scenarios = (["S0", "S1", "S2", "S3"] if args.scenario is None
                 else [args.scenario])
    all_journal, all_weekly, summaries, notes = [], [], [], []
    for policy in policies:
        for priority in priorities:
            for scenario in scenarios:
                run_id = "%s-%s-%s" % (policy, priority, scenario)
                rows2 = [dict(r) for r in rows]
                outside = apply_scenario(rows2, scenario, horizon)
                journal, weekly, summary, prebuys = simulate(
                    case, rows2, rates, days, policy, priority, scenario,
                    run_id, outside)
                all_journal.extend(journal)
                all_weekly.extend(weekly)
                summaries.append(summary)
                notes.append((run_id, outside, prebuys))
    write_outputs(args.out, all_journal, all_weekly, summaries, notes)


if __name__ == "__main__":
    main()
