"""Tests shipped with the fx-liquidity-stress Skill.

Run from the Skill folder:

    python3 -B -m unittest discover -s tests -v

Standard library only. Every run writes to a temporary folder that is removed
afterwards; the Skill's own files are only read.
"""
import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
SIMULATE = SKILL / "scripts" / "simulate.py"
AUDIT = SKILL / "scripts" / "audit.py"
CASE = SKILL / "examples" / "mini_case.json"
RATES = SKILL / "examples" / "rates_constant.csv"
EXPECTED = SKILL / "examples" / "expected.md"
OUTPUT_FILES = ("journal.csv", "weekly_balances.csv", "summary.csv")


def run(script, *args):
    return subprocess.run([sys.executable, "-B", str(script)] + [str(a) for a in args],
                          capture_output=True, text=True, cwd=str(SKILL))


def simulate(rates, out):
    return run(SIMULATE, "--case", CASE, "--rates", rates, "--out", out,
               "--priority", "FIFO", "--scenario", "S0")


def audit(rates, out):
    return run(AUDIT, "--case", CASE, "--rates", rates, "--run", out,
               "--expect-runs", "2")


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write_rates(path, dates, overrides=None):
    """Copy the constant example rates onto the given dates.

    overrides maps a date to {column: value} for that row only.
    """
    rows = read_csv(RATES)
    header = list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for d in dates:
            row = dict(rows[0], Date=d)
            row.update((overrides or {}).get(d, {}))
            w.writerow([row[h] for h in header])


def markdown_table(text, heading):
    """Rows of the first table after a '## heading' line, as lists of cells."""
    section = text.split("## " + heading, 1)[1].split("\n## ", 1)[0]
    lines = [ln for ln in section.splitlines() if ln.startswith("|")]
    rows = [[c.strip() for c in ln.strip("|").split("|")] for ln in lines]
    return rows[0], [r for r in rows[2:]]


class SkillTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name) / "base"
        result = simulate(RATES, cls.base)
        if result.returncode != 0:
            raise RuntimeError("example run failed: " + result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def new_dir(self, name):
        return Path(self.tmp.name) / name

    def assert_same_numbers(self, expected, actual, label):
        self.assertAlmostEqual(float(expected), float(actual), delta=1e-6, msg=label)

    def test_example_matches_expected_md(self):
        """The packaged example reproduces examples/expected.md and passes the audit."""
        text = EXPECTED.read_text(encoding="utf-8")
        header, rows = markdown_table(text, "Weekly balances")
        actual = {(r["run_id"], r["week"]): r
                  for r in read_csv(self.base / "weekly_balances.csv")}
        self.assertEqual(len(actual), len(rows))
        for row in rows:
            exp = dict(zip(header, row))
            got = actual[(exp["run_id"], exp["week"])]
            self.assertEqual(exp["date"], got["date"])
            for col in ("USD", "EUR", "JPY", "total_base"):
                self.assert_same_numbers(exp[col], got[col], (exp["run_id"], exp["week"], col))

        header, rows = markdown_table(text, "Summary metrics")
        summary = {r["run_id"]: r for r in read_csv(self.base / "summary.csv")}
        for row in rows:
            for run_id, value in zip(header[1:], row[1:]):
                self.assert_same_numbers(value, summary[run_id][row[0]], (run_id, row[0]))

        result = audit(RATES, self.base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("AUDIT PASS", result.stdout)

    def test_hand_check_in_expected_md(self):
        """The hand calculation in expected.md is internally correct and matches the engine."""
        after_sell = 50000 + 10000 + 8000 / 0.9 * (1 - 0.003) - 20
        closing = after_sell - 5000 / 0.9 * (1 + 0.003) - 20
        hand_check = EXPECTED.read_text(encoding="utf-8").split("## Hand check", 1)[1]
        self.assertEqual(hand_check.count("{:,.2f}".format(after_sell)), 2)
        self.assertIn("{:,.2f}".format(closing), hand_check)
        week1 = [r for r in read_csv(self.base / "weekly_balances.csv")
                 if r["run_id"] == "P1-FIFO-S0" and r["week"] == "1"][0]
        self.assertAlmostEqual(float(week1["USD"]), closing, delta=1e-6)

    def test_holiday_monday_moves_to_next_quoted_day(self):
        """A Monday without a quote moves that week to the next quoted day."""
        rates, out = self.new_dir("holiday.csv"), self.new_dir("holiday")
        write_rates(rates, ["2025-01-06", "2025-01-14"])  # Monday 13 January missing
        result = simulate(rates, out)
        self.assertEqual(result.returncode, 0, result.stderr)

        for row in read_csv(out / "weekly_balances.csv"):
            self.assertEqual(row["date"], {"1": "2025-01-06", "2": "2025-01-14"}[row["week"]])
        for row in read_csv(out / "journal.csv"):
            if row["week"] == "2":
                self.assertEqual((row["date"], row["rate_date"]), ("2025-01-14", "2025-01-14"))

        # Only the date moves: every amount equals the run with a Monday quote.
        strip = lambda rows: [{k: v for k, v in r.items() if k not in ("date", "rate_date")}
                              for r in rows]
        for name in ("journal.csv", "weekly_balances.csv"):
            self.assertEqual(strip(read_csv(self.base / name)), strip(read_csv(out / name)))

        result = audit(rates, out)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("AUDIT PASS", result.stdout)

    def test_week_without_quote_is_refused(self):
        """A week with no quote stops the engine before it writes anything."""
        rates, out = self.new_dir("gap.csv"), self.new_dir("gap")
        write_rates(rates, ["2025-01-06", "2025-01-21"])  # nothing from 13 to 19 January
        result = simulate(rates, out)
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stderr, r"ERROR: no rate date in week 2 \(2025-01-13 to 2025-01-19\)")
        self.assertFalse(out.exists())

    def test_quote_after_decision_day_is_not_used(self):
        """A quote dated between two decision days never changes the results."""
        rates, out = self.new_dir("later.csv"), self.new_dir("later")
        write_rates(rates, ["2025-01-06", "2025-01-08", "2025-01-13"],
                    {"2025-01-08": {"EUR_per_USD": "0.5", "JPY_per_USD": "100"}})
        result = simulate(rates, out)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in OUTPUT_FILES:
            self.assertEqual((self.base / name).read_bytes(), (out / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
