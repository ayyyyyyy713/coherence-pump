"""Tests for prefix_baseline_attribution (pack-side only). Run:
python -m unittest test_prefix_baseline_attribution   (from pack_side/)

Broken-input cases copy pack_side/ and harness/ into a temporary directory
outside the repository and change only the copy.
"""

from __future__ import annotations

import ast
import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import open_row_residual_structure as ors
import prefix_baseline_attribution as pba
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LEDGER = REPO / "harness" / "136" / "ledger.csv"

BASELINES = {
    "n20-ov0": 167659,
    "n20-ov4": 54033,
    "n30-ov0": 156292,
    "n30-ov4": 669141,
    "n40-ov0": 441800,
    "n40-ov4": 2771003,
}


def _cli(*args, cwd=HERE):
    return subprocess.run([sys.executable, "prefix_baseline_attribution.py", *args], cwd=cwd,
                          capture_output=True, text=True)


class TestLiveReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = pba.build_report(LEDGER)
        cls.rows = {r["instance"]: r for r in cls.rec["suffix_rows"]}

    def test_totals(self):
        r = self.rec
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual(r["format"], "pack-side.prefix-baseline-attribution.v0")
        self.assertEqual((r["rows"], r["closed"], r["held"], r["open"]), (97, 41, 0, 56))
        self.assertEqual((r["perturbed_suffix_rows"], r["open_suffix_rows"], r["closed_suffix_rows"]),
                         (36, 30, 6))
        self.assertEqual(r["attribution_counts"],
                         {"prefix_attributed": 18, "prefix_plus_suffix_excess": 12, "closed": 6})
        self.assertEqual(sum(r["attribution_counts"].values()), 36)

    def test_six_recorded_baselines(self):
        got = {b["group"]: b["fallback_charge"] for b in self.rec["prefix_baselines"]}
        self.assertEqual(got, BASELINES)
        self.assertEqual(len(self.rec["prefix_baselines"]), 6)
        self.assertEqual(self.rec["baseline_provenance"]["taken_as"],
                         "taken as recorded; no solver was rerun")
        self.assertEqual(self.rec["baseline_provenance"]["solver_source"],
                         "zizorobotics/pvsnp @ 070b971")

    def test_row_arithmetic(self):
        self.assertEqual(len(self.rec["suffix_rows"]), 36)
        for r in self.rec["suffix_rows"]:
            self.assertEqual(r["prefix_baseline_charge"], BASELINES[r["group"]], r["instance"])
            self.assertEqual(r["diff"], r["row_charge"] - r["prefix_baseline_charge"], r["instance"])
            num, den = (int(x) for x in r["ratio"].split("/"))
            self.assertEqual(num * r["prefix_baseline_charge"], den * r["row_charge"], r["instance"])
            if r["open_or_closed"] == "closed":
                self.assertEqual(r["attribution"], "closed")
            elif r["diff"] == 0:
                self.assertEqual(r["attribution"], "prefix_attributed")
            else:
                self.assertGreater(r["diff"], 0)
                self.assertEqual(r["attribution"], "prefix_plus_suffix_excess")

    def test_prefix_attributed_rows(self):
        rows = [r for r in self.rec["suffix_rows"] if r["attribution"] == "prefix_attributed"]
        self.assertEqual(len(rows), 18)
        self.assertEqual(sorted({r["group"] for r in rows}), ["n20-ov0", "n30-ov0", "n40-ov0"])
        for r in rows:
            self.assertEqual((r["diff"], r["ratio"], r["open_or_closed"]), (0, "1/1", "open"))
        for g in ("n20-ov0", "n30-ov0", "n40-ov0"):
            members = [r for r in rows if r["group"] == g]
            self.assertEqual(len(members), 6)
            self.assertEqual(sorted({r["perturbation"] for r in members}), ["drop", "flip", "rename"])
            self.assertEqual(len({r["row_charge"] for r in members}), 1)

    def test_excess_rows_and_ratio_range(self):
        rows = [r for r in self.rec["suffix_rows"] if r["attribution"] == "prefix_plus_suffix_excess"]
        self.assertEqual(len(rows), 12)
        self.assertEqual(sorted({r["group"] for r in rows}), ["n30-ov4", "n40-ov4"])
        self.assertEqual(self.rec["excess_ratio_min"], "902423/669141")
        self.assertEqual(self.rec["excess_ratio_max"], "90281/60831")
        self.assertEqual(self.rows["suffix-rename-n30-ov4-0"]["ratio"], "902423/669141")
        self.assertEqual(self.rows["suffix-flip-n30-ov4-0"]["ratio"], "90281/60831")
        self.assertEqual(self.rec["excess_sum"], 7721590)
        n30 = [r["diff"] for r in rows if r["group"] == "n30-ov4"]
        n40 = [r["diff"] for r in rows if r["group"] == "n40-ov4"]
        self.assertEqual((min(n30), max(n30)), (233282, 323950))
        self.assertEqual((min(n40), max(n40)), (975960, 1008734))

    def test_closed_suffix_rows(self):
        rows = [r for r in self.rec["suffix_rows"] if r["attribution"] == "closed"]
        self.assertEqual(len(rows), 6)
        self.assertEqual({r["group"] for r in rows}, {"n20-ov4"})
        for r in rows:
            self.assertLessEqual(r["row_charge"], 100000)
            self.assertGreater(r["diff"], 0)

    def test_partition_matches_open_row_report(self):
        a1 = ors.build_report(LEDGER)
        a1_open_suffix = sorted(r["instance"] for r in a1["open_rows"]
                                if r["family"] in pba.PERTURBED_FAMILIES)
        mine = sorted(r["instance"] for r in self.rec["suffix_rows"] if r["open_or_closed"] == "open")
        self.assertEqual(mine, a1_open_suffix)
        self.assertEqual(len(a1_open_suffix), 30)
        self.assertTrue(self.rec["open_suffix_instances_match_open_rows"])
        split = [r for r in self.rec["suffix_rows"]
                 if r["attribution"] in ("prefix_attributed", "prefix_plus_suffix_excess")]
        self.assertEqual(sorted(r["instance"] for r in split), a1_open_suffix)

    def test_charge_sums(self):
        self.assertEqual(self.rec["suffix_row_charge_sum"], 33506170)
        self.assertEqual(self.rec["suffix_baseline_charge_sum"], 25559568)


class TestCli(unittest.TestCase):
    def test_text_and_json_exit_0(self):
        for args in ([], ["--json"]):
            p = _cli(*args)
            self.assertEqual(p.returncode, 0, p.stderr)
        p = _cli()
        self.assertIn("perturbed suffix rows: 36  open: 30  closed: 6", p.stdout)
        self.assertIn("attribution: prefix_attributed 18  prefix_plus_suffix_excess 12  closed 6",
                      p.stdout)
        self.assertIn("taken as recorded; no solver was rerun", p.stdout)

    def test_json_repeat_runs_byte_identical(self):
        outs = [_cli("--json").stdout for _ in range(3)]
        self.assertEqual(len(set(outs)), 1)
        self.assertTrue(json.loads(outs[0])["ok"])

    def test_text_repeat_runs_byte_identical(self):
        self.assertEqual(_cli().stdout, _cli().stdout)

    def test_unknown_argument_exits_2(self):
        self.assertEqual(_cli("--no-such").returncode, 2)

    def test_writes_nothing(self):
        before = sorted(p.name for p in HERE.iterdir())
        _cli("--json")
        self.assertEqual(sorted(p.name for p in HERE.iterdir()), before)


class _CopyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="prefix-baseline-")
        self.repo = Path(self._tmp.name) / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(REPO / "pack_side", self.repo / "pack_side", ignore=ignore)
        shutil.copytree(REPO / "harness", self.repo / "harness", ignore=ignore)
        self.pack = self.repo / "pack_side"
        self.ledger = self.repo / "harness" / "136" / "ledger.csv"

    def tearDown(self):
        self._tmp.cleanup()

    def rows(self):
        with self.ledger.open(newline="", encoding="utf-8") as fh:
            return list(csv.reader(fh))

    def write_rows(self, rows):
        with self.ledger.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh, lineterminator="\n").writerows(rows)

    def target_fails_closed(self):
        p = _cli("--ledger", str(self.ledger), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial", p.stderr)


class TestFailClosed(_CopyCase):
    def test_copy_passes(self):
        p = _cli("--ledger", str(self.ledger), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_missing_ledger(self):
        self.ledger.unlink()
        self.target_fails_closed()

    def test_bad_header(self):
        rows = self.rows()
        rows[0][1] = "fam"
        self.write_rows(rows)
        self.target_fails_closed()

    def test_non_integer_charge(self):
        rows = self.rows()
        col = rows[0].index("fallback_charge")
        rows[2][col] = "many"
        self.write_rows(rows)
        self.target_fails_closed()

    def test_duplicate_instance(self):
        rows = self.rows()
        rows[4][0] = rows[3][0]
        self.write_rows(rows)
        self.target_fails_closed()

    def test_unexpected_suffix_name(self):
        rows = self.rows()
        target = next(r for r in rows[1:] if r[0] == "suffix-flip-n20-ov0-0")
        target[0] = "suffix-flip-n20-0"
        self.write_rows(rows)
        self.target_fails_closed()

    def test_open_row_below_baseline(self):
        rows = self.rows()
        col = rows[0].index("fallback_charge")
        target = next(r for r in rows[1:] if r[0] == "suffix-flip-n30-ov0-0")
        target[col] = "150000"
        self.write_rows(rows)
        self.target_fails_closed()


class TestSeparateVerifier(_CopyCase):
    def failed(self):
        return [c for c in vpc.check_prefix_baseline(self.pack, self.ledger).items if not c["ok"]]

    def test_live_passes(self):
        items = vpc.check_prefix_baseline(HERE, LEDGER).items
        self.assertEqual(len(items), 31)
        self.assertTrue(all(c["ok"] and c["claim"] == "C23" for c in items))

    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def edit_target(self, old, new):
        path = self.pack / "prefix_baseline_attribution.py"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_tampered_baseline_rejected(self):
        self.edit_target('("prefix-only-n30-ov4", 128, "UNSAT", "UNSAT", 669141),',
                         '("prefix-only-n30-ov4", 128, "UNSAT", "UNSAT", 669142),')
        self.assertTrue(self.failed())

    def test_tampered_diff_rejected(self):
        self.edit_target('"diff": diff,', '"diff": diff + 1,')
        failed = self.failed()
        self.assertTrue(any("suffix_rows" in c["check"] for c in failed), failed)

    def test_tampered_bucket_rejected(self):
        self.edit_target('bucket = "prefix_attributed"', 'bucket = "prefix_plus_suffix_excess"')
        self.assertTrue(self.failed())

    def test_target_crash_rejected(self):
        (self.pack / "prefix_baseline_attribution.py").write_text("raise SystemExit(3)\n",
                                                                   encoding="utf-8")
        self.assertTrue(self.failed())

    def test_changed_ov0_charge_moves_attribution(self):
        rows = self.rows()
        col = rows[0].index("fallback_charge")
        target = next(r for r in rows[1:] if r[0] == "suffix-flip-n40-ov0-0")
        target[col] = str(int(target[col]) + 9)
        self.write_rows(rows)
        rec = pba.build_report(self.ledger)
        self.assertEqual(rec["attribution_counts"]["prefix_attributed"], 17)
        self.assertEqual(rec["attribution_counts"]["prefix_plus_suffix_excess"], 13)
        failed = self.failed()
        self.assertTrue(any(c["check"] == "recomputed attribution counts" for c in failed), failed)

    def test_verifier_does_not_import_target(self):
        tree = ast.parse((HERE / "verify_pack_computations.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        self.assertNotIn("prefix_baseline_attribution", names)
        self.assertNotIn("open_row_residual_structure", names)


if __name__ == "__main__":
    unittest.main()
