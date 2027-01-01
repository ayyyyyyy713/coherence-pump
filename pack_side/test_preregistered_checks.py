"""Tests for the pre-registered checks of executable audit rows (pack-side only)."""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "preregistered_checks.py"
STORED = HERE / "preregistered_checks.json"
NOTE = HERE / "preregistered_checks_note.md"


def run(args, cwd=HERE):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


class PreregisteredChecksTest(unittest.TestCase):
    def test_verify_ok(self):
        proc = run(["--verify"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("executable rows: 23  stored rows: 23  matched rows: 23", proc.stdout)
        self.assertIn("recorded spec changes: 12  spec changes used: 0", proc.stdout)
        self.assertIn("goal fixed before run: 23/23", proc.stdout)
        self.assertIn("uncovered stages (7):", proc.stdout)
        self.assertIn("verify: ok", proc.stdout)
        self.assertIn("closed is never certified", proc.stdout)

    def test_json_deterministic(self):
        a = run(["--json"])
        b = run(["--json"])
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(a.stdout, b.stdout)
        rec = json.loads(a.stdout)
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["executable_rows"], 23)
        self.assertEqual(rec["matched_rows"], 23)
        self.assertEqual(len(rec["rows"]), 23)
        self.assertEqual(len(rec["uncovered_stages"]), 7)
        ids = [r["claim_id"] for r in rec["rows"]]
        self.assertEqual(ids, sorted(ids))
        self.assertIn("C27", ids)
        self.assertNotIn("C11", ids)
        for row in rec["rows"]:
            self.assertTrue(row["goal_fixed_before_run"])
            self.assertTrue(row["generator_independent"])
            self.assertTrue(row["live_matches_stored"])
            self.assertEqual(row["expectation_sha256"], row["recomputed_expectation_sha256"])
            self.assertEqual(len(row["expectation_sha256"]), 64)

    def test_c21_expected_exit_codes(self):
        rec = json.loads(run(["--json"]).stdout)
        row = next(r for r in rec["rows"] if r["claim_id"] == "C21")
        self.assertEqual(row["exit_codes"], [0, 1])

    def _mutated(self, mutate):
        data = json.loads(STORED.read_text(encoding="utf-8"))
        mutate(data)
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(data, tmp)
        tmp.close()
        return Path(tmp.name)

    def test_changed_marker_without_spec_change_fails_closed(self):
        def mutate(data):
            row = next(r for r in data["rows"] if r["claim_id"] == "C01")
            row["expectation"]["steps"][0]["stdout_markers"][0] = "changed marker"
            body = json.dumps(row["expectation"], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            row["expectation_sha256"] = hashlib.sha256(body.encode("ascii")).hexdigest()
        path = self._mutated(mutate)
        proc = run(["--stored", str(path), "--verify"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("expectation changed without a recorded spec change", proc.stdout)

    def test_digest_tamper_fails_closed(self):
        def mutate(data):
            row = next(r for r in data["rows"] if r["claim_id"] == "C02")
            row["expectation_sha256"] = "0" * 64
        path = self._mutated(mutate)
        proc = run(["--stored", str(path), "--verify"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("stored expectation digest does not match", proc.stdout)

    def test_recorded_spec_change_allows_changed_expectation(self):
        def mutate(data):
            row = next(r for r in data["rows"] if r["claim_id"] == "C01")
            previous = row["expectation_sha256"]
            row["expectation"]["steps"][0]["stdout_markers"][0] = "changed marker"
            body = json.dumps(row["expectation"], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            new = hashlib.sha256(body.encode("ascii")).hexdigest()
            row["expectation_sha256"] = new
            live = previous
            data["spec_changes"] = [{
                "claim_id": "C01",
                "previous_expectation_sha256": new,
                "new_expectation_sha256": live,
                "note": "recorded spec change for the test",
            }]
        path = self._mutated(mutate)
        proc = run(["--stored", str(path), "--verify"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("spec changes used: 1", proc.stdout)

    def test_wrong_spec_change_does_not_allow_drift(self):
        def mutate(data):
            row = next(r for r in data["rows"] if r["claim_id"] == "C01")
            row["expectation"]["steps"][0]["stdout_markers"][0] = "changed marker"
            body = json.dumps(row["expectation"], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            row["expectation_sha256"] = hashlib.sha256(body.encode("ascii")).hexdigest()
            data["spec_changes"] = [{
                "claim_id": "C01",
                "previous_expectation_sha256": "1" * 64,
                "new_expectation_sha256": "2" * 64,
                "note": "does not name the digests",
            }]
        path = self._mutated(mutate)
        proc = run(["--stored", str(path), "--verify"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("expectation changed without a recorded spec change", proc.stdout)

    def test_goal_not_fixed_fails_closed(self):
        def mutate(data):
            data["rows"][0]["goal_fixed_before_run"] = False
        path = self._mutated(mutate)
        proc = run(["--stored", str(path), "--verify"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("goal_fixed_before_run is not true", proc.stdout)

    def test_missing_row_fails_closed(self):
        def mutate(data):
            data["rows"] = [r for r in data["rows"] if r["claim_id"] != "C03"]
        path = self._mutated(mutate)
        proc = run(["--stored", str(path), "--verify"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("C03: executable audit row has no stored expectation", proc.stdout)

    def test_missing_stored_file_fails_closed(self):
        proc = run(["--stored", str(HERE / "no-such-preregistered.json"), "--verify"])
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertIn("not found", proc.stderr)
        self.assertIn("No partial record", proc.stderr)

    def test_malformed_stored_file_fails_closed(self):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        tmp.write("{")
        tmp.close()
        proc = run(["--stored", tmp.name, "--verify"])
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertIn("No partial record", proc.stderr)

    def test_stdlib_only(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mods.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        self.assertTrue(mods <= set(sys.stdlib_module_names), mods - set(sys.stdlib_module_names))

    def test_note_status_and_uncovered(self):
        text = NOTE.read_text(encoding="utf-8")
        self.assertIn("23 executable", text)
        self.assertIn("23/23", text)
        self.assertIn("claim_command_execution", text)
        self.assertIn("git_history_ordering", text)
        self.assertIn(
            "**Status.** Pack-side utility and commentary. Not a production in the auditor. "
            "Does not write \\(\\dot{E}\\). Does not become a face. Schema remains `mbcad.receipt.v0`.",
            text,
        )


if __name__ == "__main__":
    unittest.main()
