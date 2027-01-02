"""Tests for verify_pack_computations (pack-side only). Run:
python -m unittest test_verify_pack_computations   (from pack_side/)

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
from unittest import mock

import claim_recheck_audit as cra
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
TARGETS = ("residual_dual_order", "residual_ledger", "residual_dual_specialize")
PACK_MODULES = TARGETS + ("verify_split_record", "claim_recheck_audit", "statement_anchor_check")


def _failed(rec, claim=None):
    return [c for c in rec["checks"] if not c["ok"] and (claim is None or c["claim"] == claim)]


class TestLiveVerifier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = vpc.verify(["order", "ledger", "specialize"])

    def test_all_checks_pass(self):
        self.assertTrue(self.rec["ok"], _failed(self.rec))
        self.assertEqual(self.rec["summary"]["failed"], 0)
        self.assertGreater(self.rec["summary"]["checks"], 0)

    def test_every_claim_c01_to_c10_has_passing_checks(self):
        res = vpc.claim_results(self.rec)
        self.assertEqual(sorted(res), ["C%02d" % i for i in range(1, 11)])
        for cid, r in res.items():
            self.assertTrue(r["ok"], (cid, r))
            self.assertGreater(r["checks"], 0, cid)

    def test_cli_modes_exit_0(self):
        for args in ([], ["--all"], ["--order"], ["--ledger"], ["--specialize"]):
            p = subprocess.run([sys.executable, "verify_pack_computations.py", *args],
                               cwd=HERE, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, (args, p.stdout, p.stderr))
            self.assertIn("ok: True", p.stdout)

    def test_json_repeat_runs_byte_identical(self):
        outs = []
        for _ in range(2):
            p = subprocess.run([sys.executable, "verify_pack_computations.py", "--all", "--json"],
                               cwd=HERE, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0)
            outs.append(p.stdout)
        self.assertEqual(outs[0], outs[1])
        self.assertTrue(json.loads(outs[0])["ok"])

    def test_floyd_matches_known_orbits(self):
        for name, start, step, mu, lam in vpc.ORDER_EXAMPLES:
            r = vpc.floyd_orbit(start, step, vpc.DEFAULT_MAX_STEPS)
            self.assertEqual((r["closed"], r["preperiod"], r["period"]), (True, mu, lam), name)
        r = vpc.floyd_orbit((7,), vpc.step_bulgarian, 2)
        self.assertEqual((r["closed"], r["preperiod"], r["period"]), (False, None, None))
        # a pure cycle and a fixed point
        r = vpc.floyd_orbit(0, lambda x: (x + 1) % 7, 100)
        self.assertEqual((r["preperiod"], r["period"]), (0, 7))
        r = vpc.floyd_orbit(3, lambda x: 3, 100)
        self.assertEqual((r["preperiod"], r["period"]), (0, 1))


class TestIsolation(unittest.TestCase):
    def imported_modules(self, path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id == "__import__":
                    names.add("<dynamic>")
                if isinstance(f, ast.Attribute) and f.attr in ("import_module", "spec_from_file_location"):
                    names.add("<dynamic>")
        return names

    def test_verifier_imports_no_target_or_pack_module(self):
        names = self.imported_modules(HERE / "verify_pack_computations.py")
        for m in PACK_MODULES:
            self.assertNotIn(m, names)
        self.assertNotIn("coherence_pump", names)
        self.assertNotIn("<dynamic>", names)

    def test_importing_verifier_loads_no_target_module(self):
        code = (
            "import sys; sys.path.insert(0, %r); import verify_pack_computations; "
            "print(','.join(m for m in %r if m in sys.modules))"
        ) % (str(HERE), list(PACK_MODULES))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=HERE)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "")


class _CopyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="verify-pack-")
        self.repo = Path(self._tmp.name) / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(cra.REPO / "pack_side", self.repo / "pack_side", ignore=ignore)
        shutil.copytree(cra.REPO / "harness", self.repo / "harness", ignore=ignore)
        self.pack = self.repo / "pack_side"
        self.ledger = self.repo / "harness" / "136" / "ledger.csv"
        self.receipts = self.pack / "receipts_v0_recorded.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def specialize(self):
        return vpc.check_specialize(self.pack, self.ledger, self.receipts)

    def ledger_checks(self):
        return vpc.check_ledger(self.pack, self.ledger)

    def edit(self, path, old, new):
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")


class TestOrbitNegatives(_CopyCase):
    def run_with(self, orbit):
        ch = vpc.check_order(self.pack, orbit=orbit)
        return [c for c in ch.items if not c["ok"]]

    def test_copy_passes(self):
        self.assertEqual(self.run_with(vpc.floyd_orbit), [])

    def test_wrong_preperiod_fails(self):
        def orbit(start, step, mx):
            r = dict(vpc.floyd_orbit(start, step, mx))
            if r["closed"]:
                r["preperiod"] += 1
            return r
        self.assertTrue(self.run_with(orbit))

    def test_wrong_period_fails(self):
        def orbit(start, step, mx):
            r = dict(vpc.floyd_orbit(start, step, mx))
            if r["closed"]:
                r["period"] += 1
            return r
        self.assertTrue(self.run_with(orbit))

    def test_wrong_closed_flag_fails(self):
        def orbit(start, step, mx):
            r = dict(vpc.floyd_orbit(start, step, mx))
            r["closed"] = not r["closed"]
            return r
        self.assertTrue(self.run_with(orbit))

    def test_wrong_orbit_step_fails(self):
        def orbit(start, step, mx):
            if step is vpc.step_rotate_five:
                step = lambda arm: (arm + 1) % 4
            return vpc.floyd_orbit(start, step, mx)
        failed = self.run_with(orbit)
        self.assertTrue(any("Five-arm" in c["check"] for c in failed), failed)

    def test_budget_hit_non_closure_fails_if_reported_closed(self):
        # Without the budget, the demo orbit closes with preperiod 3, period 4.
        def orbit(start, step, mx):
            return vpc.floyd_orbit(start, step, vpc.DEFAULT_MAX_STEPS)
        failed = self.run_with(orbit)
        self.assertTrue(any("fail-closed demo" in c["check"] for c in failed), failed)

    def test_changed_target_output_fails(self):
        path = self.pack / "residual_dual_order.py"
        text = path.read_text(encoding="utf-8")
        old = "closed={r.closed} preperiod={r.preperiod} period={r.period}"
        self.assertIn(old, text)
        text = text.replace(old, "closed={r.closed} preperiod={r.preperiod} period="
                            "{None if r.period is None else r.period + 1}", 1)
        path.write_text(text, encoding="utf-8")
        ch = vpc.check_order(self.pack)
        self.assertTrue([c for c in ch.items if not c["ok"]])


class TestLedgerNegatives(_CopyCase):
    def failed(self):
        return [c for c in self.ledger_checks().items if not c["ok"]]

    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def test_altered_row_count_fails(self):
        lines = self.ledger.read_text(encoding="utf-8").splitlines(keepends=True)
        self.ledger.write_text("".join(lines[:-1]), encoding="utf-8")
        self.assertTrue(self.failed())

    def test_tampered_status_fails(self):
        with self.ledger.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        rows[1][-1] = "bad"
        with self.ledger.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh, lineterminator="\n").writerows(rows)
        self.assertTrue(self.failed())

    def test_tampered_column_value_fails(self):
        with self.ledger.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        col = rows[0].index("fallback_charge")
        rows[2][col] = str(int(rows[2][col]) + 1)
        with self.ledger.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh, lineterminator="\n").writerows(rows)
        self.assertTrue(self.failed())

    def test_missing_csv_fails(self):
        self.ledger.unlink()
        failed = self.failed()
        self.assertTrue(failed)
        self.assertIn("not found", failed[0]["got"])

    def test_cli_exits_1_on_missing_csv(self):
        self.ledger.unlink()
        p = subprocess.run([sys.executable, "verify_pack_computations.py", "--ledger"],
                           cwd=self.pack, capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("ok: False", p.stdout)


class TestSpecializeNegatives(_CopyCase):
    def failed(self, claim=None):
        return [c for c in self.specialize().items if not c["ok"] and (claim is None or c["claim"] == claim)]

    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def test_tampered_rule_spec_hash_fails(self):
        with mock.patch.dict(vpc.SPEC_SHA256, {"ledger": "0" * 64}):
            self.assertTrue(self.failed())

    def test_tampered_rule_spec_value_fails(self):
        spec = json.loads(json.dumps(vpc.LEDGER_SPEC))
        spec["clauses"][6]["atoms"][1]["value"] = 200000
        with mock.patch.object(vpc, "LEDGER_SPEC", spec):
            self.assertTrue(self.failed("C03"))

    def test_swapped_rule_priority_fails(self):
        spec = json.loads(json.dumps(vpc.RECEIPT_SPEC))
        spec["clauses"][1], spec["clauses"][3] = spec["clauses"][3], spec["clauses"][1]
        with mock.patch.object(vpc, "RECEIPT_SPEC", spec):
            self.assertTrue(self.failed("C05"))

    def test_altered_closed_count_in_target_output_fails(self):
        self.edit(self.pack / "residual_dual_specialize.py", "closed: {s.n_closed}", "closed: {s.n_closed + 1}")
        self.assertTrue(self.failed("C03"))

    def test_tampered_receipt_line_fails(self):
        self.edit(self.receipts, '"thesis":"LIVE"', '"thesis":"DEFERRED"')
        self.assertTrue(self.failed("C05"))

    def test_tampered_receipt_line_not_json_fails_closed(self):
        text = self.receipts.read_text(encoding="utf-8")
        self.receipts.write_text("{not json\n" + text, encoding="utf-8")
        failed = self.failed()
        self.assertTrue(failed)
        self.assertIn("not valid JSON", failed[0]["got"])

    def test_missing_receipts_fails_closed(self):
        self.receipts.unlink()
        self.assertTrue(self.failed())


class TestAuditWiring(_CopyCase):
    def test_audit_rows_carry_separate_verifier_block(self):
        rec = cra.audit()
        for row in rec["claims"]:
            if row["claim_id"] in cra.SEPARATE_PACK_CLAIMS:
                sv = row["separate_verifier"]
                self.assertEqual(sv["status"], "passed", row["claim_id"])
                self.assertGreater(sv["checks"], 0, row["claim_id"])
                self.assertEqual(row["profile"]["checked_by"], "separate-verifier")
            else:
                self.assertNotIn("separate_verifier", row)

    def test_separate_verifier_failure_fails_row(self):
        with self.ledger.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        col = rows[0].index("fallback_charge")
        rows[2][col] = str(int(rows[2][col]) + 1)
        with self.ledger.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh, lineterminator="\n").writerows(rows)
        rec = cra.audit(repo=self.repo)
        self.assertFalse(rec["ok"])
        row = next(r for r in rec["claims"] if r["claim_id"] == "C02")
        self.assertEqual(row["separate_verifier"]["status"], "failed")

    def test_human_reviewed_stays_zero(self):
        rec = cra.audit()
        self.assertEqual(rec["summary"]["human_reviewed_yes"], 0)
        self.assertEqual(rec["summary"]["human_reviewed_no"], 33)



class TestSpotRerunUnavailable(unittest.TestCase):
    def test_unavailable_spot_rerun_is_printed_not_dropped(self):
        ch = vpc.Checks("kernel-liveness")
        ch.expect("C32", "stored record unchanged", True, True)
        ch.mark_unavailable("C32", "kernel spot rerun",
                            "spot rerun: unavailable (No module named 'scipy'); not a pass\n")
        with mock.patch.object(vpc, "check_kernel_liveness", return_value=ch):
            rec = vpc.verify(["kernel-liveness"])
        self.assertEqual(rec["unavailable"], [
            {"claim": "C32", "check": "kernel spot rerun", "module": "scipy", "section": "kernel-liveness"}])
        self.assertTrue(rec["ok"])
        text = vpc.format_record(rec)
        self.assertIn("spot rerun unavailable: C32 kernel spot rerun (scipy); not a pass", text)

    def test_no_unavailable_key_when_every_check_ran(self):
        ch = vpc.Checks("kernel-liveness")
        ch.expect("C32", "stored record unchanged", True, True)
        with mock.patch.object(vpc, "check_kernel_liveness", return_value=ch):
            rec = vpc.verify(["kernel-liveness"])
        self.assertNotIn("unavailable", rec)
        self.assertNotIn("spot rerun unavailable", vpc.format_record(rec))


if __name__ == "__main__":
    unittest.main()
