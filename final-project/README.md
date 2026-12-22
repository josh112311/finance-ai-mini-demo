# FX & Liquidity Stress Tester

Version 1.0.0 · Apache License 2.0 · changes: `skills/fx-liquidity-stress/CHANGELOG.md`

Built for use with JiuwenSwarm: https://github.com/openJiuwen-ai/jiuwenswarm

## Finance user, task and scope

This project packages the reviewed Run 2 workflow: an FX & liquidity
stress-test engine plus an independent audit, generalized into a reusable
JiuwenSwarm Skill (`skills/fx-liquidity-stress/`) so another user can run the
same workflow on their own case.

The finance user is a treasury-like analyst who wants to compare two
multi-currency liquidity policies on a synthetic ledger:

- **P1, Sweep & Spot-on-Due** — sell every foreign receipt into base on
  arrival; buy only the exact missing amount when a foreign invoice is due.
- **P2, 7-day Rolling Netting** — keep receipts in their currency, pay bills
  in that currency first, and pre-buy one week ahead for payables due next
  week.

The task is bounded: simulate one ledger over one `horizon_weeks` window (the
packaged test uses a 13-week window; the mini example uses 2 weeks), under
optional scenarios, then independently recompute every output and only report
results that pass the audit. It is a teaching/review workflow, not trading
advice.

## Read this first: weekly timing assumptions

The engine works on a weekly grid, not day by day. Read these rules before
using any result.

- **One decision day per week.** Week k covers days `7·(k−1)` to `7·k − 1`
  after `window_start`. Every receipt and bill due in that week is settled on
  the week's single decision day.
- **Receipts come first.** Within a week the engine (1) collects all of that
  week's receipts (P1 converts foreign receipts at once), (2) works through the
  payment queue, then (3) lets P2 buy ahead for the next week. A receipt due on
  a Friday can therefore pay a bill due on the Monday of the same week.
- **What the results do not show.** They do not establish daily liquidity,
  shortfalls inside a week, or payment by each bill's own due date. "Late"
  means not paid in its due week, and funding gaps are weekly figures. Use a
  daily cash-flow model before relying on payment timing inside a week.
- **Holiday quote convention.** The decision day is the first date in the
  rates file on or after the week's first day (`window_start + 7·(k−1)`). If
  that day has no reference rate, for example on an ECB (TARGET) holiday, the
  next quoted day of the same week is used, and every conversion that week uses
  that day's quote. In the fresh CNY case below, week 6 starts on Easter Monday,
  10 April 2023, so its decision day is Tuesday 11 April; week 9 starts on
  1 May 2023 and uses 2 May. Journal rows and weekly balances are dated with
  the decision day.
- **No later quote is ever used.** No rate dated after a week's decision day is
  used (checks C8 and audit rule A5). Since version 1.0.0, `simulate.py` stops
  with an error if a week has no quote at all, instead of silently using a
  later week's rate. The largest gap in the supplied ECB file is 5 days.

These rules are tested in `skills/fx-liquidity-stress/tests/test_skill.py`
(see [Tests](#tests)).

## Software, model and tested versions

- **WorkSwarm 0.2.7** — the agent platform the workflow ran in.
- **deepseek-v4-flash-0731** — the model that executed the workflow and the
  original packaging.
- **Python 3.9 or later** — standard library only; no third-party packages,
  no installs, no network at run time. Release 1.0.0 was tested with Python
  3.9.6 and 3.12; both give byte-identical CSV files. Commands below use
  `python3`; use your own interpreter name if it differs.
- **macOS** — the tested operating system.
- The FX snapshot input was derived from ECB reference rates (see
  `data/fx/SOURCE.md` for provenance, formulas and attribution terms).

## Input files, fields, units and sources

All paths are relative to `final-project/`.

| Input | File | Fields | Units / meaning | Source |
|---|---|---|---|---|
| Case | `data/ledgers/case_v1.json` (or a user case, e.g. the Skill's `examples/mini_case.json`) | `base_currency`; `foreign_currencies`; `window_start` (`YYYY-MM-DD`); `horizon_weeks`; `opening_balances`; `spread_per_side`; `partial_payments`; `late_penalty_rule`; `ledger_file`; `fixed_fee_usd` + `min_usd_buffer` (base USD) or `fixed_fee_base` + `min_base_buffer` | `spread_per_side` as a fraction; fee and buffer in base units | synthetic case prepared for the exercise |
| Ledger | `data/ledgers/ledger_v1.csv` (or `mini_case.csv`) | `id`; `kind` (`AR`/`AP`); `currency`; `amount`; `due_offset_days`; `counterparty`; `critical`; `late_penalty_annual` | `amount` in the row's currency; `due_offset_days` in days from `window_start`; penalty as annual fraction | synthetic |
| Rates | `data/fx/usd_cross_rates.csv` (or a constant-rate file) | `Date`; one `CCC_per_USD` column per currency | units of currency per 1 USD | derived from ECB euro reference rates (`data/fx/eurofxref-hist.zip`, `ecb_rates_filtered.csv`); see `data/fx/SOURCE.md` |

Rates are read as units of currency X per 1 USD; the mid rate of X per 1 base
is `X_per_USD ÷ base_per_USD`, with `USD_per_USD` = 1. Scenarios (receipts
only): S0 none, S1 receipts × 0.85, S2 receipt `due_offset_days` + 30, S3 =
S1 then S2. Receipts pushed beyond `7·horizon_weeks − 1` are outside the
horizon: listed, not simulated.

## How to start

Use the Skill `fx-liquidity-stress` (in `skills/fx-liquidity-stress/`) with a
JiuwenSwarm agent, or run it directly. All commands below run from inside the
Skill folder and use `-B` (no bytecode caches):

```text
cd skills/fx-liquidity-stress

python3 -B scripts/simulate.py \
  --case examples/mini_case.json \
  --rates examples/rates_constant.csv \
  --out <NEW-OUTPUT-FOLDER> \
  --priority FIFO --scenario S0

python3 -B scripts/audit.py \
  --case examples/mini_case.json \
  --rates examples/rates_constant.csv \
  --run <NEW-OUTPUT-FOLDER> \
  --expect-runs 2
```

With a JiuwenSwarm agent, open the Skill's `SKILL.md`: the procedure is
(a) check the inputs, (b) show the case and wait for the user's approval,
(c) run `simulate.py` into a **new** output folder, (d) run `audit.py` with
`--expect-runs`, (e) report the results only if the audit passes, otherwise
show the failure and stop. `--policy P1|P2`, `--priority FIFO|CRIT` and
`--scenario S0|S1|S2|S3` are independent filters; with no filter the engine
writes all 16 runs in one folder (use `--expect-runs 16` then). The output
folder must not already contain `journal.csv`, `weekly_balances.csv`,
`summary.csv` or `summary.md`.

To prepare your own rates file, `scripts/prepare_fx.py` turns a fresh ECB
`eurofxref-hist.zip` into `ecb_rates_filtered.csv` and `usd_cross_rates.csv`
plus `SOURCE.md` (stdlib only; run it on a machine with network access to the
ECB URL or a local cached zip).

## Small example and expected checks

The mini case (`examples/mini_case.json` + `mini_case.csv`) runs on constant
rates (EUR 0.90 and JPY 150 per USD) for 2 weeks. Run both policies with FIFO
and S0 as shown above, then audit with `--expect-runs 2`. The expected values
are in `examples/expected.md` (balances, ending value, spread, fees, tickets
and average idle foreign balance per run). P1's week-1 balance of USD 63,250.00
was checked by hand.

Expected checks of the packaged workflow:

- **C1 (mini case)** — both policies on constant rates; print balances and
  metrics; the user compares them with a hand calculation.
- **C2 (journal audit)** — `audit.py` passes sections (a)–(f) on all 16 runs.
- **C3 (accounting identity)** — ending value + penalties + spread + fees =
  opening value + receipts inside the horizon − payables, to 1e-9.
- **C7 (bad input refused)** — altered ledgers (unknown currency, negative
  amount, duplicate id, out-of-range offset) each error out and create no
  files.
- **C8 (no look-ahead)** — perturbing only rates dated after a week's decision
  day leaves all journal rows through that week byte-identical (same SHA-256)
  while later rows change.

## Output files

One set of four files covers all selected runs; `run_id` looks like
`P1-FIFO-S0`:

- `journal.csv` — one row per event (`receipt`, `payment`, `convert_sell`,
  `convert_buy`, `preconvert_buy`, `fee`, `deferral`, `penalty_accrual`) with
  run metadata, amounts, rates and invoice ids.
- `weekly_balances.csv` — closing balance per currency (base first) plus
  `total_base`, weeks 1..H.
- `summary.csv` — per-run metrics in base: `ending_value`, `fees_paid`,
  `spread_paid`, `tickets`, `penalties_accrued`, `late_invoices`,
  `critical_misses`, `unpaid_invoices`, `max_gap_CCC` per currency with
  payables, `max_gap_total`, `avg_idle_foreign`, `outside_horizon`.
- `summary.md` — human-readable run table, outside-horizon receipts,
  partial/zero pre-buys, and the words "synthetic ledger" and "real ECB
  reference rates".
- `AUDIT.json` (from `audit.py`) — pass/fail, per-section items and max
  difference, and the failure list.

`ending_value` = week-H closing balances at week-H mid rates minus outstanding
unpaid invoices (penalties included) at week-H mid rates. A funding gap of a
deferral is the missing amount at the mid rate, in base.

## How to verify the main result

Re-run the main case yourself, from `final-project/`, into a new folder:

```text
python3 -B scripts/simulate.py \
  --case data/ledgers/case_v1.json \
  --rates data/fx/usd_cross_rates.csv \
  --out <NEW-OUTPUT-FOLDER>

python3 -B scripts/audit.py \
  --case data/ledgers/case_v1.json \
  --rates data/fx/usd_cross_rates.csv \
  --run <NEW-OUTPUT-FOLDER> \
  --expect-runs 16
```

Confirm `AUDIT PASS`, and check that the new `journal.csv` has SHA-256
`8db4204cf772714ecdb299d2be05df8dd4e9d12c233fcdde15c0e086920d39a1`. The audit
recomputes every weekly balance, conversion leg and fee, payment and penalty,
rate date/rate used, summary metric, and weekly payment/deferral presence from
the inputs alone.

The eight FIFO runs of the saved run read as follows (from `summary.csv`,
rounded to 2 decimals):

| run_id | ending value | fees | spread | tickets | late invoices | largest total gap |
|---|---|---|---|---|---|---|
| P1-FIFO-S0 | 186462.76 | 440.00 | 1601.68 | 22 | 0 | 0.00 |
| P1-FIFO-S1 | 109064.07 | 440.00 | 1562.92 | 22 | 0 | 0.00 |
| P1-FIFO-S2 | 12911.19 | 420.00 | 1552.84 | 21 | 1 | 14419.85 |
| P1-FIFO-S3 | -39771.48 | 380.00 | 1340.23 | 19 | 4 | 61828.39 |
| P2-FIFO-S0 | 187192.12 | 280.00 | 1084.63 | 14 | 0 | 0.00 |
| P2-FIFO-S1 | 109716.13 | 280.00 | 1123.40 | 14 | 0 | 0.00 |
| P2-FIFO-S2 | 13674.16 | 340.00 | 1174.16 | 17 | 2 | 18509.58 |
| P2-FIFO-S3 | -38251.45 | 340.00 | 1051.72 | 17 | 4 | 38151.24 |

Also spot-check by hand, like the mini case: pick one run, recompute one
conversion (`X / r × (1 ± s)`), one fee, and one weekly balance from the
journal, and compare with `weekly_balances.csv` and `summary.csv`. For the
mini example, compare the generated numbers with
`skills/fx-liquidity-stress/examples/expected.md`.

## Tests

Two standard-library test suites cover the release. Each runs in a few
seconds and writes only to temporary folders.

```text
cd skills/fx-liquidity-stress
python3 -B -m unittest discover -s tests -v     # the Skill on its own

cd ../..                                      # back to final-project/
python3 -B -m unittest discover -s tests -v     # project-level release checks
```

- `skills/fx-liquidity-stress/tests/test_skill.py` ships inside the Skill. It
  reruns the mini example against `examples/expected.md` and checks the hand
  calculation; checks that a missing Monday quote moves that week to the next
  quoted day and still passes the audit; checks that a week with no quote is
  refused without writing files; and checks that a quote dated after a
  decision day never changes that week.
- `tests/test_release.py` reproduces both published journals byte for byte
  (main case and fresh case, with `AUDIT PASS`), checks the Easter Monday and
  1 May decision days of the fresh case, checks that the Skill's scripts and
  examples are identical to the project copies, and checks that no script
  contains a computer-specific path.

## Releases and verification

Each release is a Git tag (`v1.0.0`) with the Skill ZIP attached. The ZIP is
built from the tagged commit, not from a working folder, so it contains
exactly the tagged files:

```text
python3 scripts/build_release.py --ref v1.0.0
```

This writes `dist/fx-liquidity-stress-v1.0.0.zip` (top folder
`fx-liquidity-stress/`, with `SKILL.md`, `LICENSE`, `CHANGELOG.md`, scripts,
references, examples and tests) and prints its SHA-256 and a per-file manifest.
The build is reproducible: building the same tag again gives the same SHA-256.
Compare the printed SHA-256 with the one in the release notes before
importing the ZIP into JiuwenSwarm.

## Fresh case: a CNY exporter

A second approved case was run after the main case: a Chinese exporter that
reports in CNY, sells to US and European customers, and pays Japanese
suppliers in JPY and local bills in CNY. Inputs:
`outputs/fresh-run-2026-12-15/inputs/` (synthetic ledger, 21 rows, random seed
2023, drawn once; real ECB reference rates; 13 weeks from 2023-03-06).
Results: `outputs/fresh-run-2026-12-15/run/`.

Repeat it from `final-project/`, writing to a new folder:

```text
python3 -B skills/fx-liquidity-stress/scripts/simulate.py \
  --case outputs/fresh-run-2026-12-15/inputs/case_fresh_run.json \
  --rates data/fx/usd_cross_rates.csv \
  --out <NEW-OUTPUT-FOLDER>

python3 -B skills/fx-liquidity-stress/scripts/audit.py \
  --case outputs/fresh-run-2026-12-15/inputs/case_fresh_run.json \
  --rates data/fx/usd_cross_rates.csv \
  --run <NEW-OUTPUT-FOLDER> \
  --expect-runs 16
```

The new `journal.csv` must have SHA-256
`cb028ce1085dc2e0579107f5a04260a0c900f6c6719b63630bdaa70c979282d7`.

The eight FIFO runs of the saved run read as follows (from `summary.csv`, in
CNY, rounded to 2 decimals):

| run_id | ending value | fees | spread | tickets | late invoices | unpaid invoices | penalties | largest total gap |
|---|---|---|---|---|---|---|---|---|
| P1-FIFO-S0 | 851953.49 | 2380.00 | 13295.71 | 17 | 0 | 0 | 0.00 | 0.00 |
| P1-FIFO-S1 | 459167.68 | 2380.00 | 12112.21 | 17 | 2 | 0 | 1089.90 | 207343.80 |
| P1-FIFO-S2 | -27566.62 | 1960.00 | 10655.62 | 14 | 4 | 1 | 4479.65 | 277437.93 |
| P1-FIFO-S3 | -283646.59 | 1680.00 | 8445.36 | 12 | 4 | 2 | 5386.14 | 476049.01 |
| P2-FIFO-S0 | 917855.05 | 140.00 | 1043.45 | 1 | 10 | 10 | 19184.30 | 1368691.57 |
| P2-FIFO-S1 | 516936.37 | 140.00 | 1043.45 | 1 | 10 | 10 | 19184.30 | 1368691.57 |
| P2-FIFO-S2 | 20698.89 | 140.00 | 1043.45 | 1 | 10 | 10 | 19184.30 | 1368691.57 |
| P2-FIFO-S3 | -245646.37 | 140.00 | 1043.45 | 1 | 10 | 10 | 19184.30 | 1368691.57 |

Finding: P2 ends higher than P1 in every scenario, but it leaves 10 of 12
bills unpaid (FIFO). P2 never sells foreign receipts. This company earns USD
and EUR but pays JPY and CNY, so P2 runs down to the CNY buffer in week 1 and
then holds USD and EUR it cannot use. In S0, P2's lead of 65,901.56 CNY is
70,593.60 of rate movement on the currencies it held and the bills it did not
pay, plus 14,492.26 of saved spread and fees, minus 19,184.30 of penalties.
Ending value alone is therefore misleading, and P2 as defined here does not
suit this company.

## Failures found and limitations

Failures found during the review:

- An early simulator was rejected: its conversation had not received the
  rules, so it invented its own checks and reported PASS.
- The rebuilt simulator multiplied by the rate instead of dividing when
  valuing foreign balances. It marked an average idle balance of 2,700 as
  correct; a hand-worked sheet gave 3,333.33.
- The accepted simulator was overwritten when the wrong prompt was sent. A
  hash check found it and the exact version was restored.
- The first audit passed its own test but missed 8 of 13 errors planted by the
  reviewer. It was then extended with rules A1 to A7.

### What the checks catch

- Bad ledger inputs are refused: unknown currency, non-positive amount,
  duplicate id, and out-of-range `due_offset_days` each produce a clear error
  and create no files.
- Altered outputs are detected: deleting a receipt row, dropping a run,
  flipping a payment sign, altering a rate date or a rate used, or changing a
  receipt amount each makes `audit.py` fail with a concrete difference
  (balance, total_base, ending value, or receipt match).

Limitations (also stated in the Skill):

- Weekly grid: each week settles on one decision day, receipts before bills,
  so the results do not establish daily liquidity or payment by individual
  due dates (see "Read this first" above).
- The ledger is synthetic; it is a teaching input, not real cash-flow data.
- ECB reference rates are reference values, not tradable quotes; conversions
  are illustrative, not executable prices.
- Results cover two synthetic ledgers, each over one 13-week window.
- P2 never sells foreign currency, so it can leave bills unpaid when receipts
  and bills are in different currencies.
- Receipts after the last week are outside the horizon and are listed, not
  simulated.
- The audit checks the arithmetic, not whether the simulator followed the
  policy rules.

## Reused work, AI assistance, license and attribution

- The scripts (`scripts/simulate.py`, `scripts/audit.py`,
  `scripts/prepare_fx.py`) are reused verbatim in the Skill; they were written
  by WorkSwarm under the author's prompts and approvals.
- Claude (Anthropic) helped write the specification and prompts and reviewed
  the code.
- Release 1.0.0 (timing documentation, the missing-quote guard in
  `simulate.py`, the portable interpreter in `checks_run.py`, the corrected
  hand check, tests, changelog and release script) was written by Claude
  (Anthropic) and reviewed and approved by the author.
- The packaged Skill (`skills/fx-liquidity-stress/`) is a generalization of the
  reviewed workflow: no frozen hashes and no project results inside it, so it
  can be run on a new case.
- This repository is a fork of the course tutorial repository.
- ECB data and reuse terms are documented in `data/fx/SOURCE.md`; the ECB must
  be cited as the source when its information is reproduced.
- Teaching materials and code are available under the Apache License 2.0 (see
  the repository `LICENSE`). Third-party financial data remains subject to its
  sources' terms.

## Folder guide

```text
final-project/
├── README.md                  this file
├── data/
│   ├── fx/                    ECB snapshot, USD crosses, SOURCE.md
│   └── ledgers/               case_v1.json, ledger_v1.csv, mini_case files
├── docs/
│   └── run2_spec.md           the reviewed Run 2 specification
├── scripts/                   reviewed engine, audit, FX-prep and check scripts
├── outputs/
│   ├── run2-2026-11-17/       saved run results, AUDIT.json, checks/ (C1-C8, gate2)
│   └── fresh-run-2026-12-15/  approved CNY-exporter case: inputs/, run/ (all 16 runs)
└── skills/
    └── fx-liquidity-stress/   the reusable Skill
        ├── SKILL.md           how another user runs the workflow
        ├── LICENSE            Apache License 2.0
        ├── CHANGELOG.md       release history
        ├── scripts/           verbatim copies of the three scripts
        ├── references/rules.md  spec sections 2-7 + audit A1-A7 in general form
        ├── examples/          mini case inputs, constant rates, expected.md
        └── tests/             test_skill.py, shipped with the Skill
```

Also: `tests/test_release.py` (project-level release checks) and
`scripts/build_release.py` (builds the release ZIP into `dist/`, which Git
ignores).

Notes on the folder contents:

- `data/ledgers/ledger_v1_rejected.csv` is a rejected draft and is not used.
- `docs/run2_spec.md` and the saved outputs are kept as the original review
  record; they still show the commands and paths used at the time.
- `outputs/run2-2026-11-17/checks/gate2/failproof/`, `checks/gate2-r2/tampered/`,
  `checks/c7/` and `checks/c7-r2/` contain deliberately wrong files.
- The folder `run2-2026-11-17` keeps its planned name; the runs were executed
  on 14 Dec 2026.
- `summary.md` always says "real ECB reference rates", but the C1 and C3
  checks use constant test rates.
- `scripts/checks_run.py` runs the engine with the same Python that runs it,
  so it works on any computer. It writes into `outputs/run2-2026-11-17/checks/`;
  run it on a copy of the folder if you want to keep the saved checks
  unchanged.
