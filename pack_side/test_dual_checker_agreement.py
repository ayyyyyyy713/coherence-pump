"""Tests for dual_checker_agreement.py (pack-side only)."""

from __future__ import annotations

import ast
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import claim_recheck_audit as cra
import dual_checker_agreement as dc
import negative_control_record as nc
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
REPO = HERE.parent


def run(pack: Path, *args: str, extra_env=None) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env.pop(dc.ACTIVE_ENV, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run([sys.executable, str(pack / "dual_checker_agreement.py"), *args],
                          cwd=pack, env=env, capture_output=True, text=True, timeout=300)


class TestDualCheckerAgreement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.full = run(HERE, "--json", "--verify")
        assert cls.full.returncode == 0, cls.full.stdout + cls.full.stderr
        cls.rec = json.loads(cls.full.stdout)
        cls.rows = {r["claim_id"]: r for r in cls.rec["rows"]}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test-dual-checker-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.copy = self.root / "repo" / "pack_side"
        shutil.copytree(HERE, self.copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))

    def assert_closed(self, p):
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial record.", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_coverage_and_counts(self):
        self.assertEqual(list(self.rows), [c.claim_id for c in cra.CLAIMS if c.claim_id != "C31"])
        self.assertEqual(self.rec["excluded_self"]["claim_id"], "C31")
        pairs = {cid for cid, r in self.rows.items() if r["coverage"] == "two-checkers"}
        self.assertEqual(pairs, set(cra.SEPARATE_PACK_CLAIMS) - {"C31"})
        c = self.rec["counts"]
        self.assertEqual(
            (c["audit_rows_covered"], c["two_checker_rows"], c["single_checker_rows"],
             c["commentary_only_rows"], c["agreements"], c["consistency_checks"],
             c["independent_agreements"], c["disagreements"], c["failed_rows"]),
            (32, 21, 2, 9, 21, 20, 1, 0, 0))

    def test_sharing_is_recorded_per_pair(self):
        for cid, r in self.rows.items():
            if r["coverage"] != "two-checkers":
                continue
            s = r["sharing"]
            a, b = r["analysis"]["first"], r["analysis"]["second"]
            self.assertEqual(s["shared_code"], sorted(set(a["code"]) & set(b["code"])))
            self.assertTrue(set(a["inputs"]) & set(b["inputs"]) <= set(s["shared_inputs"]))
            self.assertEqual(r["counted_as_independent"],
                             not (s["shares_code"] or s["shares_inputs"]))
        self.assertEqual(self.rows["C01"]["status"], "independent-agreement")
        self.assertIn("harness/136/ledger.csv", self.rows["C02"]["sharing"]["shared_inputs"])
        self.assertEqual(
            [cid for cid, r in self.rows.items() if r.get("sharing", {}).get("shares_code")],
            ["C26", "C27", "C28"])

    def test_single_checker_and_commentary_are_not_agreements(self):
        self.assertEqual([cid for cid, r in self.rows.items() if r["status"] == "single-checker"],
                         ["C20", "C21"])
        for cid in ["C20", "C21"] + ["C%02d" % i for i in range(11, 20)]:
            r = self.rows[cid]
            self.assertIsNone(r["agree"])
            self.assertFalse(r["counted_as_agreement"])
            self.assertFalse(r["counted_as_independent"])

    def test_disagreements_and_failures_in_both_directions(self):
        none = {"shares_code": False, "shares_inputs": False}
        for first, second in (("passed", "failed"), ("failed", "passed")):
            r = dc.pair_result(first, second, none)
            self.assertEqual(r["status"], "disagreement")
            self.assertFalse(r["agree"])
            self.assertFalse(r["ok"])
            self.assertFalse(r["counted_as_agreement"])
        r = dc.pair_result("failed", "failed", none)
        self.assertEqual(r["status"], "agreed-failure")
        self.assertFalse(r["ok"])
        self.assertFalse(r["counted_as_agreement"])
        for share in ({"shares_code": True, "shares_inputs": False},
                      {"shares_code": False, "shares_inputs": True}):
            r = dc.pair_result("passed", "passed", share)
            self.assertEqual(r["status"], "consistency-check")
            self.assertFalse(r["counted_as_independent"])
        with self.assertRaises(dc.RecordError):
            dc.pair_result("passed", "unknown", none)

    def test_flipped_second_checker_verdict_is_rejected(self):
        target = self.copy / "verify_pack_computations.py"
        original = target.read_text(encoding="utf-8")
        start = original.index("def check_order(")
        line = '    ch = Checks("order")\n'
        at = original.index(line, start) + len(line)
        target.write_text(original[:at] + '    ch.expect("C01", "second-checker verdict flipped", True, False)\n'
                          + original[at:], encoding="utf-8")
        self.assert_closed(run(self.copy, "--control-row", "--json", "--verify"))
        p = run(self.copy, "--control-row", "--json")
        self.assertEqual(p.returncode, 1)
        row = json.loads(p.stdout)["rows"][0]
        self.assertEqual([v["verdict"] for v in row["verdicts"]], ["passed", "failed"])
        self.assertEqual(row["status"], "disagreement")
        self.assertFalse(row["agree"])
        self.assertFalse(row["ok"])
        self.assertFalse(row["counted_as_agreement"])

    def test_flipped_first_checker_verdict_is_rejected(self):
        (self.copy / "residual_dual_order.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
        p = run(self.copy, "--control-row", "--json")
        self.assertEqual(p.returncode, 1, p.stderr)
        row = json.loads(p.stdout)["rows"][0]
        self.assertEqual(row["verdicts"][0]["verdict"], "failed")
        self.assertFalse(row["ok"])
        self.assertFalse(row["counted_as_agreement"])
        self.assert_closed(run(self.copy, "--control-row", "--verify"))

    def test_added_shared_code_and_input_are_detected(self):
        (self.copy.parent / "harness").mkdir()
        shutil.copytree(REPO / "harness" / "136", self.copy.parent / "harness" / "136")
        base = run(self.copy, "--control-row", "--json", "--verify")
        self.assertEqual(base.returncode, 0, base.stderr)
        self.assertTrue(json.loads(base.stdout)["rows"][0]["counted_as_independent"])
        again = run(self.copy, "--control-row", "--json", "--verify")
        self.assertEqual(base.stdout, again.stdout)

        (self.copy / "shared_test_data.txt").write_text("data\n", encoding="utf-8")
        primary = self.copy / "residual_dual_order.py"
        second = self.copy / "verify_pack_computations.py"
        original_primary = primary.read_text(encoding="utf-8")
        original_second = second.read_text(encoding="utf-8")
        # Imports are inserted after the future import so they run at startup.
        (self.copy / "dual_shared_helper.py").write_text(
            "from pathlib import Path\n"
            "VALUE = (Path(__file__).resolve().parent / 'shared_test_data.txt').read_text()\n",
            encoding="utf-8")
        (self.copy / "dual_other_helper.py").write_text(
            "from pathlib import Path\n"
            "VALUE = (Path(__file__).resolve().parent / 'shared_test_data.txt').read_text()\n",
            encoding="utf-8")

        def add(path, text, name):
            path.write_text(text.replace("from __future__ import annotations\n",
                                         "from __future__ import annotations\nimport %s\n" % name, 1),
                            encoding="utf-8")

        add(primary, original_primary, "dual_shared_helper")
        add(second, original_second, "dual_other_helper")
        p = run(self.copy, "--control-row", "--json", "--verify")
        self.assertEqual(p.returncode, 0, p.stderr)
        row = json.loads(p.stdout)["rows"][0]
        self.assertEqual(row["sharing"]["shared_inputs"], ["pack_side/shared_test_data.txt"])
        self.assertFalse(row["sharing"]["shares_code"])
        self.assertEqual(row["status"], "consistency-check")
        self.assertFalse(row["counted_as_independent"])

        add(second, original_second, "dual_shared_helper")
        p = run(self.copy, "--control-row", "--json", "--verify")
        self.assertEqual(p.returncode, 0, p.stderr)
        row = json.loads(p.stdout)["rows"][0]
        self.assertIn("pack_side/dual_shared_helper.py", row["sharing"]["shared_code"])
        self.assertTrue(row["sharing"]["shares_code"])
        self.assertEqual(row["status"], "consistency-check")

    def test_saved_record_accepts_unchanged_and_rejects_changes(self):
        base = run(HERE, "--control-row", "--json", "--verify")
        self.assertEqual(base.returncode, 0, base.stderr)
        saved = self.root / "saved.json"
        saved.write_text(base.stdout, encoding="utf-8")
        p = run(HERE, "--control-row", "--record", str(saved), "--json", "--verify")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, base.stdout)

        altered = copy.deepcopy(json.loads(base.stdout))
        altered["rows"][0]["verdicts"][1]["verdict"] = "failed"
        body = {k: v for k, v in altered.items() if k != "record_sha256"}
        altered["record_sha256"] = dc.sha(dc.canonical(body).encode("ascii"))
        saved.write_text(json.dumps(altered), encoding="utf-8")
        self.assert_closed(run(HERE, "--control-row", "--record", str(saved), "--verify"))
        saved.write_text("{not json", encoding="utf-8")
        self.assert_closed(run(HERE, "--control-row", "--record", str(saved), "--verify"))
        saved.write_text('{"ok": true, "ok": true}', encoding="utf-8")
        self.assert_closed(run(HERE, "--control-row", "--record", str(saved), "--verify"))
        self.assert_closed(run(HERE, "--control-row", "--record", str(self.root / "missing.json"), "--verify"))

    def test_missing_or_malformed_inputs_fail_closed(self):
        audit = self.copy / "claim_recheck_audit.py"
        original = audit.read_text(encoding="utf-8")
        audit.write_text("CLAIMS = (\n", encoding="utf-8")
        self.assert_closed(run(self.copy, "--json", "--verify"))
        audit.write_text(original, encoding="utf-8")
        (self.copy / "verify_pack_computations.py").write_text("print('not json')\n", encoding="utf-8")
        self.assert_closed(run(self.copy, "--control-row", "--json", "--verify"))
        audit.unlink()
        self.assert_closed(run(self.copy, "--json", "--verify"))

    def test_swapped_independence_labels_are_rejected_by_verify_and_separate_verifier(self):
        (self.copy.parent / "harness").mkdir()
        shutil.copytree(REPO / "harness" / "136", self.copy.parent / "harness" / "136")
        shutil.copy2(REPO / "coherence_pump.py", self.copy.parent / "coherence_pump.py")
        target = self.copy / "dual_checker_agreement.py"
        original = target.read_bytes()
        changed = nc.mutate(original, "dual_checker_independence_swapped", target)
        self.assertEqual(changed, vpc._nc_break(original, "dual_checker_independence_swapped"))
        # Limit this full-record test to the full run, keeping the C28 baseline
        # unchanged, so the edited script still prints counts 20/1 with every
        # checker passing, as in the originally undetected swap.
        start = b'    _by_id = {r["claim_id"]: r for r in rows}\n'
        end = b'    # The record is assembled from the rows above.\n'
        i, j = changed.index(start), changed.index(end)
        body = b"".join(b"    " + line for line in changed[i:j].splitlines(keepends=True))
        changed = changed[:i] + b"    if not nested_control:\n" + body + changed[j:]
        target.write_bytes(changed)

        printed = run(self.copy, "--json")
        self.assertEqual(printed.returncode, 0, printed.stderr)
        altered = json.loads(printed.stdout)
        rows = {r["claim_id"]: r for r in altered["rows"]}
        self.assertEqual(rows["C01"]["status"], "consistency-check")
        self.assertTrue(rows["C01"]["sharing"]["shares_inputs"])
        self.assertEqual(rows["C02"]["status"], "independent-agreement")
        self.assertFalse(rows["C02"]["sharing"]["shares_inputs"])
        self.assertEqual(altered["counts"]["consistency_checks"], 20)
        self.assertEqual(altered["counts"]["independent_agreements"], 1)

        verified = run(self.copy, "--json", "--verify")
        self.assert_closed(verified)
        self.assertIn("C01: recorded analysis differs from the traced execution", verified.stderr)
        self.assertIn("C02: recorded analysis differs from the traced execution", verified.stderr)

        # Give the separate verifier the altered record directly, as if the
        # target's own --verify had accepted it.
        result = vpc.check_dual_checker_agreement(self.copy, (0, printed.stdout))
        failed = {item["check"]: item for item in result.items if not item["ok"]}
        self.assertIn("analysis and verdicts equal separately traced execution", failed)
        self.assertIn("rows and sharing", failed)
        problems = failed["analysis and verdicts equal separately traced execution"]["got"]
        self.assertIn("C01: recorded analysis differs from separate trace", problems)
        self.assertIn("C02: recorded analysis differs from separate trace", problems)

        saved = self.root / "swapped.json"
        saved.write_text(printed.stdout, encoding="utf-8")
        self.assert_closed(run(HERE, "--record", str(saved), "--json", "--verify"))

    def test_verify_rejects_labels_inconsistent_with_recorded_analysis(self):
        altered = copy.deepcopy(self.rec)
        row = next(r for r in altered["rows"] if r["claim_id"] == "C02")
        row["status"] = "independent-agreement"
        row["counted_as_independent"] = True
        row["sharing"]["shares_inputs"] = False
        body = {k: v for k, v in altered.items() if k != "record_sha256"}
        altered["record_sha256"] = dc.sha(dc.canonical(body).encode("ascii"))
        problems = dc.check_labels(REPO, altered)
        self.assertTrue(any("C02: recorded sharing differs" in p for p in problems))
        self.assertTrue(any("C02: recorded status differs" in p for p in problems))
        self.assertEqual(dc.check_labels(REPO, self.rec), [])

    def test_trace_hook_error_fails_closed(self):
        target = self.copy / "dual_checker_agreement.py"
        source = target.read_text(encoding="utf-8")
        point = '                mode = args[1]\n'
        self.assertEqual(source.count(point), 1)
        target.write_text(source.replace(point, "                raise RuntimeError('trace fault')\n"),
                          encoding="utf-8")
        p = run(self.copy, "--control-row", "--json", "--verify")
        self.assert_closed(p)
        self.assertIn("execution tracing failed", p.stderr)

    def test_recursive_full_run_fails_closed(self):
        self.assert_closed(run(HERE, "--json", "--verify", extra_env={dc.ACTIVE_ENV: "1"}))

    def test_standard_library_only_and_no_local_paths(self):
        tree = ast.parse((HERE / "dual_checker_agreement.py").read_text(encoding="utf-8"))
        modules = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                modules.update(a.name.split(".")[0] for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.module:
                modules.add(n.module.split(".")[0])
        self.assertEqual(sorted(modules - set(sys.stdlib_module_names) - {"__future__"}), [])
        self.assertNotIn(str(REPO), self.full.stdout)
        self.assertNotIn(tempfile.gettempdir() + "/dual-checker", self.full.stdout)
        body = {k: v for k, v in self.rec.items() if k != "record_sha256"}
        self.assertEqual(self.rec["record_sha256"], dc.sha(dc.canonical(body).encode("ascii")))


if __name__ == "__main__":
    unittest.main()
