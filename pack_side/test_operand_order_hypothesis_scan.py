"""Tests for operand_order_hypothesis_scan (pack-side only). Run:
python -m unittest test_operand_order_hypothesis_scan   (from pack_side/)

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

import operand_order_hypothesis_scan as ooh
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LEDGER = REPO / "harness" / "136" / "ledger.csv"
RECEIPTS = HERE / "receipts_v0_recorded.jsonl"

UNCOVERED = [
    "ledger_csv_reading",
    "receipt_file_reading",
    "rule_table_parsing",
    "probe_selection",
    "orbit_step_limit_record",
    "python_runtime_and_stdlib",
    "report_rendering",
    "upstream_solver_execution",
]


def _cli(*args, cwd=HERE):
    return subprocess.run([sys.executable, "operand_order_hypothesis_scan.py", *args], cwd=cwd,
                          capture_output=True, text=True)


class TestLiveReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = ooh.build_report(LEDGER, RECEIPTS)

    def test_format_and_declared_partition(self):
        r = self.rec
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual(r["format"], "pack-side.operand-order-hypothesis-scan.v0")
        self.assertEqual(r["declared_bound"], 100000)
        d = r["declared_partition"]
        self.assertEqual((d["ledger"]["rows"], d["ledger"]["closed"], d["ledger"]["open"]), (97, 41, 56))
        self.assertEqual((d["receipts"]["rows"], d["receipts"]["closed"]), (6, 6))
        self.assertEqual(ooh.verify_report(r), [])

    def test_declared_parameters_listed(self):
        got = {r["record"]: r["declared_parameters"] for r in self.rec["records"]}
        self.assertEqual(len(got), 8)
        self.assertEqual(got["residual_dual_specialize.py (ledger)"],
                         ["bound", "dynamic columns", "rule order"])
        self.assertEqual(got["open_row_residual_structure.py"], ["bound", "rule order"])
        self.assertEqual(got["recorded_receipt_residual.py"], ["rule order", "soft threshold 0.15"])

    def test_bound_probes_change_open_row_partition(self):
        got = [(b["bound"], b["closed"], b["open"]) for b in self.rec["bound_probes"]]
        self.assertEqual(got, [(50000, 34, 63), (100000, 41, 56), (200000, 60, 37), (1000000, 75, 22)])
        self.assertTrue(self.rec["bound_changes_ledger_partition"])
        fam = {b["bound"]: b["open_by_family"] for b in self.rec["bound_probes"]}
        self.assertEqual(fam[100000]["suffix/flip-literal"], 10)
        self.assertEqual(fam[50000]["suffix/flip-literal"], 12)

    def test_prefix_baseline_probes(self):
        got = {p["bound"]: p["attribution_counts"] for p in self.rec["prefix_baseline_probes"]}
        self.assertEqual(got[100000], {"prefix_attributed": 18, "prefix_plus_suffix_excess": 12, "closed": 6})
        self.assertEqual(got[50000], {"prefix_attributed": 18, "prefix_plus_suffix_excess": 18, "closed": 0})
        self.assertTrue(all(p["perturbed_suffix_rows"] == 36 for p in self.rec["prefix_baseline_probes"]))

    def test_dynamic_column_probes(self):
        led = {p["dynamic"]: (p["closed"], p["held"], p["open"]) for p in self.rec["dynamic_probes"]["ledger"]}
        self.assertEqual(led["(none)"], (41, 0, 56))
        for col in ("agree", "status", "path", "fallback_charge"):
            self.assertEqual(led[col], (0, 0, 97), col)
        for col in ("det_resolution", "det_binary", "det_local"):
            self.assertEqual(led[col], (25, 0, 72), col)
        self.assertEqual(led["family"], (41, 0, 56))
        rcp = {p["dynamic"]: (p["closed"], p["held"], p["open"]) for p in self.rec["dynamic_probes"]["receipts"]}
        for col in ("thesis", "SINK", "success"):
            self.assertEqual(rcp[col], (0, 0, 6), col)
        for col in ("pump_live", "load_final", "R_event_gate"):
            self.assertEqual(rcp[col], (6, 0, 0), col)

    def test_rule_order_probes(self):
        led = self.rec["rule_order_probes"]["ledger"]
        self.assertEqual((led["permutations"], led["distinct_closed_sets"]), (5040, 1))
        self.assertTrue(led["closed_set_same_as_declared_in_every_order"])
        self.assertEqual(led["distinct_closed_by_attributions"], 4)
        self.assertEqual(led["orders_where_credited_clause_differs"], 3360)
        rcp = self.rec["rule_order_probes"]["receipts"]
        self.assertEqual((rcp["permutations"], rcp["distinct_closed_sets"]), (720, 1))
        self.assertTrue(rcp["closed_set_same_as_declared_in_every_order"])
        self.assertEqual(rcp["distinct_closed_by_attributions"], 4)
        self.assertEqual(rcp["orders_where_credited_clause_differs"], 480)

    def test_uncovered_stages_listed(self):
        self.assertEqual([s["stage"] for s in self.rec["uncovered_stages"]], UNCOVERED)

    def test_module_is_pure_stdlib(self):
        tree = ast.parse((HERE / "operand_order_hypothesis_scan.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        roots = {n.split(".")[0] for n in names}
        self.assertTrue(roots <= set(sys.stdlib_module_names), sorted(roots))


class TestCli(unittest.TestCase):
    def test_verify_exit_0(self):
        v = _cli("--verify")
        self.assertEqual(v.returncode, 0, v.stderr)
        self.assertIn("verify: ok", v.stdout)
        self.assertIn("bound changes ledger partition: True", v.stdout)

    def test_json_repeat_runs_byte_identical(self):
        outs = [_cli("--json").stdout for _ in range(2)]
        self.assertEqual(outs[0], outs[1])
        self.assertTrue(json.loads(outs[0])["ok"])

    def test_unknown_argument_exits_2(self):
        self.assertEqual(_cli("--no-such").returncode, 2)

    def test_writes_nothing(self):
        before = sorted(p.name for p in HERE.iterdir())
        _cli("--json")
        self.assertEqual(sorted(p.name for p in HERE.iterdir()), before)


class _CopyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="operand-order-")
        self.repo = Path(self._tmp.name) / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(REPO / "pack_side", self.repo / "pack_side", ignore=ignore)
        shutil.copytree(REPO / "harness", self.repo / "harness", ignore=ignore)
        self.pack = self.repo / "pack_side"
        self.ledger = self.repo / "harness" / "136" / "ledger.csv"
        self.receipts = self.pack / "receipts_v0_recorded.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def edit_target(self, old, new):
        path = self.pack / "operand_order_hypothesis_scan.py"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def failed(self):
        return [c for c in vpc.check_operand_order(self.pack, self.ledger, self.receipts).items
                if not c["ok"]]


class TestFailClosed(_CopyCase):
    def test_missing_ledger(self):
        self.ledger.unlink()
        p = _cli("--ledger", str(self.ledger), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial", p.stderr)

    def test_missing_receipts(self):
        self.receipts.unlink()
        p = _cli("--receipts", str(self.receipts), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial", p.stderr)


class TestSeparateVerifier(_CopyCase):
    def test_live_passes(self):
        items = vpc.check_operand_order(HERE, LEDGER, RECEIPTS).items
        self.assertEqual(len(items), 30)
        self.assertTrue(all(c["ok"] and c["claim"] == "C26" for c in items))

    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def test_tampered_bound_probe_rejected(self):
        self.edit_target("BOUND_PROBES = (50000, 100000, 200000, 1000000)",
                         "BOUND_PROBES = (50001, 100000, 200000, 1000000)")
        self.assertTrue(self.failed())

    def test_empty_uncovered_stages_rejected(self):
        self.edit_target(
            "\"uncovered_stages\": [dict(s) for s in UNCOVERED_STAGES],",
            "\"uncovered_stages\": [],",
        )
        failed = self.failed()
        self.assertTrue(any("uncovered_stages" in c["check"] for c in failed), failed)

    def test_tampered_order_flag_rejected(self):
        self.edit_target(
            "\"closed_set_same_as_declared_in_every_order\": sets == {declared[\"closed_keys\"]},",
            "\"closed_set_same_as_declared_in_every_order\": False,",
        )
        self.assertTrue(self.failed())

    def test_target_crash_rejected(self):
        (self.pack / "operand_order_hypothesis_scan.py").write_text("raise SystemExit(3)\n",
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
        for banned in ("operand_order_hypothesis_scan", "recorded_receipt_residual",
                       "second_pass_specialization", "residual_dual_specialize",
                       "open_row_residual_structure", "prefix_baseline_attribution"):
            self.assertNotIn(banned, names)
        roots = {n.split(".")[0] for n in names}
        self.assertTrue(roots <= set(sys.stdlib_module_names), sorted(roots - set(sys.stdlib_module_names)))


if __name__ == "__main__":
    unittest.main()
