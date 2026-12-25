"""Tests for open_row_residual_structure (pack-side only). Run:
python -m unittest test_open_row_residual_structure   (from pack_side/)

Broken-input cases copy pack_side/ and harness/ into a temporary directory
outside the repository and change only the copy.
"""

from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import open_row_residual_structure as ors
import residual_ledger as rl
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LEDGER = REPO / "harness" / "136" / "ledger.csv"

FAMILIES = {
    "mod3-tseitin/unbalanced": (4, 127981, 155761, 1593607, 2033110),
    "random3sat/4.26": (22, 102905, 2751055.5, 102030113, 205908526),
    "suffix/drop-clause": (10, 156292, 441800, 3763043, 10966322),
    "suffix/flip-literal": (10, 156292, 441800, 3779737, 11076642),
    "suffix/rename-to-fresh": (10, 156292, 441800, 3750003, 10913996),
}


def _cli(*args, cwd=HERE):
    return subprocess.run([sys.executable, "open_row_residual_structure.py", *args], cwd=cwd,
                          capture_output=True, text=True)


class TestLiveReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = ors.build_report(LEDGER)

    def test_totals(self):
        r = self.rec
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual((r["rows"], r["closed"], r["held"], r["open"]), (97, 41, 0, 56))
        self.assertEqual(r["declared_bound"], 100000)
        self.assertEqual(r["open_charge_sum"], 240898596)
        self.assertEqual(len(r["open_rows"]), 56)
        self.assertEqual(r["format"], "pack-side.open-row-residual-structure.v0")

    def test_open_rows_are_the_specializer_open_rows(self):
        import residual_dual_specialize as rds
        run = rds.specialize_ledger(rl.load_ledger(LEDGER))
        want = sorted(e.key for e in run.specialized.residual if e.state == "open")
        self.assertEqual([r["instance"] for r in self.rec["open_rows"]], want)

    def test_family_partition(self):
        fams = {f["family"]: f for f in self.rec["families"]}
        self.assertEqual(sorted(fams), sorted(FAMILIES))
        self.assertEqual(sum(f["open_rows"] for f in fams.values()), 56)
        for name, (n, lo, med, hi, total) in FAMILIES.items():
            f = fams[name]
            self.assertEqual((f["open_rows"], f["charge_min"], f["charge_median"], f["charge_max"],
                              f["charge_sum"]), (n, lo, med, hi, total), name)
            self.assertEqual(f["path"], {"exponential-fallback": n})
            self.assertEqual(f["status"], {"ok": n})
            self.assertEqual(f["agree"], {"1": n})
            self.assertTrue(all(v == 0 for v in f["detector_hits"].values()), name)
            self.assertEqual(len(f["instances"]), n)

    def test_charge_ratios(self):
        fams = {f["family"]: f for f in self.rec["families"]}
        self.assertEqual(fams["random3sat/4.26"]["charge_over_bound_min"], "20581/20000")
        self.assertEqual(fams["random3sat/4.26"]["charge_over_bound_max"], "102030113/100000")
        self.assertEqual(fams["suffix/flip-literal"]["charge_over_bound_min"], "39073/25000")
        for f in fams.values():
            self.assertGreater(f["charge_min"], 100000)

    def test_clause_reachability_all_false(self):
        reach = {c["clause"]: c for c in self.rec["clause_reachability"]}
        self.assertEqual(len(reach), 7)
        for name, c in reach.items():
            self.assertEqual(c["on_open_rows"], {"false": 56}, name)
        self.assertEqual(reach["close-resolution-detector"]["specializer_residual"], "shadowed")
        self.assertEqual(reach["close-binary-detector"]["specializer_residual"], "shadowed")
        for name in ("hold-oracle-disagreement", "hold-status-not-ok", "close-local-detector"):
            self.assertEqual(reach[name]["specializer_residual"], "unmatched")
        self.assertEqual(self.rec["specializer_residual"], {
            "shadowed": ["close-resolution-detector", "close-binary-detector"],
            "unmatched": ["hold-oracle-disagreement", "hold-status-not-ok", "close-local-detector"],
        })

    def test_single_signature_and_empty_programs(self):
        sigs = self.rec["reachability_signatures"]
        self.assertEqual(len(sigs), 1)
        s = sigs[0]
        self.assertEqual(s["open_rows"], 56)
        self.assertTrue(all(v == "false" for v in s["signature"].values()))
        self.assertEqual(s["fields_same_on_every_row"],
                         {"path": "exponential-fallback", "status": "ok", "agree": "1",
                          "detectors": "all zero"})
        self.assertTrue(s["charge_above_bound_on_every_row"])
        self.assertTrue(s["empty_residual_program_on_every_row"])
        for r in self.rec["open_rows"]:
            self.assertEqual(r["residual_program"], {"pending": [], "then": None})

    def test_median_helper(self):
        self.assertEqual(ors._median([3, 1, 2]), 2)
        self.assertEqual(ors._median([1, 2, 3, 4]), 2.5)
        self.assertEqual(ors._median([2, 4]), 3)
        with self.assertRaises(ors.OpenRowError):
            ors._median([])


class TestCli(unittest.TestCase):
    def test_text_and_json_exit_0(self):
        for args in ([], ["--json"]):
            p = _cli(*args)
            self.assertEqual(p.returncode, 0, p.stderr)
        p = _cli()
        self.assertIn("rows: 97  closed: 41  held: 0  open: 56", p.stdout)
        self.assertIn("closed is never certified", p.stdout)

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
        self._tmp = tempfile.TemporaryDirectory(prefix="open-row-")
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
        rows[5][col] = "many"
        self.write_rows(rows)
        self.target_fails_closed()

    def test_extra_field_in_row(self):
        rows = self.rows()
        rows[3] = rows[3] + ["extra"]
        self.write_rows(rows)
        self.target_fails_closed()

    def test_blank_row(self):
        rows = self.rows()
        rows[3] = [""] * len(rows[3])
        self.write_rows(rows)
        self.target_fails_closed()

    def test_duplicate_instance(self):
        rows = self.rows()
        rows[4][0] = rows[3][0]
        self.write_rows(rows)
        self.target_fails_closed()

    def test_empty_ledger(self):
        self.ledger.write_text("", encoding="utf-8")
        self.target_fails_closed()


class TestSeparateVerifier(_CopyCase):
    def failed(self):
        return [c for c in vpc.check_open_rows(self.pack, self.ledger).items if not c["ok"]]

    def test_live_passes(self):
        items = vpc.check_open_rows(HERE, LEDGER).items
        self.assertEqual(len(items), 25)
        self.assertTrue(all(c["ok"] and c["claim"] == "C22" for c in items))

    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def edit_target(self, old, new):
        path = self.pack / "open_row_residual_structure.py"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_wrong_family_count_rejected(self):
        self.edit_target('"open_rows": len(members),\n            "charge_min"',
                         '"open_rows": len(members) + 1,\n            "charge_min"')
        failed = self.failed()
        self.assertTrue(any("printed families" in c["check"] for c in failed), failed)

    def test_drifted_median_rejected(self):
        self.edit_target('"charge_median": _median(charges),', '"charge_median": _median(charges) + 1,')
        failed = self.failed()
        self.assertTrue(any("printed families" in c["check"] for c in failed), failed)

    def test_drifted_charge_sum_rejected(self):
        self.edit_target('"charge_sum": sum(charges),\n            "charge_over_bound_min"',
                         '"charge_sum": sum(charges) + 1,\n            "charge_over_bound_min"')
        self.assertTrue(self.failed())

    def test_clause_reported_true_rejected(self):
        self.edit_target('out[clause.name] = "unknown" if v is None else ("true" if v else "false")',
                         'out[clause.name] = "true"')
        failed = self.failed()
        self.assertTrue(any("clause_reachability" in c["check"] or "open_rows" in c["check"]
                            for c in failed), failed)

    def test_target_crash_rejected(self):
        (self.pack / "open_row_residual_structure.py").write_text("raise SystemExit(3)\n",
                                                                   encoding="utf-8")
        self.assertTrue(self.failed())

    def test_changed_ledger_charge_changes_partition(self):
        rows = self.rows()
        col = rows[0].index("fallback_charge")
        target = next(r for r in rows[1:] if r[1] == "suffix/flip-literal")
        target[col] = str(int(target[col]) + 7)
        self.write_rows(rows)
        # Both sides read the changed ledger, so they still agree; the recorded
        # family counts stay the same while the charge invariants move.
        rec = ors.build_report(self.ledger)
        self.assertEqual(rec["open"], 56)
        self.assertNotEqual(rec["open_charge_sum"], 240898596)

    def test_open_row_closed_by_small_charge_changes_count(self):
        rows = self.rows()
        col = rows[0].index("fallback_charge")
        target = next(r for r in rows[1:] if r[1] == "random3sat/4.26" and int(r[col]) > 100000)
        target[col] = "5"
        self.write_rows(rows)
        rec = ors.build_report(self.ledger)
        self.assertEqual(rec["open"], 55)
        failed = self.failed()
        self.assertTrue(any(c["check"] == "recomputed open rows" for c in failed), failed)

    def test_verifier_does_not_import_target(self):
        import ast
        tree = ast.parse((HERE / "verify_pack_computations.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        self.assertNotIn("open_row_residual_structure", names)


if __name__ == "__main__":
    unittest.main()
