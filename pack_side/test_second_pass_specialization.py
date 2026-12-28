"""Tests for second_pass_specialization (pack-side only). Run:
python -m unittest test_second_pass_specialization   (from pack_side/)

Broken-input and tamper cases copy pack_side/ and harness/ into a temporary
directory outside the repository and change only the copy.
"""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import residual_dual_specialize as rds
import second_pass_specialization as sps
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LEDGER = REPO / "harness" / "136" / "ledger.csv"
RECEIPTS = HERE / "receipts_v0_recorded.jsonl"

UNCOVERED = [
    "ledger_csv_reading",
    "receipt_file_reading",
    "rule_table_parsing",
    "python_runtime_and_stdlib",
    "report_rendering",
    "upstream_solver_execution",
]


def _cli(*args, cwd=HERE):
    return subprocess.run([sys.executable, "second_pass_specialization.py", *args], cwd=cwd,
                          capture_output=True, text=True)


class TestLiveReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = sps.build_report(LEDGER, RECEIPTS)

    def test_format_and_ok(self):
        r = self.rec
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual(r["format"], "pack-side.second-pass-specialization.v0")
        self.assertEqual(r["declared_bound"], 100000)
        self.assertEqual(sps.verify_report(r), [])

    def test_ledger_passes_and_fixpoint(self):
        p = self.rec["ledger"]
        self.assertEqual(p["original_clause_count"], 7)
        self.assertEqual(p["pass_1"]["active"], ["close-pre-branch-exit", "close-charge-within-bound"])
        self.assertEqual(p["pass_1"]["shadowed"],
                         ["close-resolution-detector", "close-binary-detector"])
        self.assertEqual(p["pass_1"]["unmatched"],
                         ["hold-oracle-disagreement", "hold-status-not-ok", "close-local-detector"])
        self.assertEqual(p["pass_1"]["dropped"], [])
        self.assertEqual(p["specialized_residual_rule_set"],
                         ["close-pre-branch-exit", "close-charge-within-bound"])
        self.assertEqual((p["pass_1_clause_count"], p["pass_2_clause_count"]), (2, 2))
        self.assertEqual(p["pass_2"]["shadowed"], [])
        self.assertEqual(p["pass_2"]["unmatched"], [])
        self.assertEqual(p["pass_2_dropped"], [])
        self.assertTrue(p["fixpoint"])
        self.assertFalse(p["pass_2_changes_residual"])

    def test_receipt_passes_and_fixpoint(self):
        p = self.rec["receipts"]
        self.assertEqual(p["original_clause_count"], 6)
        self.assertEqual(p["pass_1"]["active"],
                         ["close-deferred-holonomy-withheld", "close-live-empty-sink"])
        self.assertEqual(p["pass_1"]["shadowed"], ["close-native-event-record"])
        self.assertEqual(p["pass_1"]["unmatched"],
                         ["hold-run-not-successful", "close-pump-live",
                          "hold-load-above-soft-threshold"])
        self.assertEqual(p["specialized_residual_rule_set"],
                         ["close-deferred-holonomy-withheld", "close-live-empty-sink"])
        self.assertEqual((p["pass_1_clause_count"], p["pass_2_clause_count"]), (2, 2))
        self.assertEqual(p["pass_2_dropped"], [])
        self.assertTrue(p["fixpoint"])
        self.assertTrue(self.rec["fixpoint_both"])

    def test_ledger_equivalence_97_of_97(self):
        e = self.rec["ledger"]["equivalence"]
        self.assertEqual((e["rows"], e["equivalent_rows"], e["mismatches"]), (97, 97, 0))
        self.assertTrue(e["counts_identical"])
        self.assertTrue(e["byte_identical_classification"])
        self.assertEqual(e["counts_original"], {"closed": 41, "held": 0, "open": 56})
        self.assertEqual(e["counts_specialized"], e["counts_original"])
        self.assertEqual(len(e["per_row"]), 97)
        self.assertTrue(all(r["equivalent"] for r in e["per_row"]))

    def test_receipt_equivalence_6_of_6(self):
        e = self.rec["receipts"]["equivalence"]
        self.assertEqual((e["rows"], e["equivalent_rows"], e["mismatches"]), (6, 6, 0))
        self.assertTrue(e["counts_identical"])
        self.assertTrue(e["byte_identical_classification"])
        self.assertEqual(e["counts_original"], {"closed": 6, "held": 0, "open": 0})
        self.assertEqual(len(e["per_row"]), 6)

    def test_uncovered_stages_listed(self):
        stages = [s["stage"] for s in self.rec["uncovered_stages"]]
        self.assertEqual(stages, UNCOVERED)
        self.assertTrue(all(s["why"] for s in self.rec["uncovered_stages"]))

    def test_dropping_an_active_clause_breaks_equivalence(self):
        rows = sps.rl.load_ledger(LEDGER)
        records = rds.ledger_records(rows)
        rules = rds.ledger_136_rules(sps.BOUND)
        kept = [c for c in rules if c.name == "close-charge-within-bound"]
        eq = sps.equivalence(records, rules, kept)
        self.assertGreater(eq["mismatches"], 0)
        self.assertFalse(eq["equivalent"])
        self.assertFalse(eq["counts_identical"])


class TestCli(unittest.TestCase):
    def test_text_and_verify_exit_0(self):
        p = _cli()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("equivalence summary: ledger 97/97 equivalent, mismatches 0; "
                      "receipts 6/6 equivalent, mismatches 0", p.stdout)
        self.assertIn("fixpoint on both rule sets: True", p.stdout)
        v = _cli("--verify")
        self.assertEqual(v.returncode, 0, v.stderr)
        self.assertIn("verify: ok", v.stdout)

    def test_json_repeat_runs_byte_identical(self):
        outs = [_cli("--json").stdout for _ in range(3)]
        self.assertEqual(len(set(outs)), 1)
        rec = json.loads(outs[0])
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["format"], "pack-side.second-pass-specialization.v0")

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
        self._tmp = tempfile.TemporaryDirectory(prefix="second-pass-")
        self.repo = Path(self._tmp.name) / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(REPO / "pack_side", self.repo / "pack_side", ignore=ignore)
        shutil.copytree(REPO / "harness", self.repo / "harness", ignore=ignore)
        self.pack = self.repo / "pack_side"
        self.ledger = self.repo / "harness" / "136" / "ledger.csv"

    def tearDown(self):
        self._tmp.cleanup()

    def edit_target(self, old, new):
        path = self.pack / "second_pass_specialization.py"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def failed(self):
        return [c for c in vpc.check_second_pass(self.pack, self.ledger,
                                                 self.pack / "receipts_v0_recorded.jsonl").items
                if not c["ok"]]


class TestFailClosed(_CopyCase):
    def test_copy_passes(self):
        p = _cli("--ledger", str(self.ledger), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_missing_ledger(self):
        self.ledger.unlink()
        p = _cli("--ledger", str(self.ledger), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial", p.stderr)

    def test_missing_receipts(self):
        (self.pack / "receipts_v0_recorded.jsonl").unlink()
        p = _cli("--receipts", str(self.pack / "receipts_v0_recorded.jsonl"), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial", p.stderr)


class TestSeparateVerifier(_CopyCase):
    def test_live_passes(self):
        items = vpc.check_second_pass(HERE, LEDGER, RECEIPTS).items
        self.assertEqual(len(items), 36)
        self.assertTrue(all(c["ok"] and c["claim"] == "C24" for c in items))

    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def test_dropped_active_clause_rejected(self):
        self.edit_target(
            "residual1 = tuple(c for c in rules if c.name not in drop1)",
            "residual1 = tuple(c for c in rules if c.name not in drop1 and c.name != "
            "(\"close-pre-branch-exit\" if name.startswith(\"ledger\") else "
            "\"close-deferred-holonomy-withheld\"))",
        )
        failed = self.failed()
        self.assertTrue(failed)
        self.assertTrue(any("equivalence" in c["check"] or "lockstep" in c["check"]
                            or "exit code" in c["check"] for c in failed), failed)

    def test_empty_uncovered_stages_rejected(self):
        self.edit_target(
            "\"uncovered_stages\": [dict(s) for s in UNCOVERED_STAGES],",
            "\"uncovered_stages\": [],",
        )
        failed = self.failed()
        self.assertTrue(any("uncovered_stages" in c["check"] for c in failed), failed)

    def test_tampered_fixpoint_flag_rejected(self):
        self.edit_target(
            "\"fixpoint\": fixpoint,",
            "\"fixpoint\": not fixpoint,",
        )
        failed = self.failed()
        self.assertTrue(any("fixpoint" in c["check"] for c in failed), failed)

    def test_target_crash_rejected(self):
        (self.pack / "second_pass_specialization.py").write_text("raise SystemExit(3)\n",
                                                                   encoding="utf-8")
        self.assertTrue(self.failed())

    def test_verifier_does_not_import_target(self):
        tree = ast.parse((HERE / "verify_pack_computations.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        for banned in ("second_pass_specialization", "residual_dual_specialize",
                       "open_row_residual_structure", "prefix_baseline_attribution"):
            self.assertNotIn(banned, names)
        roots = {n.split(".")[0] for n in names}
        allowed = set(sys.stdlib_module_names)
        self.assertTrue(roots <= allowed, sorted(roots - allowed))


if __name__ == "__main__":
    unittest.main()
