"""Tests for recorded_receipt_residual (pack-side only). Run:
python -m unittest test_recorded_receipt_residual   (from pack_side/)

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

import recorded_receipt_residual as rrr
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
RECEIPTS = HERE / "receipts_v0_recorded.jsonl"

TARGETS = ["hold-run-not-successful", "close-pump-live", "hold-load-above-soft-threshold"]
UNCOVERED = [
    "receipt_file_reading",
    "receipt_transcription",
    "rule_table_parsing",
    "schema_text_reading",
    "python_runtime_and_stdlib",
    "report_rendering",
    "upstream_solver_execution",
]
KEYS = ["cold-live", "cold-deferred", "colder-live", "colder-deferred", "hot-live", "hot-deferred"]


def _cli(*args, cwd=HERE):
    return subprocess.run([sys.executable, "recorded_receipt_residual.py", *args], cwd=cwd,
                          capture_output=True, text=True)


class TestLiveReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = rrr.build_report(RECEIPTS)

    def test_format_and_counts(self):
        r = self.rec
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual(r["format"], "pack-side.recorded-receipt-residual.v0")
        s = r["summary"]
        self.assertEqual((s["receipts"], s["closed"], s["held"], s["open"]), (6, 6, 0, 0))
        self.assertEqual(s["closed_by"],
                         {"close-deferred-holonomy-withheld": 3, "close-live-empty-sink": 3})
        self.assertEqual(s["unmatched_clauses"], TARGETS)
        self.assertEqual(rrr.verify_report(r), [])

    def test_fields_needed(self):
        got = {t["clause"]: t["fields_needed"] for t in self.rec["target_clauses"]}
        self.assertEqual(got, {
            "hold-run-not-successful": ["success"],
            "close-pump-live": ["pump_live"],
            "hold-load-above-soft-threshold": ["load_final"],
        })
        self.assertEqual(self.rec["fields_needed_by_target_clauses"],
                         ["load_final", "pump_live", "success"])

    def test_per_receipt_clause_breakdown(self):
        rows = self.rec["per_receipt"]
        self.assertEqual([r["key"] for r in rows], KEYS)
        for r in rows:
            self.assertEqual(r["outcome"], "closed")
            self.assertEqual(r["schema_keys_absent"], ["Qstar", "center"])
            self.assertEqual([c["clause"] for c in r["clauses"]], TARGETS)
            for c in r["clauses"]:
                self.assertEqual(c["clause_value"], "false")
                self.assertTrue(c["decidable"])
                self.assertEqual(c["absence_gap"], "none")
                self.assertEqual(c["non_match_reason"], "recorded_value_does_not_satisfy_clause")
                self.assertTrue(all(f["present"] and f["in_schema"] for f in c["fields"]))
        loads = {r["key"]: r["clauses"][2]["fields"][0]["recorded_value"] for r in rows}
        self.assertEqual(loads["cold-live"], 0.0706879949780541)
        self.assertEqual(loads["hot-deferred"], 3.438217225808067e-07)
        self.assertTrue(all(v < 0.15 for v in loads.values()))

    def test_gap_counts_and_absent_schema_keys(self):
        s = self.rec["summary"]
        self.assertEqual((s["target_clause_receipt_pairs"], s["pairs_decidable"], s["pairs_false"],
                          s["pairs_unknown"]), (18, 18, 18, 0))
        self.assertEqual((s["schema_gaps"], s["recording_gaps"], s["pairs_without_absence"]),
                         (0, 0, 18))
        a = self.rec["absent_schema_keys"]
        self.assertEqual(a["absent_on_receipts"], {"Qstar": 6, "center": 6})
        self.assertEqual(a["needed_by_target_clauses"], [])
        self.assertIn("neither a schema gap nor a recording gap", self.rec["verdict"])

    def test_uncovered_stages_listed(self):
        self.assertEqual([s["stage"] for s in self.rec["uncovered_stages"]], UNCOVERED)
        self.assertTrue(all(s["why"] for s in self.rec["uncovered_stages"]))

    def test_module_is_pure_stdlib(self):
        tree = ast.parse((HERE / "recorded_receipt_residual.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        roots = {n.split(".")[0] for n in names}
        self.assertTrue(roots <= set(sys.stdlib_module_names), sorted(roots))


class TestCli(unittest.TestCase):
    def test_text_and_verify_exit_0(self):
        p = _cli()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("clause-receipt pairs: 18  decidable: 18  false: 18  unknown: 0", p.stdout)
        self.assertIn("absence: schema gaps 0  recording gaps 0  no absence 18", p.stdout)
        v = _cli("--verify")
        self.assertEqual(v.returncode, 0, v.stderr)
        self.assertIn("verify: ok", v.stdout)

    def test_json_repeat_runs_byte_identical(self):
        outs = [_cli("--json").stdout for _ in range(3)]
        self.assertEqual(len(set(outs)), 1)
        self.assertTrue(json.loads(outs[0])["ok"])

    def test_unknown_argument_exits_2(self):
        self.assertEqual(_cli("--no-such").returncode, 2)

    def test_writes_nothing(self):
        before = sorted(p.name for p in HERE.iterdir())
        _cli("--json")
        self.assertEqual(sorted(p.name for p in HERE.iterdir()), before)


class _CopyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="recorded-receipt-")
        self.repo = Path(self._tmp.name) / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(REPO / "pack_side", self.repo / "pack_side", ignore=ignore)
        shutil.copytree(REPO / "harness", self.repo / "harness", ignore=ignore)
        self.pack = self.repo / "pack_side"
        self.receipts = self.pack / "receipts_v0_recorded.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def edit_target(self, old, new):
        path = self.pack / "recorded_receipt_residual.py"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def failed(self):
        return [c for c in vpc.check_recorded_receipt_residual(self.pack, self.receipts).items
                if not c["ok"]]

    def edit_receipt(self, key, field, value, drop=False):
        lines = []
        for line in self.receipts.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if item["key"] == key:
                if drop:
                    item["receipt"].pop(field)
                else:
                    item["receipt"][field] = value
            lines.append(json.dumps(item))
        self.receipts.write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestFailClosed(_CopyCase):
    def test_copy_passes(self):
        p = _cli("--receipts", str(self.receipts), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_missing_receipts(self):
        self.receipts.unlink()
        p = _cli("--receipts", str(self.receipts), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial", p.stderr)

    def test_malformed_line(self):
        self.receipts.write_text("{not json\n", encoding="utf-8")
        p = _cli("--receipts", str(self.receipts), "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial", p.stderr)


class TestSeparateVerifier(_CopyCase):
    def test_live_passes(self):
        items = vpc.check_recorded_receipt_residual(HERE, RECEIPTS).items
        self.assertEqual(len(items), 28)
        self.assertTrue(all(c["ok"] and c["claim"] == "C25" for c in items))

    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def test_missing_needed_field_is_recording_gap_and_rejected(self):
        self.edit_receipt("cold-live", "pump_live", None, drop=True)
        rec = rrr.build_report(self.receipts)
        row = next(r for r in rec["per_receipt"] if r["key"] == "cold-live")
        clause = next(c for c in row["clauses"] if c["clause"] == "close-pump-live")
        self.assertEqual(clause["clause_value"], "unknown")
        self.assertEqual(clause["absence_gap"], "recording_gap")
        self.assertEqual(rec["summary"]["recording_gaps"], 1)
        self.assertTrue(self.failed())

    def test_changed_value_that_matches_clause_rejected(self):
        self.edit_receipt("hot-live", "success", False)
        rec = rrr.build_report(self.receipts)
        self.assertLess(rec["summary"]["pairs_false"], 18)
        self.assertTrue(self.failed())

    def test_empty_uncovered_stages_rejected(self):
        self.edit_target(
            "\"uncovered_stages\": [dict(s) for s in UNCOVERED_STAGES],",
            "\"uncovered_stages\": [],",
        )
        failed = self.failed()
        self.assertTrue(any("uncovered_stages" in c["check"] for c in failed), failed)

    def test_tampered_gap_label_rejected(self):
        self.edit_target("        return \"none\"\n    if any(", "        return \"recording_gap\"\n    if any(")
        failed = self.failed()
        self.assertTrue(failed)

    def test_target_crash_rejected(self):
        (self.pack / "recorded_receipt_residual.py").write_text("raise SystemExit(3)\n",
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
        for banned in ("recorded_receipt_residual", "second_pass_specialization",
                       "residual_dual_specialize", "open_row_residual_structure",
                       "prefix_baseline_attribution"):
            self.assertNotIn(banned, names)
        roots = {n.split(".")[0] for n in names}
        self.assertTrue(roots <= set(sys.stdlib_module_names), sorted(roots - set(sys.stdlib_module_names)))


if __name__ == "__main__":
    unittest.main()
