"""Tests for open_row_quotient.py (pack-side only)."""

from __future__ import annotations

import ast
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import open_row_quotient as oq
import residual_ledger as rl

HERE = Path(__file__).resolve().parent


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HERE / "open_row_quotient.py"), *args],
        cwd=HERE, capture_output=True, text=True, timeout=120, check=False,
    )


class OpenRowQuotientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = oq.build_report()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="open-row-quotient-test-")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.csv"

    def changed(self, edit):
        with rl.default_ledger_path().open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            fields = list(reader.fieldnames or [])
            rows = list(reader)
        rows = edit(rows)
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
        self.path.write_bytes(stream.getvalue().encode("utf-8"))
        return self.path

    def edit_row(self, instance, **values):
        def edit(rows):
            for row in rows:
                if row["instance"] == instance:
                    row.update(values)
            return rows
        return self.changed(edit)

    def assert_closed(self, path, message):
        proc = run("--ledger", str(path), "--json", "--verify")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(message, proc.stderr)
        self.assertIn("No partial report.", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc

    def test_partition(self):
        r = self.record
        self.assertEqual(r["counts"], {
            "rows": 97, "closed": 41, "held": 0, "open": 56, "prefix_classes": 3,
            "prefix_class_rows": 18, "singleton_groups": 38, "groups": 41})
        classes = [g for g in r["groups"] if g["kind"] == "prefix_charge_class"]
        self.assertEqual(
            [(g["group_id"], g["recorded_charge"], len(g["members"])) for g in classes],
            [("prefix-only-n20-ov0", 167659, 6),
             ("prefix-only-n30-ov0", 156292, 6),
             ("prefix-only-n40-ov0", 441800, 6)])
        ledger = {row.instance: row for row in rl.load_ledger(rl.default_ledger_path())}
        for g in classes:
            for m in g["members"]:
                self.assertIn("-ov0-", m)
                self.assertEqual(ledger[m].fallback_charge, g["recorded_charge"])

    def test_matches_open_rows(self):
        import open_row_residual_structure as ors
        other = ors.build_report(rl.default_ledger_path())
        members = [m for g in self.record["groups"] for m in g["members"]]
        self.assertEqual(len(members), len(set(members)))
        self.assertEqual(sorted(members), sorted(r["instance"] for r in other["open_rows"]))
        self.assertTrue(all(g["state"] == "open" for g in self.record["groups"]))
        self.assertEqual(self.record["open_charge_sum"], other["open_charge_sum"])

    def test_named_residual(self):
        parts = self.record["named_residual"]["parts"]
        self.assertEqual(
            [(p["name"], p["rows"], p["oracle"]) for p in parts],
            [
                ("ov4 excess-charge suffix rows", 12, {"SAT": 0, "UNSAT": 12}),
                ("random3sat/4.26", 22, {"SAT": 10, "UNSAT": 12}),
                ("mod3-tseitin/unbalanced", 4, {"SAT": 0, "UNSAT": 4}),
            ])
        self.assertTrue(all("-ov4-" in m for m in parts[0]["members"]))

    def test_label_and_bound(self):
        self.assertEqual(self.record["label"], "grouping by prefix-only baseline charge, not formula equivalence")
        self.assertIs(self.record["formula_equivalence_claimed"], False)
        self.assertEqual(self.record["declared_bound"], 100000)
        self.assertIn("every row in the partition stays open", self.record["verdict"])
        self.assertIn("closed is never certified", self.record["verdict"])

    def test_deterministic_and_read_only(self):
        before = rl.default_ledger_path().read_bytes()
        a = run("--json", "--verify")
        b = run("--json", "--verify")
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(json.loads(a.stdout), self.record)
        text = run("--verify")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("verify: ok", text.stdout)
        self.assertEqual(before, rl.default_ledger_path().read_bytes())

    def test_row_order_and_timing_do_not_change_record(self):
        def edit(rows):
            for row in rows:
                row["solver_ms"] = "12345"
            return list(reversed(rows))
        self.assertEqual(oq.build_report(self.changed(edit)), self.record)

    def test_changed_prefix_charge_fails_closed(self):
        path = self.edit_row("suffix-flip-n20-ov0-0", fallback_charge="167660")
        self.assert_closed(path, "unexpected excess-charge suffix row")

    def test_changed_closed_state_fails_closed(self):
        random = self.record["named_residual"]["parts"][1]["members"][0]
        path = self.edit_row(random, fallback_charge="1")
        self.assert_closed(path, "verification failed")

    def test_residual_charge_change_within_open_rows_changes_partition(self):
        random = self.record["named_residual"]["parts"][1]["members"][0]
        rec = oq.build_report(self.edit_row(random, fallback_charge="100001"))
        self.assertNotEqual(rec["partition_sha256"], self.record["partition_sha256"])

    def test_verdict_change_fails_verification(self):
        part = self.record["named_residual"]["parts"][1]["members"][0]
        row = next(r for r in rl.load_ledger(rl.default_ledger_path()) if r.instance == part)
        flipped = "UNSAT" if row.oracle == "SAT" else "SAT"
        path = self.edit_row(part, oracle=flipped, solver=flipped)
        self.assert_closed(path, "random3sat/4.26 oracle verdicts differ")

    def test_unknown_open_family_fails_closed(self):
        part = self.record["named_residual"]["parts"][2]["members"][0]
        self.assert_closed(self.edit_row(part, family="other/unknown"), "has no named partition group")

    def test_suffix_family_mismatch_fails_closed(self):
        self.assert_closed(
            self.edit_row("suffix-flip-n20-ov0-0", family="suffix/drop-clause"),
            "unexpected suffix instance")

    def test_missing_and_malformed_ledger_fails_closed(self):
        proc = self.assert_closed(self.path, "input cannot be read or classified")
        self.assertNotIn(str(self.path), proc.stderr)
        self.assert_closed(self.edit_row("suffix-flip-n20-ov0-0", fallback_charge="many"),
                           "input cannot be read or classified")
        self.assert_closed(self.changed(lambda rows: rows + [dict(rows[0])]),
                           "input cannot be read or classified")
        self.assert_closed(self.changed(lambda rows: []), "ledger has no rows")

    def test_changed_bound_fails_closed(self):
        with mock.patch.object(oq.rds, "DEFAULT_CHARGE_BOUND", 200000):
            with self.assertRaises(oq.QuotientError):
                oq.build_report()

    def test_stdlib_and_pack_imports_only(self):
        tree = ast.parse((HERE / "open_row_quotient.py").read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                mods.add((node.module or "").split(".")[0])
        allowed = set(sys.stdlib_module_names) | {
            "__future__", "prefix_baseline_attribution", "residual_dual_specialize", "residual_ledger"}
        self.assertEqual(sorted(mods - allowed), [])

    def test_note_status_and_uncovered(self):
        text = (HERE / "open_row_quotient_note.md").read_text(encoding="utf-8")
        self.assertIn("grouping by prefix-only baseline charge, not formula equivalence", text)
        for s in self.record["uncovered_stages"]:
            self.assertIn(s["stage"], text)
            self.assertIn(s["why"], text)
        self.assertEqual(text.strip().splitlines()[-1], next(
            line for line in (HERE / "preregistered_checks_note.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("**Status.**")))


if __name__ == "__main__":
    unittest.main()
