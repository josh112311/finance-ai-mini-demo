# Rules (general form)

This file states the rules of spec sections 2–7 in general form, plus the audit
program's extra rules A1–A7. It is the shared reference for `simulate.py` and
`audit.py` inside this Skill. It intentionally contains no frozen hashes and no
project results: the rules are reusable on any user-supplied case.

Notation: `H` = `horizon_weeks`; `r` = mid rate, units of currency X per 1
base; `s` = `spread_per_side`; `f` = fixed fee; base = the case's
`base_currency`. Rates files store units of currency per 1 USD; the mid rate of
X per 1 base is `X_per_USD ÷ base_per_USD`, with `USD_per_USD` = 1.

## Section 2 — Time grid

- Week k (1..H) has a decision day = the first rates date on or after
  `window_start + 7·(k−1)` days.
- Holiday quote convention: when the week's first day has no quote (a weekend
  or a TARGET holiday such as Good Friday, Easter Monday or 1 May), the next
  quoted day of the same week is the decision day, and every conversion of
  that week uses its quote. Journal rows and weekly balances carry that date.
- The decision day must fall inside week k, that is on or before
  `window_start + 7·k − 1`. If the rates file has no quote in the week,
  `simulate.py` stops with `ERROR: no rate date in week k` and writes no files
  (version 1.0.0 and later; earlier versions silently used the next week's
  quote).
- A ledger row with `due_offset_days` in `[7·(k−1), 7·k−1]` falls in week k.
- Order inside a week: (1) receipts, (2) the payment queue, (3) P2 pre-buying.
  Every row of week k is processed on its decision day, so a receipt due late
  in the week is available for a bill due earlier in the same week. The model
  does not measure daily liquidity or payment by each row's own due date.
- Never use a rate dated after the current decision day.

## Section 3 — Conversions

- Buying X costs `X ÷ r × (1 + s)` base. Selling X gives `X ÷ r × (1 − s)` base.
- One ticket = one conversion = exactly one separate `fee` row of f in base.
- Spread paid per ticket = |base leg − X ÷ r|. The fee is never part of it.

## Section 4 — Policies

- **P1, Sweep & Spot-on-Due.** Every foreign receipt is sold for base on
  arrival, one ticket per receipt. Opening foreign balances are not receipts:
  never sell them; use them for payments. When paying a foreign invoice, buy
  exactly the missing amount that week, one ticket per invoice.
- **P2, 7-day Rolling Netting.** P2 never sells foreign currency. Receipts stay
  in their currency and pay bills in that currency first. If an amount is still
  missing when an invoice is due, buy it that week, as P1 does. After the
  payment queue, pre-buy for next week:
  - `need = payables due next week + all currently deferred invoices
    (outstanding, penalties included) − current balance`, per foreign currency.
    Never count a receipt that has not arrived.
  - `X = min(need, (base balance − minimum buffer − f) × r ÷ (1 + s))`. If
    X ≤ 0, buy nothing and charge no fee. One ticket per currency, in
    currency-code order, each using the base balance left after the one before.
  - No pre-buying in week H.

## Section 5 — Payment queue and shortage

- Each week there is one queue: every payable due this week plus every invoice
  still deferred from earlier weeks, in all currencies. A deferred invoice
  returns to the queue every week until it is paid.
- FIFO order: `due_offset_days`, currency code, id.
- CRIT order: `critical = 1` first, then highest `late_penalty_annual`, then
  `due_offset_days`, currency code, id.
- Pay an invoice in full (outstanding amount, penalties included) if its
  currency balance covers it, or if base after buying the missing amount and
  paying the fee stays ≥ the minimum buffer. Otherwise defer it one week and
  continue down the queue. No partial payments.
- Each weekly deferral, including one in week H, immediately adds
  `original amount × late_penalty_annual × 7/365` to the outstanding amount, in
  the invoice's currency. It never compounds.
- Funding gap of a deferral = the missing amount at the mid rate, in base.
  Missing = outstanding − currency balance; for an invoice in base,
  outstanding − (base balance − minimum buffer).
- A shortfall below 1e-6 counts as zero, including in buffer comparisons.
  Otherwise never round, and use `math.fsum` for totals.

## Section 6 — Scenarios (receipts only, applied before simulation)

- S0 none. S1 amounts × 0.85. S2 `due_offset_days` + 30. S3 = S1 then S2.
- Receipts with an offset above `7·H − 1` are outside the horizon: not
  simulated, but listed.

## Section 7 — Files

**`simulate.py`** (engine only; no checks, no expected values, no audit)

- `--case --rates --out [--policy P1|P2] [--priority FIFO|CRIT]
  [--scenario S0|S1|S2|S3]`; each filter is independent; with no filter, all
  16 runs.
- Required case keys: `base_currency, foreign_currencies, window_start,
  horizon_weeks, opening_balances, spread_per_side, partial_payments,
  late_penalty_rule, ledger_file`; plus `fixed_fee_usd, min_usd_buffer` if base
  is USD, else `fixed_fee_base, min_base_buffer`.
- Stop with a clear error and create no files if the ledger has an unknown
  currency, an amount ≤ 0, a duplicate id, or an offset outside
  `[0, 7·H − 1]`.
- Stop if the output folder already holds `journal.csv`,
  `weekly_balances.csv`, `summary.csv` or `summary.md`.
- One set of four files covers all selected runs. `run_id` looks like
  `P1-FIFO-S0`.

**`journal.csv`** columns: `run_id, policy, priority, scenario, week, date,
event_type, account, amount, counter_account, counter_amount, rate_used,
rate_date, invoice_id, note`. `rate_used` is the mid rate r.

| event_type | account, amount | counter_account, counter_amount | Cash? |
|---|---|---|---|
| `receipt` | currency, +amount | | yes |
| `payment` | currency, −outstanding | | yes |
| `convert_sell` | foreign, −X | base, +proceeds | yes |
| `convert_buy`, `preconvert_buy` | foreign, +X | base, −cost | yes |
| `fee` | base, −f | | yes |
| `deferral` | currency, missing amount | base, funding gap | no |
| `penalty_accrual` | currency, penalty | base, penalty at mid | no |

For a partial pre-buy, `note` says "partial pre-buy: X of need".

**`weekly_balances.csv`**: `run_id, week, date`, one closing-balance column per
currency (base first), `total_base`. Weeks 1..H.

**`summary.csv`**, one row per run, in base: `run_id, policy, priority,
scenario, ending_value, fees_paid, spread_paid, tickets, penalties_accrued,
late_invoices, critical_misses, unpaid_invoices, max_gap_CCC...`,
`max_gap_total`, `avg_idle_foreign`, `outside_horizon` (one `max_gap_` column
per currency of the case, base included if it has payables).

- `ending_value` = closing balances at week-H mid rates − outstanding unpaid
  invoices (penalties included) at week-H mid rates.
- `penalties_accrued` = each penalty at the mid rate of its own week.
- `late_invoices` = deferred at least once; `critical_misses` = the same,
  critical invoices only; `unpaid_invoices` = still unpaid after week H.
- `max_gap_*` = the largest weekly sum of funding gaps, per currency and for
  all currencies.
- `avg_idle_foreign` = mean over weeks of closing foreign balances at that
  week's mid rates.

**`summary.md`**: actual execution date and time, the run table,
outside-horizon receipts, partial or zero pre-buys, and the words "synthetic
ledger" and "real ECB reference rates". No output file may contain an absolute
path or a user name.

**`audit.py`**: a separate program. It imports nothing from `simulate.py`,
copies no code from it, and never reads a PASS/FAIL written by another program.
From the saved files and inputs it recomputes:

- (a) every weekly balance = opening balance + cash rows;
- (b) every conversion's base leg, its rate against the rates file, and one fee
  per ticket;
- (c) every payment = ledger amount (after the scenario) + that invoice's
  accrued penalties, and every penalty amount;
- (d) every `rate_date` is on or before that week's decision day;
- (e) every `summary.csv` metric, from the journal;
- (f) every payable has exactly one `payment` or `deferral` row in each week
  from its due week until it is paid or week H ends.

Tolerance 1e-6. It writes `AUDIT.json`: pass/fail, number of items tested and
largest difference for (a)–(f).

## Extra rules A1–A7 (audit docstring)

- **A1.** USD as a foreign currency: with base CNY, `USD_per_USD` = 1. Never
  skip a currency because its rate is missing; a missing rate is a failure.
- **A2.** Receipts: the receipt rows must match the ledger after the scenario
  exactly: same ids, week and amount, one row each, none missing or extra.
  Receipts outside the horizon must have no row.
- **A3.** Penalties: exactly one `penalty_accrual` row for every `deferral`
  row (same invoice and week), and none without a deferral.
- **A4.** Funding gaps: replay each run's journal rows in order. For each
  deferral, missing = outstanding − currency balance at that moment (for base:
  outstanding − (balance − minimum buffer)), and funding gap = missing / r.
  Compare both with the row.
- **A5.** Every journal row: date and `rate_date` equal that week's decision
  day, and `rate_used` equals the mid rate of account on that day (1 for base).
- **A6.** Signs must match the spec's journal table. Use the saved signs; do
  not apply abs() to amounts.
- **A7.** `--expect-runs N`: fail if the number of runs differs from N, if a
  run is missing from any of the three files, or if `summary.csv` has a
  duplicate `run_id`.
