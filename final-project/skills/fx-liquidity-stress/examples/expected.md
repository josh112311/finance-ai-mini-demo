# Expected results for the mini case (C1-style check)

Run the Skill on `mini_case.json` with the constant rates file
`rates_constant.csv` for both policies, FIFO priority and scenario S0:

```text
python3.12 -B scripts/simulate.py \
  --case examples/mini_case.json \
  --rates examples/rates_constant.csv \
  --out <NEW-OUTPUT-FOLDER> \
  --priority FIFO --scenario S0

python3.12 -B scripts/audit.py \
  --case examples/mini_case.json \
  --rates examples/rates_constant.csv \
  --run <NEW-OUTPUT-FOLDER> \
  --expect-runs 2
```

The run should produce exactly two runs, `P1-FIFO-S0` and `P2-FIFO-S0`, and the
audit should pass with `--expect-runs 2`. The numbers below are the expected
values, taken from the saved C1-R2 check of the reviewed workflow. Compare the
generated `summary.csv` and `weekly_balances.csv` with them.

## Weekly balances (from `weekly_balances.csv`)

| run_id | week | date | USD | EUR | JPY | total_base |
|---|---|---|---|---|---|---|
| P1-FIFO-S0 | 1 | 2025-01-06 | 63250.0 | 0.0 | 0.0 | 63250.0 |
| P1-FIFO-S0 | 2 | 2025-01-13 | 56543.333333333336 | 0.0 | 0.0 | 56543.333333333336 |
| P2-FIFO-S0 | 1 | 2025-01-06 | 56636.666666666664 | 6000.0 | 0.0 | 63303.33333333333 |
| P2-FIFO-S0 | 2 | 2025-01-13 | 56636.666666666664 | 0.0 | 0.0 | 56636.666666666664 |

## Summary metrics (from `summary.csv`)

| metric | P1-FIFO-S0 | P2-FIFO-S0 |
|---|---|---|
| ending_value | 56543.333333333336 | 56636.666666666664 |
| spread_paid | 63.33333333333121 | 9.999999999999545 |
| fees_paid | 60.0 | 20.0 |
| tickets | 3 | 1 |
| penalties_accrued | 0.0 | 0.0 |
| avg_idle_foreign | 0.0 | 3333.333333333333 |

## Hand check

P1's week-1 balance of **USD 63,250.00** was checked by hand:

- opening USD 50,000.00 + USD 10,000.00 receipt = 60,000.00;
- EUR 8,000.00 receipt sold at 0.9 EUR per USD with 0.003 spread:
  8,000 / 0.9 × (1 − 0.003) = 8,862.22 (rounded);
- minus the USD 20.00 fee on that sell: 60,000.00 + 8,862.22 − 20.00 =
  62,842.22 before week-1 buying;
- buy EUR 5,000.00 at 0.9 with 0.003 spread and USD 20.00 fee:
  5,000 / 0.9 × 1.003 = 5,572.22 (rounded), plus 20.00 fee;
- closing week-1 USD = 62,842.22 − 5,572.22 − 20.00 = 63,250.00.

The audit checks the arithmetic, not whether the policy rules were followed;
compare these expected values with the run output before reporting.
