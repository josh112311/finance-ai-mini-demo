"""Project-level release checks for final-project/.

Run from final-project/:

    python3 -B -m unittest discover -s tests -v

Standard library only. Runs write to temporary folders; saved outputs are
only read. The Skill's own tests live in skills/fx-liquidity-stress/tests/.
"""
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "fx-liquidity-stress"
RATES = ROOT / "data" / "fx" / "usd_cross_rates.csv"
MAIN_CASE = ROOT / "data" / "ledgers" / "case_v1.json"
MAIN_SAVED = ROOT / "outputs" / "run2-2026-11-17"
FRESH_CASE = ROOT / "outputs" / "fresh-run-2026-12-15" / "inputs" / "case_fresh_run.json"
FRESH_SAVED = ROOT / "outputs" / "fresh-run-2026-12-15" / "run"
MAIN_JOURNAL_SHA = "8db4204cf772714ecdb299d2be05df8dd4e9d12c233fcdde15c0e086920d39a1"
FRESH_JOURNAL_SHA = "cb028ce1085dc2e0579107f5a04260a0c900f6c6719b63630bdaa70c979282d7"
VERSION = "1.0.0"


def run(*args):
    return subprocess.run([sys.executable, "-B"] + [str(a) for a in args],
                          capture_output=True, text=True, cwd=str(ROOT))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def in_git_checkout():
    if shutil.which("git") is None:
        return False
    probe = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"],
                           capture_output=True, text=True, cwd=str(ROOT))
    return probe.returncode == 0


class ReleaseTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def reproduce(self, scripts, case, saved, journal_sha):
        out = Path(self.tmp.name) / "run"
        result = run(scripts / "simulate.py", "--case", case, "--rates", RATES, "--out", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sha256(out / "journal.csv"), journal_sha)
        self.assertEqual(sha256(out / "journal.csv"), sha256(saved / "journal.csv"))
        for name in ("weekly_balances.csv", "summary.csv"):
            self.assertEqual((out / name).read_bytes(), (saved / name).read_bytes(), name)
        result = run(scripts / "audit.py", "--case", case, "--rates", RATES,
                     "--run", out, "--expect-runs", "16")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("AUDIT PASS", result.stdout)

    def test_main_case_reproduces_published_results(self):
        self.reproduce(ROOT / "scripts", MAIN_CASE, MAIN_SAVED, MAIN_JOURNAL_SHA)

    def test_fresh_case_reproduces_published_results(self):
        self.reproduce(SKILL / "scripts", FRESH_CASE, FRESH_SAVED, FRESH_JOURNAL_SHA)

    def test_fresh_case_holiday_weeks(self):
        """Easter Monday 2023 (week 6) and 1 May 2023 (week 9) move to Tuesday."""
        start = date(2023, 3, 6)
        moved = {6: "2023-04-11", 9: "2023-05-02"}
        lines = (FRESH_SAVED / "weekly_balances.csv").read_text(encoding="utf-8").splitlines()[1:]
        for line in lines:
            week, day = int(line.split(",")[1]), line.split(",")[2]
            monday = (start + timedelta(days=7 * (week - 1))).isoformat()
            self.assertEqual(day, moved.get(week, monday), line)

    def test_skill_copies_match_project(self):
        pairs = [(SKILL / "scripts" / n, ROOT / "scripts" / n)
                 for n in ("simulate.py", "audit.py", "prepare_fx.py")]
        pairs += [(SKILL / "examples" / n, ROOT / "data" / "ledgers" / n)
                  for n in ("mini_case.json", "mini_case.csv")]
        for copy, original in pairs:
            self.assertEqual(copy.read_bytes(), original.read_bytes(), copy.name)

    def test_no_computer_specific_paths(self):
        # Built from pieces so this file does not match its own pattern.
        pattern = re.compile("|".join(["/opt/" + "homebrew", "/usr/local/bin/" + "python",
                                       "/" + "Users/", "/" + "home/"]))
        files = list((ROOT / "scripts").glob("*.py")) + list((ROOT / "tests").glob("*.py"))
        files += [p for p in SKILL.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        files += [ROOT / "README.md"]
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(pattern.search(text), str(path.relative_to(ROOT)))

    def test_version_is_consistent(self):
        skill_md = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(skill_md, r'\nmetadata:\n  version: "%s"\n' % re.escape(VERSION))
        self.assertIn("## [%s]" % VERSION, (SKILL / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertIn("Version %s" % VERSION, (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn("Apache License", (SKILL / "LICENSE").read_text(encoding="utf-8"))

    @unittest.skipUnless(in_git_checkout(), "needs git and a Git checkout")
    def test_release_zip_is_reproducible_and_tracked_only(self):
        builds = []
        for name in ("a", "b"):
            out = Path(self.tmp.name) / name
            result = run(ROOT / "scripts" / "build_release.py", "--ref", "HEAD", "--out", out)
            if "metadata.version" in result.stderr or "missing from the Skill" in result.stderr:
                self.skipTest("HEAD predates release 1.0.0: " + result.stderr.strip())
            self.assertEqual(result.returncode, 0, result.stderr)
            builds.append(next(out.glob("*.zip")))
        self.assertEqual(builds[0].read_bytes(), builds[1].read_bytes())
        tracked = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD", "--", "skills/fx-liquidity-stress"],
            capture_output=True, text=True, cwd=str(ROOT)).stdout.split()
        with zipfile.ZipFile(builds[0]) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
        expected = ["fx-liquidity-stress/" + p[len("skills/fx-liquidity-stress/"):] for p in tracked]
        self.assertEqual(sorted(names), sorted(expected))


if __name__ == "__main__":
    unittest.main()
