# Run 2 specification: FX & liquidity stress tester

This file is the single source of rules for `simulate.py`, `audit.py` and `checks_run.py`. Check names C1–C8 have exactly the meanings below; do not reinterpret them. If a rule seems wrong or unclear, stop and ask. The ledger is synthetic; the exchange rates are real ECB reference rates.

## 1. Frozen inputs (read-only, paths relative to `final-project/`)

| File | SHA-256 |
|---|---|
| `data/ledgers/ledger_v1.csv` | `c5bb459b3b79d8adedff287da4d6b691681a8bd2181705df8080e9b2ad7ea7e8` |
| `data/ledgers/case_v1.json` | `edbdb87262a94bec5aa3ded7509c52fca4e39b06024911310216a18241c64b55` |
| `data/ledgers/mini_case.csv` | `59b07890f0033e99106747a4ef10eb185dbd55f6c0b73296ce9cebb4d460cc80` |
| `data/ledgers/mini_case.json` | `5f38e8a6e7d5be539bcfe7e61f85151d5eb0bdeef2ef629dd16643128b75891d` |
| `data/fx/usd_cross_rates.csv` | `ae8373006f6ca974e9eb3a2a894e8b65e8f3c69da0049d2dcf7d759f74742d99` |

Rates are units of currency X per 1 USD. `base` is the case's `base_currency`. X per base = X_per_USD ÷ base_per_USD, where USD_per_USD = 1.

## 2. Time grid
- Week k (1..H, H = `horizon_weeks`) has a decision day = the first rates date on or after `window_start + 7·(k−1)` days.
- A ledger row with `due_offset_days` in `[7·(k−1), 7·k−1]` falls in week k.
- Order inside a week: (1) receipts, (2) the payment queue, (3) P2 pre-buying.
- Never use a rate dated after the current decision day.

## 3. Conversions (r = mid rate, X per 1 base; s = spread per side; f = fixed fee)
- Buying X costs `X ÷ r × (1 + s)` base. Selling X gives `X ÷ r × (1 − s)` base.
- One ticket = one conversion = exactly one separate `fee` row of f in base.
- Spread paid per ticket = |base leg − X ÷ r|. The fee is never part of it.

## 4. Policies
- **P1, Sweep & Spot-on-Due.** Every foreign receipt is sold for base on arrival, one ticket per receipt. Opening foreign balances are not receipts: never sell them; use them for payments. When paying a foreign invoice, buy exactly the missing amount that week, one ticket per invoice.
- **P2, 7-day Rolling Netting.** P2 **never sells** foreign currency. Receipts stay in their currency and pay bills in that currency first. If an amount is still missing when an invoice is due, buy it that week, as P1 does. After the payment queue, pre-buy for next week:
  - `need = payables due next week + all currently deferred invoices (outstanding, penalties included) − current balance`, per foreign currency. Never count a receipt that has not arrived.
  - `X = min(need, (base balance − minimum buffer − f) × r ÷ (1 + s))`. If X ≤ 0, buy nothing and charge no fee. One ticket per currency, in currency-code order, each using the base balance left after the one before.
  - No pre-buying in week H.

## 5. Payment queue and shortage
- Each week there is **one queue**: every payable due this week **plus every invoice still deferred from earlier weeks**, in all currencies. A deferred invoice returns to the queue every week until it is paid.
- FIFO order: `due_offset_days`, currency code, id.
- CRIT order: `critical = 1` first, then highest `late_penalty_annual`, then `due_offset_days`, currency code, id.
- Pay an invoice in full (outstanding amount, penalties included) if its currency balance covers it, or if base after buying the missing amount and paying the fee stays ≥ the minimum buffer. Otherwise defer it one week and continue down the queue. No partial payments.
- Each weekly deferral, including one in week H, immediately adds `original amount × late_penalty_annual × 7/365` to the outstanding amount, in the invoice's currency. It never compounds.
- Funding gap of a deferral = the missing amount at the mid rate, in base. Missing = outstanding − currency balance; for an invoice in base, outstanding − (base balance − minimum buffer).
- A shortfall below 1e-6 counts as zero, including in buffer comparisons. Otherwise never round, and use `math.fsum` for totals.

## 6. Scenarios (receipts only, applied before simulation)
S0 none. S1 amounts × 0.85. S2 `due_offset_days` + 30. S3 = S1 then S2. Receipts with an offset above `7·H − 1` are outside the horizon: not simulated, but listed.

## 7. Files
**`simulate.py`** (engine only, at most about 450 lines; no checks, no expected values, no audit)
- `--case --rates --out [--policy P1|P2] [--priority FIFO|CRIT] [--scenario S0|S1|S2|S3]`; each filter is independent; with no filter, all 16 runs.
- Required case keys: `base_currency, foreign_currencies, window_start, horizon_weeks, opening_balances, spread_per_side, partial_payments, late_penalty_rule, ledger_file`; plus `fixed_fee_usd, min_usd_buffer` if base is USD, else `fixed_fee_base, min_base_buffer`.
- Stop with a clear error and create no files if the ledger has an unknown currency, an amount ≤ 0, a duplicate id, or an offset outside `[0, 7·H − 1]`.
- Stop if the output folder already holds `journal.csv`, `weekly_balances.csv`, `summary.csv` or `summary.md`.
- One set of four files covers all selected runs. `run_id` looks like `P1-FIFO-S0`.

**`journal.csv`** columns: `run_id, policy, priority, scenario, week, date, event_type, account, amount, counter_account, counter_amount, rate_used, rate_date, invoice_id, note`. `rate_used` is the mid rate r.

| event_type | account, amount | counter_account, counter_amount | Cash? |
|---|---|---|---|
| `receipt` | currency, +amount | | yes |
| `payment` | currency, −outstanding | | yes |
| `convert_sell` | foreign, −X | base, +proceeds | yes |
| `convert_buy`, `preconvert_buy` | foreign, +X | base, −cost | yes |
| `fee` | base, −f | | yes |
| `deferral` | currency, missing amount | base, funding gap | **no** |
| `penalty_accrual` | currency, penalty | base, penalty at mid | **no** |

For a partial pre-buy, `note` says "partial pre-buy: X of need".

**`weekly_balances.csv`**: `run_id, week, date`, one closing-balance column per currency (base first), `total_base`. Weeks 1..H.

**`summary.csv`**, one row per run, in base: `run_id, policy, priority, scenario, ending_value, fees_paid, spread_paid, tickets, penalties_accrued, late_invoices, critical_misses, unpaid_invoices, max_gap_EUR, max_gap_JPY, max_gap_total, avg_idle_foreign, outside_horizon` (one `max_gap_` column per currency of the case, base included if it has payables).
- `ending_value` = closing balances at week-H mid rates − outstanding unpaid invoices (penalties included) at week-H mid rates.
- `penalties_accrued` = each penalty at the mid rate of its own week.
- `late_invoices` = deferred at least once; `critical_misses` = the same, critical invoices only; `unpaid_invoices` = still unpaid after week H.
- `max_gap_*` = the largest weekly sum of funding gaps, per currency and for all currencies.
- `avg_idle_foreign` = mean over weeks of closing foreign balances at that week's mid rates.

**`summary.md`**: actual execution date and time, the run table, outside-horizon receipts, partial or zero pre-buys, and the words "synthetic ledger" and "real ECB reference rates". No output file may contain an absolute path or a user name.

**`audit.py`**: a separate program. It imports nothing from `simulate.py`, copies no code from it, and never reads a PASS/FAIL written by another program. From the saved files and inputs it recomputes:
- (a) every weekly balance = opening balance + cash rows;
- (b) every conversion's base leg, its rate against the rates file, and one fee per ticket;
- (c) every payment = ledger amount (after the scenario) + that invoice's accrued penalties, and every penalty amount;
- (d) every `rate_date` is on or before that week's decision day;
- (e) every `summary.csv` metric, from the journal;
- (f) every payable has exactly one `payment` or `deferral` row in each week from its due week until it is paid or week H ends.

Tolerance 1e-6. It writes `AUDIT.json`: pass/fail, number of items tested and largest difference for (a)–(f).

**`checks_run.py`** runs C1, C3, C7 and C8 by calling `simulate.py` and `audit.py` as subprocesses, and saves inputs, results and compared hashes under `checks/`.

## 8. Checks
- **C1, mini case:** `mini_case.json`, constant rates EUR 0.90 and JPY 150 per USD, **both policies**. Print week-1 and final USD and EUR balances, ending value, spread, fees, tickets. Print results only: no expected values and no PASS. The user compares them with a hand calculation.
- **C2, journal audit:** `audit.py` passes (a)–(f) on all 16 runs.
- **C3, accounting identity:** constant rates (EUR 0.90, JPY 150), all 16 runs, to 1e-9: `ending value + penalties + spread + fees = opening value + receipts inside the horizon − payables in the ledger`. (i) With spread = fee = 0: P2 − P1 ending value = −(P2 − P1 penalties). (ii) With the real spread and fee: P2 − P1 ending value = (P1 − P2 spread) + (P1 − P2 fees) − (P2 − P1 penalties). Print every component.
- **C7, bad input refused:** four altered ledger copies: currency `SGD`; a negative amount; a duplicate id; `due_offset_days` = 95. Each must give an error and create no files.
- **C8, no look-ahead:** for k in {3, 7, 10}, copy the rates file, multiply every rate dated after week k's decision day by random factors in [0.8, 1.2] (seed 7), rerun all 16 on the altered file, and compare the SHA-256 of journal rows with `week ≤ k` to the original. They must be identical, and some rows after week k must differ. Rerunning unchanged inputs is not C8.
- If a check fails, stop, show it and propose the smallest fix. Never change a rule, tolerance, ledger or case to make a check pass.

## 9. Working rules
- `/opt/homebrew/bin/python3.12 -B` for every command. Standard library only. No installs, no network, no git changes.
- Write only the three scripts and the output folder. Never edit `data/`.
- At most 6,000 characters per write; build longer files in parts.
- "Done" means the command was run and its real output is shown. Reopen this file before each script.
