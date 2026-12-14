#!/usr/bin/env python3
"""
prepare_fx.py - Prepare a validated daily FX snapshot from ECB reference rates.

Python 3 standard library only (urllib, zipfile, csv, hashlib, datetime, json).

What it does
------------
1. Reads the ECB euro foreign exchange reference rates historical zip
   (eurofxref-hist.zip), either by downloading it from a URL or by reading a
   local zip path. Rates are units of currency per 1 EUR, one row per TARGET
   working day.
2. Checks the date order, sorts ascending, verifies dates are unique.
3. Filters to dates from 2016-01-01 to the last date in the file, keeping
   columns Date, USD, JPY, GBP, CNY, HKD (as in the source, including "N/A").
4. Treats "N/A"/empty as missing. Missing values are never filled,
   interpolated or dropped.
5. Derives USD-based crosses with full precision (rounding only for display):
       EUR_per_USD = 1 / USD
       X_per_USD   = X / USD          for X in JPY, GBP, CNY, HKD
   If USD is missing on a date, the derived values for that date are missing.
6. Writes:
       ecb_rates_filtered.csv   Date plus kept per-EUR columns, as in source
       usd_cross_rates.csv      Date + EUR_per_USD, JPY_per_USD, GBP_per_USD,
                                CNY_per_USD, HKD_per_USD
       SOURCE.md                provenance, stats, missing list, formulas, terms

The script refuses to overwrite existing output files.

Usage
-----
python prepare_fx.py --source <zip_path_or_url> --out <output_folder>
                     [--source-url URL] [--retrieval-utc "YYYY-MM-DD HH:MM:SS UTC"]
                     [--attribution-link URL] [--attribution-quote "sentence"]
"""

import argparse
import csv
import datetime as dt
import hashlib
import io
import math
import sys
import urllib.request
import zipfile
from pathlib import Path

KEEP = ["USD", "JPY", "GBP", "CNY", "HKD"]
CROSS_NAMES = ["EUR_per_USD", "JPY_per_USD", "GBP_per_USD", "CNY_per_USD", "HKD_per_USD"]
START_DATE = dt.date(2016, 1, 1)
ZIP_FILENAME = "eurofxref-hist.zip"

MISSING_TOKENS = {"", "n/a", "na"}


def is_missing(value):
    """ECB csv uses 'N/A' for missing; empty cells count as missing too."""
    return value.strip().lower() in MISSING_TOKENS


def parse_date(value):
    return dt.date.fromisoformat(value.strip())


def sha256_of_bytes(data):
    return hashlib.sha256(data).hexdigest()


def fmt_date_list(dates):
    return ", ".join(d.isoformat() for d in dates)


def fail(msg):
    print("ERROR: " + msg, file=sys.stderr)
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser(
        description="Prepare validated daily FX snapshot from ECB reference rates (stdlib only).",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True,
                    help="zip path or URL of eurofxref-hist.zip")
    ap.add_argument("--out", required=True,
                    help="output folder (created if missing)")
    ap.add_argument("--source-url", default=None,
                    help="original source URL to record in SOURCE.md (default: --source if it is a URL)")
    ap.add_argument("--retrieval-utc", default=None,
                    help="retrieval time in UTC, e.g. '2026-11-16 17:35:00 UTC' (default: now if downloading from URL)")
    ap.add_argument("--attribution-link", default=None,
                    help="ECB reuse/attribution terms link")
    ap.add_argument("--attribution-quote", default=None,
                    help="short quoted sentence of the ECB reuse/attribution terms")
    args = ap.parse_args()

    source = args.source
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    is_url = source.lower().startswith(("http://", "https://"))

    ecb_csv = out_dir / "ecb_rates_filtered.csv"
    usd_csv = out_dir / "usd_cross_rates.csv"
    source_md = out_dir / "SOURCE.md"
    outputs = [ecb_csv, usd_csv, source_md]

    existing = [p for p in outputs if p.exists()]
    if existing:
        fail("Refusing to overwrite existing output file(s): "
             + ", ".join(str(p) for p in existing))

    # ------------------------------- fetch / open the zip --------------------
    if is_url:
        print("=== Download ===")
        print("source URL: " + source)
        print("downloading to: " + str(out_dir / ZIP_FILENAME))
        try:
            with urllib.request.urlopen(source, timeout=120) as resp:
                zip_bytes = resp.read()
        except Exception as exc:
            fail("download failed: {!r}".format(exc))
        zip_path = out_dir / ZIP_FILENAME
        zip_path.write_bytes(zip_bytes)
        retrieval_utc = args.retrieval_utc or (
            dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S") + " UTC")
        source_url = args.source_url or source
        print("downloaded bytes: " + str(len(zip_bytes)))
        print("retrieval UTC: " + retrieval_utc)
    else:
        zip_path = Path(source)
        if not zip_path.is_file():
            fail("zip path does not exist: " + str(zip_path))
        zip_bytes = zip_path.read_bytes()
        retrieval_utc = args.retrieval_utc or "n/a (rerun from cached zip; see original SOURCE.md)"
        source_url = args.source_url or ("n/a (rerun from local zip: " + str(zip_path) + ")")
        print("=== Reused cached zip ===")
        print("zip path: " + str(zip_path))
        print("retrieval UTC: " + retrieval_utc)

    zip_size = len(zip_bytes)
    zip_sha = sha256_of_bytes(zip_bytes)
    print("zip size (bytes): " + str(zip_size))
    print("SHA-256: " + zip_sha)

    # ---------------------------------- parse the csv ------------------------
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not csv_names:
                fail("no .csv found inside zip; entries: " + ", ".join(zf.namelist()))
            csv_name = csv_names[0]
            print("csv inside zip: " + csv_name)
            with zf.open(csv_name) as fh:
                raw = fh.read().decode("utf-8-sig")
    except Exception as exc:
        fail("zip/csv read failed: {!r}".format(exc))

    rows = list(csv.reader(io.StringIO(raw)))
    if not rows:
        fail("csv is empty")
    header = [h.strip() for h in rows[0]]
    if "Date" not in header:
        fail("csv header has no 'Date' column: " + repr(header))
    idx = {name: header.index(name) for name in ["Date"] + KEEP if name in header}
    if "USD" not in idx:
        fail("csv header has no 'USD' column (cannot derive USD crosses)")
    missing_cols = [c for c in KEEP if c not in idx]
    if missing_cols:
        print("WARNING: kept columns absent from source header (all values missing): "
              + ", ".join(missing_cols))

    records = []  # list of dicts: {'date': date, 'vals': {col: raw string}}
    raw_rows = 0
    bad_date_rows = 0
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        raw_rows += 1
        try:
            d = parse_date(row[0])
        except ValueError:
            bad_date_rows += 1
            continue
        rec = {"date": d, "vals": {}}
        for col in KEEP:
            if col in idx:
                raw_val = row[idx[col]].strip()
            else:
                raw_val = "N/A"
            rec["vals"][col] = raw_val
        records.append(rec)

    print("raw data rows read (excl. header): " + str(raw_rows))
    if bad_date_rows:
        fail("{} row(s) with unparseable dates; aborting".format(bad_date_rows))

    # ------------------------- order / uniqueness check ----------------------
    dates = [r["date"] for r in records]
    was_ascending = all(a < b for a, b in zip(dates, dates[1:]))
    print("date order in source: "
          + ("already ascending" if was_ascending else "NOT ascending (will sort)"))

    records.sort(key=lambda r: r["date"])
    dates = [r["date"] for r in records]
    n_dups = len(dates) - len(set(dates))
    if n_dups:
        fail("duplicate dates found: " + str(n_dups))
    strict_ascending = all(a < b for a, b in zip(dates, dates[1:]))
    print("dates unique: yes")
    print("strictly ascending after sort: " + ("yes" if strict_ascending else "NO"))

    # ------------------------------------ filter ------------------------------
    filtered = [r for r in records if r["date"] >= START_DATE]
    first_date = filtered[0]["date"].isoformat()
    last_date = filtered[-1]["date"].isoformat()
    print("filtered rows (>= 2016-01-01): " + str(len(filtered)))
    print("first date: " + first_date)
    print("last date: " + last_date)

    # ------------------------------------ missing -----------------------------
    missing_map = {col: [] for col in KEEP}
    for r in filtered:
        for col in KEEP:
            if is_missing(r["vals"][col]):
                missing_map[col].append(r["date"])

    print()
    print("=== Missing values (kept per-EUR columns) ===")
    for col in KEEP:
        dates_missing = missing_map[col]
        if not dates_missing:
            print(col + ": 0 missing")
        else:
            print(col + ": " + str(len(dates_missing)) + " missing -> "
                  + fmt_date_list(dates_missing))

    # -------------------------------- derivation ------------------------------
    derived = []  # list of dicts: {'date': date, 'vals': {name: float or None}}
    for r in filtered:
        usd_raw = r["vals"]["USD"]
        out = {}
        if is_missing(usd_raw):
            for name in CROSS_NAMES:
                out[name] = None
        else:
            try:
                usd_val = float(usd_raw)
            except ValueError:
                fail("unparseable USD value {!r} on {}".format(usd_raw, r["date"].isoformat()))
            out["EUR_per_USD"] = 1.0 / usd_val
            for col in KEEP[1:]:
                x_raw = r["vals"][col]
                if is_missing(x_raw):
                    out[col + "_per_USD"] = None
                else:
                    try:
                        x_val = float(x_raw)
                    except ValueError:
                        fail("unparseable {} value {!r} on {}".format(
                            col, x_raw, r["date"].isoformat()))
                    out[col + "_per_USD"] = x_val / usd_val
        derived.append({"date": r["date"], "vals": out})

    # -------------------------- finiteness and positivity ---------------------
    print()
    print("=== Finiteness and positivity ===")
    checked = 0
    problems = []
    for r in filtered:
        for col in KEEP:
            if is_missing(r["vals"][col]):
                continue
            try:
                x = float(r["vals"][col])
            except ValueError:
                continue
            checked += 1
            if not (math.isfinite(x) and x > 0.0):
                problems.append("{} {}={!r}".format(r["date"].isoformat(), col, x))
    for d in derived:
        for name, x in d["vals"].items():
            if x is None:
                continue
            checked += 1
            if not (math.isfinite(x) and x > 0.0):
                problems.append("{} {}={!r}".format(d["date"].isoformat(), name, x))
    if problems:
        fail("non-finite or non-positive rates found:\n  " + "\n  ".join(problems[:50]))
    print("all non-missing rates finite and > 0: OK (checked {} values)".format(checked))

    # ------------------------------- spot checks ------------------------------
    print()
    print("=== Spot checks (raw ECB row + derivation) ===")
    spot_dates = [first_date, last_date, "2022-10-21"]
    for sd in spot_dates:
        target = dt.date.fromisoformat(sd)
        match = next((r for r in filtered if r["date"] == target), None)
        if match is None:
            print(sd + ": NOT in filtered data")
            continue
        d = match["date"].isoformat()
        raw_parts = ["Date=" + d]
        for col in KEEP:
            raw_parts.append(col + "=" + match["vals"][col])
        print("raw row: " + " ".join(raw_parts))
        dm = next(x for x in derived if x["date"] == match["date"])
        if dm["vals"]["EUR_per_USD"] is None:
            print("  EUR_per_USD: missing (USD missing)")
        else:
            val = dm["vals"]["EUR_per_USD"]
            print("  EUR_per_USD = 1 / USD = 1 / {} = {}  (display {:.6f})".format(
                match["vals"]["USD"], repr(val), val))
        jpy = dm["vals"]["JPY_per_USD"]
        if jpy is None:
            print("  JPY_per_USD: missing (USD or JPY missing)")
        else:
            print("  JPY_per_USD = JPY / USD = {} / {} = {}  (display {:.6f})".format(
                match["vals"]["JPY"], match["vals"]["USD"], repr(jpy), jpy))

    # ----------------------------------- write --------------------------------
    print()
    print("=== Writing output files ===")
    with open(ecb_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Date"] + KEEP)
        for r in filtered:
            w.writerow([r["date"].isoformat()] + [r["vals"][c] for c in KEEP])
    print("wrote " + str(ecb_csv))

    with open(usd_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Date"] + CROSS_NAMES)
        for d in derived:
            row = [d["date"].isoformat()]
            for name in CROSS_NAMES:
                v = d["vals"][name]
                row.append("N/A" if v is None else str(v))
            w.writerow(row)
    print("wrote " + str(usd_csv))

    # --------------------------------- SOURCE.md ------------------------------
    missing_lines = []
    for col in KEEP:
        dates_missing = missing_map[col]
        if not dates_missing:
            missing_lines.append("- {}: 0 missing".format(col))
        else:
            missing_lines.append("- {}: {} missing -> {}".format(
                col, len(dates_missing), fmt_date_list(dates_missing)))

    attribution_link = args.attribution_link or "not found"
    attribution_quote = args.attribution_quote or "not found"

    source_md_text = """# SOURCE.md - ECB FX snapshot provenance

## Source
- URL: {source_url}
- Retrieval time (UTC): {retrieval_utc}
- Zip file size (bytes): {zip_size}
- SHA-256 (zip): {zip_sha}
- CSV inside zip: {csv_name}

## Snapshot stats
- Rows (dates from {start} to {last}): {row_count}
- First date: {first}
- Last date: {last}
- Kept per-EUR columns: USD, JPY, GBP, CNY, HKD (as in source; missing kept as "N/A")
- Date ordering: sorted ascending; dates unique and strictly ascending

## Missing values (kept columns)
{missing_lines}

## Derivation (USD-based crosses, full precision; rounding for display only)
- EUR_per_USD = 1 / USD
- JPY_per_USD = JPY / USD
- GBP_per_USD = GBP / USD
- CNY_per_USD = CNY / USD
- HKD_per_USD = HKD / USD
(both quotes are per 1 EUR, so EUR cancels; if USD is missing on a date, the derived
values for that date are missing too)

## ECB reuse / attribution terms
- Link: {attribution_link}
- Quote: "{attribution_quote}"
""".format(
        source_url=source_url,
        retrieval_utc=retrieval_utc,
        zip_size=zip_size,
        zip_sha=zip_sha,
        csv_name=csv_name,
        start=START_DATE.isoformat(),
        last=last_date,
        row_count=len(filtered),
        first=first_date,
        missing_lines="\n".join(missing_lines),
        attribution_link=attribution_link,
        attribution_quote=attribution_quote,
    )
    source_md.write_text(source_md_text, encoding="utf-8")
    print("wrote " + str(source_md))

    print()
    print("=== Output file sizes ===")
    for p in outputs + ([out_dir / ZIP_FILENAME] if is_url else []):
        print("{}: {} bytes".format(p, p.stat().st_size))


if __name__ == "__main__":
    main()
