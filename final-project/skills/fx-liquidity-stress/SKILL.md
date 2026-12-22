---
name: fx-liquidity-stress
description: Simulate and audit a multi-currency FX & liquidity stress test. Given a ledger of receipts and payables, constant or ECB-derived rates, and a choice of policy (P1 sweep & spot-on-due or P2 7-day rolling netting), simulate over a weekly horizon set in the case file with scenarios S0-S3, then independently recompute and audit every output before reporting. Use when the user asks to stress-test FX liquidity, compare hedging policies, or verify a multi-currency cash-flow simulation.
license: Apache-2.0
metadata:
  version: "1.0.0"
---

# FX & Liquidity Stress Tester

## Scope

This Skill runs the reviewed FX & liquidity stress-test workflow on a user-supplied
case and independently audits the result before reporting it. It is a packaged,
generalized version of the Run 2 workflow: the same engine (`simulate.py`),
independent audit (`audit.py`) and FX-data preparation (`prepare_fx.py`) are
provided verbatim under `scripts/`; do not edit them.

The workflow is:

1. Check the inputs (case JSON, ledger CSV, rates CSV, desired filters).
2. Show the case to the user and wait for approval.
3. Run `simulate.py` into a **new** output folder.
4. Run `audit.py` with `--expect-runs` for the selected number of runs.
5. Report the results **only if the audit passes**; otherwise show the failure
   and stop.

## Required inputs

All paths below are relative to this Skill folder.

| Input | File | Fields | Units |
|---|---|---|---|
| Case | e.g. `examples/mini_case.json` | `base_currency`; `foreign_currencies` (list); `window_start` (`YYYY-MM-DD`); `horizon_weeks` (integer, e.g. 13); `opening_balances` (per currency); `spread_per_side` (fraction, e.g. 0.003); `partial_payments` (bool); `late_penalty_rule` (description); `ledger_file` (name of the ledger CSV, resolved next to the case file); plus `fixed_fee_usd` and `min_usd_buffer` if base is USD, else `fixed_fee_base` and `min_base_buffer` | monetary amounts in base currency units; `spread_per_side` in fraction of the amount converted |
| Ledger | e.g. `examples/mini_case.csv` | `id` (unique); `kind` (`AR` receipt / `AP` payable); `currency` (base or a listed foreign currency); `amount` (> 0); `due_offset_days` (integer in `[0, 7·horizon_weeks − 1]`); `counterparty`; `critical` (`0`/`1`); `late_penalty_annual` (annual fraction) | `amount` in the row's currency; `due_offset_days` in days from `window_start` |
| Rates | e.g. `examples/rates_constant.csv` | `Date` (`YYYY-MM-DD`) plus one column per currency `CCC_per_USD` (units of CCC per 1 USD; `USD_per_USD` = 1) | `CCC_per_USD` per 1 USD |
| Filters | command line | `--policy P1|P2`, `--priority FIFO|CRIT`, `--scenario S0|S1|S2|S3`; each independent; with no filter all 16 runs | — |

Rates are read as units of currency X per 1 USD; the mid rate of X per 1 base is
`X_per_USD ÷ base_per_USD` (USD per USD = 1). Scenario S0 = none, S1 = receipts
× 0.85, S2 = receipt `due_offset_days` + 30, S3 = S1 then S2. Receipts pushed
beyond the last week are outside the horizon: not simulated, but listed.

## Timing assumptions (state them when you report)

- The engine runs on a weekly grid. Week k covers days `7·(k−1)` to `7·k − 1`
  after `window_start`, and everything due in that week settles on one
  decision day: first all receipts, then the payment queue, then P2's
  pre-buying for next week. A receipt due late in a week can pay a bill due
  earlier in the same week.
- Results therefore do **not** establish daily liquidity or payment by each
  bill's own due date. "Late" means not paid in its due week.
- Holiday quote convention: the decision day is the first rates date on or
  after the week's first day. If that day has no quote (for example Easter
  Monday), the next quoted day of the same week is used for every conversion
  that week. A week with no quote at all stops `simulate.py` with an error.
- No rate dated after a week's decision day is used.

Details: `references/rules.md`, Section 2.

## Procedure

(a) **Check the inputs.** Verify the case JSON has all required keys, the ledger
CSV exists next to the case file, its ids are unique, every `kind` is `AR`/`AP`,
every `currency` is known, every `amount` > 0, and every `due_offset_days` lies
in `[0, 7·horizon_weeks − 1]`. Verify the rates CSV has a `Date` column first
and a `CCC_per_USD` column for every foreign currency and the base. Stop with a
clear error if any check fails.

(b) **Show the case and wait for the user's approval.** Present the case in
plain terms: base and foreign currencies, `window_start`, `horizon_weeks`,
opening balances, spread, fee and minimum buffer, the number of receipts and
payables in the ledger, the chosen filters, and the fact that the ledgers
supplied with this Skill are synthetic (a user-supplied ledger is shown as
given). Say that the model is weekly (see "Timing assumptions"). Do not run
anything until the user approves.

(c) **Run `simulate.py` into a new output folder.** The output folder must not
already hold `journal.csv`, `weekly_balances.csv`, `summary.csv` or
`summary.md`. Example (from this Skill folder):

```text
python3 -B scripts/simulate.py \
  --case examples/mini_case.json \
  --rates examples/rates_constant.csv \
  --out <NEW-OUTPUT-FOLDER> \
  --priority FIFO --scenario S0
```

`--policy`, `--priority` and `--scenario` are independent filters; with no
filter the engine writes all 16 runs in one folder.

(d) **Run `audit.py` with `--expect-runs`.** Pass the number of runs the engine
should have produced for the chosen filters (e.g. `--expect-runs 2` for
P1 and P2 with FIFO and S0; `16` when no filter is given):

```text
python3 -B scripts/audit.py \
  --case examples/mini_case.json \
  --rates examples/rates_constant.csv \
  --run <NEW-OUTPUT-FOLDER> \
  --expect-runs 2
```

(e) **Report only if the audit passes.** If `audit.py` prints `AUDIT PASS`
(exit code 0), show the user the summary table and the key metrics (ending
value, fees, spread, tickets, penalties, late and unpaid invoices, max funding
gaps, average idle foreign balance, outside-horizon receipts). If it prints
`AUDIT FAIL`, show the failure list from `AUDIT.json` and **stop**; do not
report results as valid. Every report must repeat the weekly timing caveat
and name any week whose decision day is later than the week's first day (a
holiday move): compare each week's `date` in `weekly_balances.csv` with
`window_start + 7·(k−1)`.

## Checks

The engine enforces its own input and output guards (unknown currency, amount
≤ 0, duplicate id, offset outside the horizon, non-empty output folder).
`audit.py` is an independent program that recomputes from the saved files and
inputs only:

- (a) every weekly balance = opening balance + cash rows;
- (b) every conversion's base leg, its rate against the rates file, and one fee
  per ticket;
- (c) every payment = ledger amount (after the scenario) + that invoice's
  accrued penalties, and every penalty amount;
- (d) every `rate_date` is on or before that week's decision day;
- (e) every `summary.csv` metric, from the journal;
- (f) every payable has exactly one `payment` or `deferral` row in each week
  from its due week until it is paid or the horizon ends.

It also applies extra rules A1–A7 (USD as a foreign currency means
`USD_per_USD` = 1 and a missing rate is a failure; receipts must match the
adjusted ledger exactly; exactly one penalty per deferral; funding-gap replay
of each deferral; date/rate_date/rate_used equal the week's decision day and
mid rate; signs must match the journal table; and the expected-run count with
no duplicates and no missing runs). Tolerance is 1e-6.

The Skill ships its own tests. From this folder, run
`python3 -B -m unittest discover -s tests -v`: they rerun the example against
`examples/expected.md` and check the timing rules (holiday move, a week with
no quote refused, no later quote used).

## Outputs and their meaning

One set of four files covers all selected runs; `run_id` looks like
`P1-FIFO-S0`.

- **`journal.csv`** — one row per event: `receipt`, `payment`,
  `convert_sell`, `convert_buy`, `preconvert_buy`, `fee`, `deferral`,
  `penalty_accrual`, with `run_id, policy, priority, scenario, week, date,
  event_type, account, amount, counter_account, counter_amount, rate_used,
  rate_date, invoice_id, note`.
- **`weekly_balances.csv`** — one row per run and week: closing balance per
  currency (base first) plus `total_base`, for weeks 1..H.
- **`summary.csv`** — one row per run, in base: `ending_value` (week-H closing
  balances at week-H mid rates minus outstanding unpaid invoices at week-H mid
  rates), `fees_paid`, `spread_paid`, `tickets`, `penalties_accrued`,
  `late_invoices`, `critical_misses`, `unpaid_invoices`, one `max_gap_CCC`
  column per currency with payables, `max_gap_total`, `avg_idle_foreign`
  (mean over weeks of closing foreign balances at that week's mid rates),
  `outside_horizon`.
- **`summary.md`** — human-readable summary with the run table,
  outside-horizon receipts, partial/zero pre-buys, and the words "synthetic
  ledger" and "real ECB reference rates".
- **`AUDIT.json`** (written by `audit.py`) — `pass`, per-section `items` and
  `max_diff`, and the failure list.

A funding gap of a deferral is the missing amount at the mid rate, in base.
"Partial pre-buy" means the P2 pre-buy bought less than the full need.

## Failure handling

- `simulate.py` exits with `ERROR: ...` and creates no files when an input is
  invalid or the output folder already holds outputs. Fix the input or choose a
  fresh output folder and rerun.
- `ERROR: no rate date in week k` means the rates file has no quote in that
  week. Supply the missing quotes from the source; never invent, copy forward
  or shift rates or dates to make the run start.
- `audit.py` exits 1 with `AUDIT FAIL` and writes `AUDIT.json`. Show the
  failure list, diagnose the smallest cause (input, rates, or the run itself),
  and stop — never report the run as valid and never change rules, tolerance,
  ledger or case to make the audit pass.
- Missing or mismatched rates for any required currency are failures (never
  skipped).
- If the engine and audit disagree about a rule, follow this SKILL.md, then the
  spec as generalized in `references/rules.md`, and ask the user before
  changing anything.

## Limitations

- Weekly grid: results do not establish daily liquidity or payment by
  individual due dates (see "Timing assumptions").
- The ledgers supplied with this Skill are synthetic; a user-supplied ledger
  is not assumed to be synthetic.
- ECB reference rates are reference values, not tradable quotes; conversions
  here are illustrative, not executable prices.
- The packaged example is a 2-week mini case. The author's main results cover one ledger and one 13-week window.
- Receipts after the last week are outside the horizon and are listed, not
  simulated.
- The audit checks the arithmetic, not whether the simulator followed the
  policy rules.
- Standard library only. No installs, no network, no git changes. Paths inside
  this Skill are relative to the Skill folder; never write absolute paths or
  user names into Skill files or outputs.
