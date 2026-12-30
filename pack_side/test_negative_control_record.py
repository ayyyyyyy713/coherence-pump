"""Tests for the negative-control record of executable audit rows (pack-side only).

Broken-input and tamper cases use temporary copies and leave tracked inputs
and receipts unchanged.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import negative_control_record as nc

SCRIPT = HERE / "negative_control_record.py"
CONTROLS = HERE / "negative_control_record.json"
NOTE = HERE / "negative_control_record_note.md"


def run(args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=HERE, env=env,
                          capture_output=True, text=True, check=False)


class NegativeControlRecordTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = nc.source_digests(HERE.parent)
        cls.first = run(["--json"])
        cls.rec = json.loads(cls.first.stdout)

    def manifest(self, mutate=None, rehash=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = json.loads(CONTROLS.read_text(encoding="utf-8"))
        if mutate is not None:
            mutate(data)
        if rehash:
            for c in data["controls"]:
                c["control_sha256"] = nc.digest({k: v for k, v in c.items() if k != "control_sha256"})
        path = Path(tmp.name) / "controls.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def assert_closed(self, path, message):
        proc = run(["--controls", str(path), "--verify"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(message, proc.stderr)
        self.assertIn("No partial record", proc.stderr)

    def test_all_executable_rows_rejected(self):
        self.assertEqual(self.first.returncode, 0, self.first.stderr)
        r = self.rec
        self.assertTrue(r["ok"])
        ids = ["C%02d" % i for i in list(range(1, 11)) + list(range(20, 30))]
        self.assertEqual([x["claim_id"] for x in r["rows"]], ids)
        self.assertEqual(r["executable_rows"], 20)
        self.assertEqual(r["baseline_accepted_rows"], 20)
        self.assertEqual(r["rejected_controls"], 20)
        self.assertEqual(r["accepted_controls"], 0)
        self.assertEqual(r["unfinished_or_baseline_failed"], 0)
        self.assertEqual(r["commentary_only_rows"], 9)
        for row in r["rows"]:
            self.assertTrue(row["rejected"])
            self.assertTrue(row["rejection_reasons"])
            c = row["negative_control"]
            self.assertNotEqual(c["baseline_sha256"], c["broken_input_sha256"])

    def test_source_inputs_and_receipts_unchanged(self):
        self.assertTrue(self.rec["source_files_unchanged"])
        self.assertEqual(self.before, nc.source_digests(HERE.parent))

    def test_deterministic_text(self):
        proc = run(["--verify"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, nc.format_report(self.rec) + "verify: ok\n")
        self.assertIn("audit integrity is not theorem truth", proc.stdout)
        self.assertIn("closed is never certified", proc.stdout)

    def test_coverage_only(self):
        proc = run(["--check-controls", "--verify"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("control coverage: 20/20", proc.stdout)

    def test_missing_control_fails_closed(self):
        path = self.manifest(lambda d: d.__setitem__(
            "controls", [c for c in d["controls"] if c["claim_id"] != "C03"]))
        self.assert_closed(path, "C03: executable audit row has no negative control")

    def test_duplicate_control_fails_closed(self):
        path = self.manifest(lambda d: d["controls"].append(copy.deepcopy(d["controls"][0])))
        self.assert_closed(path, "duplicate negative control")

    def test_commentary_control_fails_closed(self):
        def change(d):
            extra = copy.deepcopy(d["controls"][0])
            extra["claim_id"] = "C11"
            d["controls"].append(extra)
        self.assert_closed(self.manifest(change, rehash=True), "C11: negative control names no executable audit row")

    def test_tampered_control_digest_fails_closed(self):
        path = self.manifest(lambda d: d["controls"][0].__setitem__("description", "changed"))
        self.assert_closed(path, "negative-control digest does not match")

    def test_unknown_mutation_fails_closed(self):
        path = self.manifest(lambda d: d["controls"][0].__setitem__("mutation", "none"), rehash=True)
        self.assert_closed(path, "unknown or mismatched negative control")

    def test_missing_or_malformed_manifest_fails_closed(self):
        path = self.manifest()
        path.unlink()
        self.assert_closed(path, "missing or not readable JSON")
        path.write_text("{", encoding="utf-8")
        self.assert_closed(path, "missing or not readable JSON")

    def test_classification(self):
        good = {"problems": [], "unfinished": False}
        bad = {"problems": ["different"], "unfinished": False}
        stopped = {"problems": ["timeout"], "unfinished": True}
        self.assertEqual(nc.classify(good, bad), "rejected")
        self.assertEqual(nc.classify(good, good), "accepted")
        self.assertEqual(nc.classify(good, stopped), "unfinished")
        self.assertEqual(nc.classify(bad, bad), "baseline_failed")

    def test_accepted_or_unfinished_control_fails_closed(self):
        for broken, expected in (
            ({"exit_codes": [0], "problems": [], "unfinished": False}, "accepted"),
            ({"exit_codes": [], "problems": ["timeout"], "unfinished": True}, "unfinished"),
        ):
            def fake(repo, exp, control, broken=broken):
                if control is None:
                    return {"exit_codes": [s["exit_code"] for s in exp["steps"]],
                            "problems": [], "unfinished": False}
                return dict(broken, baseline_sha256="0" * 64, broken_input_sha256="1" * 64)
            with mock.patch.object(nc, "run_row", side_effect=fake):
                rec = nc.build_report()
                out = io.StringIO()
                with mock.patch.object(nc, "build_report", return_value=rec), contextlib.redirect_stdout(out):
                    code = nc.main(["--verify"])
            self.assertFalse(rec["ok"])
            self.assertEqual(code, 1)
            self.assertEqual(rec["rejected_controls"], 0)
            self.assertIn("C01: negative control " + expected, rec["problems"])

    def test_changed_preregistered_expectation_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            stored = Path(tmp) / "stored.json"
            data = json.loads((HERE / "preregistered_checks.json").read_text(encoding="utf-8"))
            data["rows"][0]["expectation"]["steps"][0]["exit_code"] = 7
            stored.write_text(json.dumps(data), encoding="utf-8")
            live, _ = nc.executable_claims(HERE / "claim_recheck_audit.py")
            with self.assertRaisesRegex(nc.ControlError, "differs from the pre-registered expectation"):
                nc.load_controls(CONTROLS, live, stored)

    def test_stdlib_only(self):
        for script in (SCRIPT, HERE / "verify_pack_computations.py"):
            tree = ast.parse(script.read_text(encoding="utf-8"))
            mods = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    mods.update(a.name.split(".")[0] for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    mods.add(node.module.split(".")[0])
            self.assertTrue(mods <= set(sys.stdlib_module_names), mods - set(sys.stdlib_module_names))

    def test_note_status_and_uncovered(self):
        text = NOTE.read_text(encoding="utf-8")
        self.assertIn("20/20", text)
        self.assertIn("Audit integrity is not theorem truth", text)
        for stage in self.rec["uncovered_stages"]:
            self.assertIn(stage["stage"], text)
        expected = next(line for line in (HERE / "preregistered_checks_note.md")
                        .read_text(encoding="utf-8").splitlines() if line.startswith("**Status.**"))
        self.assertEqual(text.rstrip("\n").splitlines()[-1], expected)


if __name__ == "__main__":
    unittest.main()
