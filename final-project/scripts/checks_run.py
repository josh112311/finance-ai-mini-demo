#!/usr/bin/env python3
"""checks_run.py — Run 2 check runner.

Runs C1, C3, C7 and C8 by calling simulate.py and audit.py as subprocesses,
and saves inputs, results and compared hashes under checks/.

Usage:
  checks_run.py gate2    # gate-2 round 1 (kept for reference; checks/gate2
                         #   and checks/c7 are frozen and never overwritten)
  checks_run.py gate2_r2 # gate-2 round 2: audit c1-r2 (expect 2 runs) must
                         #   PASS; six single-change tampered copies must each
                         #   FAIL; C7 reruns into checks/c7-r2
  checks_run.py c1       # C1 mini-case, 2 runs, then audit --expect-runs 2
  checks_run.py c3       # C3 accounting identity (16 runs, 2 rate/fee versions)
  checks_run.py c7       # C7 bad-input refusal (4 altered ledger copies)
  checks_run.py c8       # C8 no look-ahead (k = 3, 7, 10)

Standard library only. simulate.py is read-only and is never opened here;
it is only invoked as a subprocess.
"""
import argparse
import csv
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
from datetime import datetime, timedelta

# Run the engine and audit with the same interpreter that runs this script,
# so the checks work on any computer (Python 3.9 or later).
PY = sys.executable
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = os.path.join(ROOT, "scripts", "simulate.py")
AUDIT = os.path.join(ROOT, "scripts", "audit.py")
CASE_V1 = os.path.join(ROOT, "data", "ledgers", "case_v1.json")
LEDGER_V1 = os.path.join(ROOT, "data", "ledgers", "ledger_v1.csv")
MINI_CASE = os.path.join(ROOT, "data", "ledgers", "mini_case.json")
MINI_LEDGER = os.path.join(ROOT, "data", "ledgers", "mini_case.csv")
RATES = os.path.join(ROOT, "data", "fx", "usd_cross_rates.csv")
CHECKS = os.path.join(ROOT, "outputs", "run2-2026-11-17", "checks")
# frozen SHA-256 of data/ledgers/ledger_v1.csv from spec section 1 (B3)
FROZEN_LEDGER_SHA = ("c5bb459b3b79d8adedff287da4d6b691"
                     "681a8bd2181705df8080e9b2ad7ea7e8")


def rel(p):
    """Relative path from ROOT for saved result files (no absolute paths,
    no user names in output files)."""
    return os.path.relpath(p, ROOT)


def run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def read_csv_rows(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [row for row in csv.DictReader(fh)]


def write_csv_rows(path, fieldnames, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    """SHA-256 of the raw file bytes (B3: never hash text)."""
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def ensure_new_dir(path):
    """Return path after creating it; refuse to reuse a populated folder."""
    if os.path.exists(path):
        if os.listdir(path):
            raise SystemExit("refusing to overwrite non-empty folder: %s" % rel(path))
    else:
        os.makedirs(path)
    return path


def constant_rates_file(path, start, weeks, eur=0.90, jpy=150.0):
    """Write a constant-rates CSV covering weeks 1..weeks from start."""
    lines = ["Date,EUR_per_USD,JPY_per_USD,GBP_per_USD,CNY_per_USD,HKD_per_USD"]
    d = datetime.strptime(start, "%Y-%m-%d").date()
    for k in range(weeks):
        dd = d + timedelta(days=7 * k)
        lines.append("%s,%s,%s,0.8,7.0,7.8" % (dd.isoformat(), eur, jpy))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def audit_c1():
    """Gate 2 test 1: audit.py must PASS on the saved C1 output (c1-r2)."""
    run_dir = os.path.join(CHECKS, "c1-r2")
    rates = os.path.join(run_dir, "rates_constant.csv")
    out = ensure_new_dir(os.path.join(CHECKS, "gate2"))
    cmd = [PY, "-B", AUDIT, "--case", MINI_CASE, "--rates", rates,
           "--run", run_dir, "--out", out]
    print("=== GATE2 test 1: audit saved C1 output (checks/c1-r2) ===")
    print("cmd: %s" % " ".join(cmd))
    res = run(cmd)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode != 0:
        print("GATE2 test 1: FAIL (audit.py exited %d)" % res.returncode)
        sys.exit(1)
    with open(os.path.join(out, "AUDIT.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    if not data.get("pass"):
        print("GATE2 test 1: FAIL (AUDIT.json pass=false)")
        sys.exit(1)
    print("GATE2 test 1: PASS (AUDIT.json written to %s)"
          % rel(os.path.join(out, "AUDIT.json")))
    return out


def audit_fail():
    """Gate 2 test 2: change one payment amount by 1.00 in a temp copy;
    audit.py must FAIL on the altered output."""
    src = os.path.join(CHECKS, "c1-r2")
    fail_dir = ensure_new_dir(os.path.join(CHECKS, "gate2", "failproof"))
    for name in ("journal.csv", "weekly_balances.csv", "summary.csv",
                 "summary.md", "rates_constant.csv"):
        shutil.copy2(os.path.join(src, name), os.path.join(fail_dir, name))
    # alter one payment amount by 1.00
    jpath = os.path.join(fail_dir, "journal.csv")
    rows = read_csv_rows(jpath)
    fieldnames = list(rows[0].keys())
    changed = 0
    for r in rows:
        if r["event_type"] == "payment" and changed == 0:
            r["amount"] = "%.17g" % (float(r["amount"]) - 1.00)
            changed += 1
    if changed != 1:
        raise SystemExit("fail proof: no payment row found to alter")
    write_csv_rows(jpath, fieldnames, rows)
    rates = os.path.join(fail_dir, "rates_constant.csv")
    cmd = [PY, "-B", AUDIT, "--case", MINI_CASE, "--rates", rates,
           "--run", fail_dir, "--out", fail_dir]
    print("=== GATE2 test 2: audit altered copy (one payment +1.00) ===")
    print("altered row: first payment amount -1.00 in %s"
          % rel(jpath))
    print("cmd: %s" % " ".join(cmd))
    res = run(cmd)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode == 0:
        print("GATE2 test 2: FAIL (audit.py accepted altered output)")
        sys.exit(1)
    with open(os.path.join(fail_dir, "AUDIT.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("pass"):
        print("GATE2 test 2: FAIL (AUDIT.json pass=true on altered output)")
        sys.exit(1)
    print("GATE2 test 2: PASS (audit.py correctly fails on altered output)")
    return fail_dir


def gate2():
    """Run the three gate-2 tests in sequence."""
    audit_c1()
    audit_fail()
    print("=== GATE2 test 3: C7 (bad input refused) ===")
    c7()
    print("GATE2: all three tests done; stopping here.")


def _audit_expect(run_dir, rates, out, expect):
    """Run audit.py on run_dir with --expect-runs; return (AUDIT.json, rc)."""
    cmd = [PY, "-B", AUDIT, "--case", MINI_CASE, "--rates", rates,
           "--run", run_dir, "--out", out, "--expect-runs", str(expect)]
    print("cmd: %s" % " ".join(cmd))
    res = run(cmd)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    with open(os.path.join(out, "AUDIT.json"), encoding="utf-8") as fh:
        return json.load(fh), res.returncode


def _copy_c1_output(src_dir, tdir):
    for name in ("journal.csv", "weekly_balances.csv", "summary.csv",
                 "summary.md", "rates_constant.csv"):
        shutil.copy2(os.path.join(src_dir, name), os.path.join(tdir, name))
    return os.path.join(tdir, "journal.csv")


def _drop_run_all(tdir, run_id):
    for fname in ("journal.csv", "weekly_balances.csv", "summary.csv"):
        p = os.path.join(tdir, fname)
        rows = read_csv_rows(p)
        fieldnames = list(rows[0].keys())
        rows = [r for r in rows if r["run_id"] != run_id]
        write_csv_rows(p, fieldnames, rows)


def _t_del_receipt(rows, fieldnames):
    for i, r in enumerate(rows):
        if r["event_type"] == "receipt":
            del rows[i]
            return


def _t_receipt_amt(rows, fieldnames):
    for r in rows:
        if r["event_type"] == "receipt":
            r["amount"] = "%.17g" % (float(r["amount"]) + 1.00)
            return


def _t_pay_sign(rows, fieldnames):
    for r in rows:
        if r["event_type"] == "payment":
            r["amount"] = "%.17g" % (-float(r["amount"]))
            return


def _t_rate_used(rows, fieldnames):
    for r in rows:
        if r["event_type"] in ("convert_sell", "convert_buy", "preconvert_buy"):
            r["rate_used"] = "%.17g" % (float(r["rate_used"]) + 0.01)
            return


def _t_rate_date(rows, fieldnames):
    for r in rows:
        if r.get("rate_date", "").strip():
            d = datetime.strptime(r["rate_date"], "%Y-%m-%d").date()
            r["rate_date"] = (d - timedelta(days=7)).isoformat()
            return


def gate2_r2():
    """Gate-2 round 2. (1) audit.py must PASS on the saved C1 output
    (checks/c1-r2) with --expect-runs 2; (2) six tampered copies of c1-r2,
    one change each, must each FAIL; (3) C7 reruns into checks/c7-r2.
    Results go to checks/gate2-r2/ and checks/c7-r2/; checks/gate2/ and
    checks/c7/ are left untouched."""
    base_dir = os.path.join(CHECKS, "c1-r2")
    rates = os.path.join(base_dir, "rates_constant.csv")
    out_r2 = ensure_new_dir(os.path.join(CHECKS, "gate2-r2"))
    print("=== GATE2-r2 test 1: audit saved C1 output (c1-r2), expect 2 runs ===")
    data, rc = _audit_expect(base_dir, rates, out_r2, 2)
    if rc != 0 or not data.get("pass"):
        print("GATE2-r2 test 1: FAIL (audit did not pass on c1-r2)")
        sys.exit(1)
    print("GATE2-r2 test 1: PASS (AUDIT.json in gate2-r2)")

    tampered = os.path.join(out_r2, "tampered")
    os.makedirs(tampered, exist_ok=True)
    specs = [
        ("del_receipt", _t_del_receipt),
        ("receipt_amt", _t_receipt_amt),
        ("pay_sign", _t_pay_sign),
        ("rate_used", _t_rate_used),
        ("rate_date", _t_rate_date),
    ]
    all_ok = True
    for name, fn in specs:
        tdir = os.path.join(tampered, name)
        os.makedirs(tdir, exist_ok=True)
        _copy_c1_output(base_dir, tdir)
        jpath = os.path.join(tdir, "journal.csv")
        rows = read_csv_rows(jpath)
        fieldnames = list(rows[0].keys())
        fn(rows, fieldnames)
        write_csv_rows(jpath, fieldnames, rows)
        print("=== GATE2-r2 tamper: %s (audit must FAIL) ===" % name)
        data, rc = _audit_expect(tdir, os.path.join(tdir, "rates_constant.csv"),
                                 tdir, 2)
        ok = (rc != 0 and not data.get("pass"))
        if not ok:
            all_ok = False
            print("GATE2-r2 tamper %s: FAIL (audit accepted the tamper)" % name)
        else:
            print("GATE2-r2 tamper %s: PASS (audit failed as required)" % name)
    # sixth tamper: remove one run from all three files
    tdir = os.path.join(tampered, "drop_run")
    os.makedirs(tdir, exist_ok=True)
    _copy_c1_output(base_dir, tdir)
    _drop_run_all(tdir, "P2-FIFO-S0")
    print("=== GATE2-r2 tamper: drop_run (audit must FAIL) ===")
    data, rc = _audit_expect(tdir, os.path.join(tdir, "rates_constant.csv"),
                             tdir, 2)
    ok = (rc != 0 and not data.get("pass"))
    if not ok:
        all_ok = False
        print("GATE2-r2 tamper drop_run: FAIL (audit accepted the tamper)")
    else:
        print("GATE2-r2 tamper drop_run: PASS (audit failed as required)")
    if not all_ok:
        sys.exit(1)

    print("=== GATE2-r2 test 3: C7 (bad input refused) -> checks/c7-r2 ===")
    c7(os.path.join(CHECKS, "c7-r2"))
    print("GATE2-r2: all tests done; stopping here.")


def _write_case_ledger(c7dir, variant, mutate):
    """Write an altered ledger + case into c7dir. Returns (case_path, out_dir)."""
    rows = read_csv_rows(LEDGER_V1)
    fieldnames = list(rows[0].keys())
    mutate(rows)
    ledger_path = os.path.join(c7dir, "ledger_%s.csv" % variant)
    write_csv_rows(ledger_path, fieldnames, rows)
    with open(CASE_V1, encoding="utf-8") as fh:
        case = json.load(fh)
    case["ledger_file"] = "ledger_%s.csv" % variant
    case_path = os.path.join(c7dir, "case_%s.json" % variant)
    with open(case_path, "w", encoding="utf-8") as fh:
        json.dump(case, fh, indent=2, sort_keys=True)
    return case_path, os.path.join(c7dir, "out_%s" % variant)


def c7(c7dir=None):
    """C7: four altered ledger copies must each give an error and create no
    files: unknown currency SGD; negative amount; duplicate id;
    due_offset_days = 95 (outside [0, 7*13-1]). The frozen ledger hash is
    checked against spec section 1 first (B3); wrong hash = stop."""
    if c7dir is None:
        c7dir = os.path.join(CHECKS, "c7")
    c7dir = ensure_new_dir(c7dir)
    base_sha = sha256_file(LEDGER_V1)
    if base_sha != FROZEN_LEDGER_SHA:
        print("C7: ledger_v1.csv sha256 %s differs from frozen spec hash %s"
              % (base_sha, FROZEN_LEDGER_SHA))
        sys.exit(1)
    variants = {
        "sgd":  lambda rs: rs[0].__setitem__("currency", "SGD"),
        "neg":  lambda rs: rs[0].__setitem__("amount", "-1000.0"),
        "dup":  lambda rs: rs.append(dict(rs[0])),
        "off":  lambda rs: rs[0].__setitem__("due_offset_days", "95"),
    }
    all_pass = True
    for variant, mutate in variants.items():
        case_path, out_dir = _write_case_ledger(c7dir, variant, mutate)
        altered_sha = sha256_file(os.path.join(c7dir, "ledger_%s.csv" % variant))
        cmd = [PY, "-B", SIM, "--case", case_path, "--rates", RATES,
               "--out", out_dir]
        print("--- C7 variant: %s ---" % variant)
        print("cmd: %s" % " ".join(cmd))
        res = run(cmd)
        sys.stdout.write(res.stdout)
        sys.stderr.write(res.stderr)
        files_created = []
        if os.path.isdir(out_dir):
            files_created = sorted(os.listdir(out_dir))
        ok_err = res.returncode != 0
        ok_nofiles = not files_created
        status = "PASS" if (ok_err and ok_nofiles) else "FAIL"
        if status == "FAIL":
            all_pass = False
        # save inputs + result (relative paths only, no absolute paths)
        lines = [
            "C7 variant: %s" % variant,
            "ledger input sha256: %s" % base_sha,
            "altered ledger sha256: %s" % altered_sha,
            "expected: error and no files created",
            "returncode: %d" % res.returncode,
            "files created: %s" % (files_created or "none"),
            "status: %s" % status,
            "stdout:",
            res.stdout.rstrip(),
            "stderr:",
            res.stderr.rstrip(),
            "",
        ]
        with open(os.path.join(c7dir, "result_%s.txt" % variant),
                  "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        print("C7 %s: error=%s no_files=%s (saved result_%s.txt)"
              % (variant, ok_err, ok_nofiles, variant))
    print("C7 overall: %s" % ("PASS" if all_pass else "FAIL"))
    if not all_pass:
        sys.exit(1)


def _load_summary(path):
    rows = read_csv_rows(path)
    return {r["run_id"]: r for r in rows}


def _load_journal(path):
    rows = read_csv_rows(path)
    by_run = {}
    for r in rows:
        by_run.setdefault(r["run_id"], []).append(r)
    return by_run


def c3():
    """C3, accounting identity, constant rates (EUR 0.90, JPY 150), all 16
    runs, tolerance 1e-9. Two versions: spread=fee=0 and the real ones.
    This is written but NOT run during gate 2 (uses the main case)."""
    c3dir = ensure_new_dir(os.path.join(CHECKS, "c3"))
    # B1: the case copies reference ledger_file "ledger_v1.csv"; the ledger
    # must sit next to them, copied unchanged.
    shutil.copy2(LEDGER_V1, os.path.join(c3dir, "ledger_v1.csv"))
    rates_path = os.path.join(c3dir, "rates_constant.csv")
    constant_rates_file(rates_path, "2025-01-06", 13)
    with open(CASE_V1, encoding="utf-8") as fh:
        case_real = json.load(fh)
    case_zero = json.loads(json.dumps(case_real))
    case_zero["spread_per_side"] = 0.0
    case_zero["fixed_fee_usd"] = 0.0
    case_zero_path = os.path.join(c3dir, "case_zero.json")
    with open(case_zero_path, "w", encoding="utf-8") as fh:
        json.dump(case_zero, fh, indent=2, sort_keys=True)
    case_real_path = os.path.join(c3dir, "case_real.json")
    with open(case_real_path, "w", encoding="utf-8") as fh:
        json.dump(case_real, fh, indent=2, sort_keys=True)

    out_zero = os.path.join(c3dir, "out_zero")
    out_real = os.path.join(c3dir, "out_real")
    for out, case in ((out_zero, case_zero_path), (out_real, case_real_path)):
        if os.path.exists(out) and os.listdir(out):
            raise SystemExit("refusing to overwrite %s" % rel(out))
        os.makedirs(out, exist_ok=True)
        res = run([PY, "-B", SIM, "--case", case, "--rates", rates_path,
                   "--out", out])
        sys.stdout.write(res.stdout)
        sys.stderr.write(res.stderr)
        if res.returncode != 0:
            raise SystemExit("C3: simulate failed for %s" % rel(out))

    # constant mid rates (base USD): X per base = X_per_USD / 1
    rates_c = {"EUR": 0.90, "JPY": 150.0, "USD": 1.0}
    opening = case_real["opening_balances"]
    opening_value = sum(opening[c] / rates_c.get(c, 1.0)
                        for c in opening if c in rates_c)
    payables_value = 0.0
    for r in read_csv_rows(LEDGER_V1):
        if r["kind"] == "AP":
            payables_value += float(r["amount"]) / rates_c.get(r["currency"], 1.0)

    def identity(run_id, version):
        # B2: version is the name ("zero"/"real"); index by it.
        s = summaries[version][run_id]
        jr = journal_by_run[version][run_id]
        receipts = sum(float(r["amount"]) / rates_c.get(r["account"], 1.0)
                       for r in jr if r["event_type"] == "receipt")
        ending = float(s["ending_value"])
        penalties = float(s["penalties_accrued"])
        spread = float(s["spread_paid"])
        fees = float(s["fees_paid"])
        lhs = ending + penalties + spread + fees
        rhs = opening_value + receipts - payables_value
        return (ending, penalties, spread, fees, opening_value,
                receipts, payables_value, lhs - rhs)

    tol = 1e-9
    version_tag = {"zero": out_zero, "real": out_real}
    journal_by_run = {k: _load_journal(os.path.join(v, "journal.csv"))
                      for k, v in version_tag.items()}
    summaries = {k: _load_summary(os.path.join(v, "summary.csv"))
                 for k, v in version_tag.items()}
    print("C3 identity per run (ending + penalties + spread + fees = "
          "opening + receipts - payables):")
    ok = True
    for version in ("zero", "real"):
        print("--- version: %s (spread=%.4f fee=%.1f) ---"
              % (version, case_zero["spread_per_side"] if version == "zero"
                 else case_real["spread_per_side"],
                 case_zero["fixed_fee_usd"] if version == "zero"
                 else case_real["fixed_fee_usd"]))
        for run_id in sorted(summaries[version]):
            ending, penalties, spread, fees, ov, rec, pay, diff = identity(
                run_id, version)
            print("  %s ending=%.12g penalties=%.12g spread=%.12g fees=%.12g "
                  "opening=%.12g receipts=%.12g payables=%.12g | diff=%.3e"
                  % (run_id, ending, penalties, spread, fees, ov, rec, pay, diff))
            if abs(diff) > tol:
                ok = False
    # (i) / (ii) policy comparisons per (priority, scenario)
    def pair(key):
        return summaries["zero"][key], summaries["real"][key]
    pri_scen = sorted({tuple(r["run_id"].split("-")[1:])
                       for r in summaries["real"].values()})
    for ps in pri_scen:
        p1 = "P1-%s-%s" % ps
        p2 = "P2-%s-%s" % ps
        z1, z2 = pair(p1)[0], pair(p2)[0]
        r1, r2 = pair(p1)[1], pair(p2)[1]
        d_end_z = float(z2["ending_value"]) - float(z1["ending_value"])
        d_pen_z = float(z2["penalties_accrued"]) - float(z1["penalties_accrued"])
        ok_i = abs(d_end_z + d_pen_z) <= tol
        ok = ok and ok_i
        print("(i)  %s-%s: P2-P1 ending=%.12g  -(P2-P1 penalties)=%.12g  "
              "match=%s" % (ps[0], ps[1], d_end_z, -d_pen_z, ok_i))
        d_end_r = float(r2["ending_value"]) - float(r1["ending_value"])
        d_spread = float(r1["spread_paid"]) - float(r2["spread_paid"])
        d_fees = float(r1["fees_paid"]) - float(r2["fees_paid"])
        d_pen_r = float(r2["penalties_accrued"]) - float(r1["penalties_accrued"])
        rhs = d_spread + d_fees - d_pen_r
        ok_ii = abs(d_end_r - rhs) <= tol
        ok = ok and ok_ii
        print("(ii) %s-%s: P2-P1 ending=%.12g  (P1-P2 spread)+(P1-P2 fees)"
              "-(P2-P1 penalties)=%.12g  match=%s"
              % (ps[0], ps[1], d_end_r, rhs, ok_ii))
    print("C3 overall: %s" % ("PASS" if ok else "FAIL"))
    if not ok:
        sys.exit(1)


def _journal_hashes(path):
    """Return (hash_rows_week_le_k, hash_rows_week_gt_k) grouped by week from
    a journal.csv, for a given k. Rows hashed in file order as canonical
    '|'-joined lines (header order preserved)."""
    rows = read_csv_rows(path)
    fieldnames = list(rows[0].keys())
    lines = {}
    for r in rows:
        wk = int(r["week"])
        lines.setdefault(wk, []).append(
            "|".join(r[f] for f in fieldnames))
    return lines


def _hash_group(lines, predicate):
    parts = [ln for wk in sorted(lines) for ln in lines[wk]
             if predicate(wk)]
    return sha256_hex("\n".join(parts))


def c8():
    """C8, no look-ahead: for k in {3, 7, 10} multiply rates dated after week
    k's decision day by random factors in [0.8, 1.2] (seed 7), rerun all 16,
    and compare SHA-256 of journal rows with week <= k (must be identical)
    and of rows after week k (must differ). Written but NOT run during gate 2."""
    c8dir = ensure_new_dir(os.path.join(CHECKS, "c8"))
    with open(CASE_V1, encoding="utf-8") as fh:
        case = json.load(fh)
    wstart = datetime.strptime(case["window_start"], "%Y-%m-%d").date()
    # baseline run on the original rates (needed as the 'original' journal)
    out_base = os.path.join(c8dir, "base")
    os.makedirs(out_base, exist_ok=True)
    res = run([PY, "-B", SIM, "--case", CASE_V1, "--rates", RATES,
               "--out", out_base])
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode != 0:
        raise SystemExit("C8: baseline simulate failed")
    base_lines = _journal_hashes(os.path.join(out_base, "journal.csv"))

    rdates = []
    with open(RATES, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            rdates.append(row)
    header = list(rdates[0].keys())

    ok = True
    for k in (3, 7, 10):
        kdir = ensure_new_dir(os.path.join(c8dir, "k%d" % k))
        target = wstart + timedelta(days=7 * (k - 1))
        decision = min(d for d in
                       (datetime.strptime(r["Date"], "%Y-%m-%d").date()
                        for r in rdates) if d >= target)
        rng = random.Random(7)
        altered = []
        for r in rdates:
            nr = dict(r)
            d = datetime.strptime(r["Date"], "%Y-%m-%d").date()
            if d > decision:
                for col in header[1:]:
                    nr[col] = "%.17g" % (float(nr[col])
                                         * rng.uniform(0.8, 1.2))
            altered.append(nr)
        rates_k = os.path.join(kdir, "rates_k%d.csv" % k)
        write_csv_rows(rates_k, header, altered)
        out_k = os.path.join(kdir, "out")
        os.makedirs(out_k, exist_ok=True)
        res = run([PY, "-B", SIM, "--case", CASE_V1, "--rates", rates_k,
                   "--out", out_k])
        sys.stdout.write(res.stdout)
        sys.stderr.write(res.stderr)
        if res.returncode != 0:
            raise SystemExit("C8: simulate failed for k=%d" % k)
        k_lines = _journal_hashes(os.path.join(out_k, "journal.csv"))
        leq_base = _hash_group(base_lines, lambda w: w <= k)
        leq_k = _hash_group(k_lines, lambda w: w <= k)
        gt_base = _hash_group(base_lines, lambda w: w > k)
        gt_k = _hash_group(k_lines, lambda w: w > k)
        same_leq = leq_base == leq_k
        diff_gt = gt_base != gt_k
        status = "PASS" if (same_leq and diff_gt) else "FAIL"
        if status == "FAIL":
            ok = False
        lines = [
            "C8 k=%d decision_day=%s seed=7 factors in [0.8,1.2]" % (k, decision),
            "sha256 rows week<=k base: %s" % leq_base,
            "sha256 rows week<=k k%d:   %s" % (k, leq_k),
            "identical (week<=k): %s" % same_leq,
            "sha256 rows week>k  base: %s" % gt_base,
            "sha256 rows week>k  k%d:   %s" % (k, gt_k),
            "differ (week>k): %s" % diff_gt,
            "status: %s" % status,
        ]
        with open(os.path.join(kdir, "result.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        print("C8 k=%d: week<=k identical=%s, week>k differ=%s -> %s"
              % (k, same_leq, diff_gt, status))
    print("C8 overall: %s" % ("PASS" if ok else "FAIL"))
    if not ok:
        sys.exit(1)


def c1():
    """C1, mini case, constant rates, both policies (P1-FIFO-S0, P2-FIFO-S0
    => exactly 2 runs). Prints week-1 and final USD and EUR balances, ending
    value, spread, fees, tickets. Results only (no expected values, no PASS).
    Then audits the 2-run output with --expect-runs 2 (B4). Never writes
    into checks/c1 or c1-r2."""
    c1dir = ensure_new_dir(os.path.join(CHECKS, "c1-live"))
    rates_path = os.path.join(c1dir, "rates_constant.csv")
    constant_rates_file(rates_path, "2025-01-06", 2)
    out = os.path.join(c1dir, "out")
    os.makedirs(out, exist_ok=True)
    res = run([PY, "-B", SIM, "--case", MINI_CASE, "--rates", rates_path,
               "--out", out, "--priority", "FIFO", "--scenario", "S0"])
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode != 0:
        raise SystemExit("C1: simulate failed")
    bal = read_csv_rows(os.path.join(out, "weekly_balances.csv"))
    for row in read_csv_rows(os.path.join(out, "summary.csv")):
        rid = row["run_id"]
        print("C1 %s" % rid)
        for wr in bal:
            if wr["run_id"] == rid:
                print("  week %s date %s: USD=%s EUR=%s" %
                      (wr["week"], wr["date"], wr["USD"], wr["EUR"]))
        print("  ending_value=%s spread_paid=%s fees_paid=%s tickets=%s"
              % (row["ending_value"], row["spread_paid"],
                 row["fees_paid"], row["tickets"]))
    res = run([PY, "-B", AUDIT, "--case", MINI_CASE, "--rates", rates_path,
               "--run", out, "--out", out, "--expect-runs", "2"])
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode != 0:
        raise SystemExit("C1: audit of the 2-run output failed")


def main():
    ap = argparse.ArgumentParser(description="Run 2 check runner (C1 C3 C7 C8)")
    ap.add_argument("cmd", choices=["gate2", "gate2_r2", "c1", "c3", "c7", "c8"])
    args = ap.parse_args()
    {"gate2": gate2, "gate2_r2": gate2_r2, "c1": c1, "c3": c3,
     "c7": c7, "c8": c8}[args.cmd]()


if __name__ == "__main__":
    main()




