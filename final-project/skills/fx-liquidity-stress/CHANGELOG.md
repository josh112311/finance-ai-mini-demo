# Changelog

All notable changes to the `fx-liquidity-stress` Skill. Versions follow
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-22

First tagged release. Results for every published case are unchanged:
the main case journal still has SHA-256 `8db4204c…d39a1` and the fresh CNY
case journal `cb028ce1…282d7`.

### Changed

- `simulate.py` now stops with `ERROR: no rate date in week k` when the rates
  file has no quote inside a week, and writes no files. Earlier versions
  silently used the next available quote, which could belong to a later week.
  No supplied input is affected: the largest gap in the ECB file is 5 days.
  The script's SHA-256 changes from `c08a9c9f…` to `220b6da6…`; `audit.py`
  and `prepare_fx.py` are unchanged.
- Commands use `python3` (Python 3.9 or later) instead of `python3.12`.

### Added

- Weekly timing assumptions, stated prominently in `SKILL.md`, the project
  README and `references/rules.md`: each week settles on one decision day,
  receipts before bills, so results do not establish daily liquidity or
  payment by individual due dates.
- The holiday quote convention: when a week's first day has no quote, the
  next quoted day of the same week is used (for example Easter Monday
  10 April 2023 moves to Tuesday 11 April).
- `tests/test_skill.py`: reruns the example against `examples/expected.md`,
  checks the hand calculation, the holiday move, the refusal of a week with
  no quote, and that a quote dated after a decision day is never used.
- `LICENSE` (Apache License 2.0) inside the Skill, and `license` and
  `metadata.version` in the `SKILL.md` header.

### Fixed

- `examples/expected.md`: the hand check's intermediate balance is
  USD 68,842.22, not 62,842.22 (two places). The final USD 63,250.00 was
  already correct.
- Project only (not in the Skill): `scripts/checks_run.py` ran the engine with
  a computer-specific Python path; it now uses the interpreter that runs it.

## [0.1.0] - 2026-12-15

Course submission, commit `05d6b92` (untagged): the reviewed engine,
independent audit, FX preparation script, mini example and Skill package.
