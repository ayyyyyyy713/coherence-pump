"""Tests for mod3_tseitin_gf3.py (pack-side only)."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mod3_tseitin_gf3 as gf3

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
OPEN = [
    "tseitin3-N10-s0-unbalanced",
    "tseitin3-N10-s2-unbalanced",
    "tseitin3-N12-s2-unbalanced",
    "tseitin3-N8-s2-unbalanced",
]


class TestMod3TseitinGF3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test-mod3-tseitin-gf3-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "harness/136/instances").mkdir(parents=True)
        (self.root / "pack_side").mkdir()
        shutil.copy2(REPO / "harness/136/ledger.csv", self.root / "harness/136/ledger.csv")
        for p in (REPO / "harness/136/instances").glob("tseitin3-*.cnf"):
            shutil.copy2(p, self.root / "harness/136/instances" / p.name)
        shutil.copy2(HERE / "checked_negative_results.md", self.root / "pack_side/checked_negative_results.md")

    def run_cli(self, *args, root=True):
        prefix = ["--root", str(self.root)] if root else []
        return subprocess.run(
            [sys.executable, str(HERE / "mod3_tseitin_gf3.py"), *prefix, *args],
            cwd=HERE, capture_output=True, text=True, timeout=60,
        )

    def assert_fails_closed(self, *args):
        p = self.run_cli(*args)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(p.stdout, "")
        self.assertIn("No partial report.", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def cnf(self, name="tseitin3-N8-s2-unbalanced"):
        return self.root / "harness/136/instances" / (name + ".cnf")

    def change_ledger(self, instance, column, value):
        path = self.root / "harness/136/ledger.csv"
        with path.open(newline="", encoding="utf-8") as f:
            table = list(csv.DictReader(f))
        for row in table:
            if row["instance"] == instance:
                row[column] = value
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(table[0]), lineterminator="\r\n")
            writer.writeheader()
            writer.writerows(table)

    def test_all_24_decode(self):
        rec = gf3.build_report()
        self.assertEqual(len(rec["instances"]), 24)
        unbalanced = [i for i in rec["instances"] if i["family"] == "mod3-tseitin/unbalanced"]
        balanced = [i for i in rec["instances"] if i["family"] == "mod3-tseitin/balanced"]
        self.assertEqual(len(unbalanced), 12)
        self.assertEqual(len(balanced), 12)
        self.assertTrue(all(i["side_sums_mod3"] == [1, 0] for i in unbalanced))
        self.assertTrue(all(i["side_sums_mod3"] == [0, 0] for i in balanced))

    def test_four_open_rows_flagged_and_remain_open(self):
        rec = gf3.build_report()
        self.assertEqual(rec["open_rows_flagged"], OPEN)
        flagged = [i for i in rec["instances"] if i["instance"] in OPEN]
        for i in flagged:
            self.assertEqual(i["state"], "open")
            self.assertEqual(i["flag"], "immediate GF(3) imbalance obstruction")
        self.assertEqual(rec["counts"]["open"], 56)
        self.assertEqual(rec["declared_bound"], 100000)

    def test_balanced_does_not_imply_sat(self):
        rec = gf3.build_report()
        balanced_unsat = [i for i in rec["instances"]
                          if i["family"] == "mod3-tseitin/balanced" and i["oracle"] == "UNSAT"]
        self.assertEqual(len(balanced_unsat), 6)
        self.assertTrue(all(not i["gf3_imbalance_obstruction"] for i in balanced_unsat))

    def test_upstream_scope_and_recorded_silence(self):
        rec = gf3.build_report()
        self.assertEqual(rec["upstream"]["pinned_commit"],
                         "ca3791673e311a33091645383ea382ae830201b2")
        self.assertEqual(rec["upstream"]["calculus"], "parity over GF(2) only")
        self.assertEqual(rec["counts"]["det_affine_silent"], 24)

    def test_deterministic_json_and_read_only(self):
        before = {p.relative_to(self.root).as_posix(): p.read_bytes()
                  for p in self.root.rglob("*") if p.is_file()}
        a = self.run_cli("--json", "--verify")
        b = self.run_cli("--json", "--verify")
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(a.stdout, b.stdout)
        rec = json.loads(a.stdout)
        recorded = rec.pop("record_sha256")
        self.assertEqual(recorded, gf3.digest(rec))
        after = {p.relative_to(self.root).as_posix(): p.read_bytes()
                 for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_missing_and_extra_cnf_fail_closed(self):
        p = self.cnf()
        data = p.read_bytes()
        p.unlink()
        self.assert_fails_closed("--json", "--verify")
        p.write_bytes(data)
        shutil.copy2(p, p.parent / "tseitin3-extra.cnf")
        self.assert_fails_closed("--verify")

    def test_malformed_cnf_fails_closed(self):
        p = self.cnf()
        data = p.read_bytes()
        cases = [
            b"",
            b"\xff",
            data.replace(b"p cnf 24 64", b"p cnf 24 63"),
            data.replace(b"1 2 3 0", b"1 2 99 0", 1),
            data.replace(b"1 2 3 0", b"1 2 3", 1),
            data.replace(b"1 2 3 0", b"1 2 2 0", 1),
            b"\n".join(data.splitlines()[:2] + data.splitlines()[3:]) + b"\n",
        ]
        for case in cases:
            with self.subTest(case=case[:40]):
                p.write_bytes(case)
                self.assert_fails_closed("--json", "--verify")

    def test_block_that_is_not_gf3_fails_closed(self):
        p = self.cnf()
        lines = p.read_bytes().splitlines(keepends=True)
        lines[1] = lines[2]
        p.write_bytes(b"".join(lines))
        self.assert_fails_closed("--verify")

    def test_changed_valid_charge_fails_closed(self):
        p = self.cnf()
        lines = p.read_bytes().splitlines(keepends=True)
        lines[1:5] = [b"-1 2 0\n", b"-2 1 0\n", b"-2 3 0\n", b"-3 2 0\n"]
        p.write_bytes(b"".join(lines))
        decoded = gf3.decode_cnf(p.read_bytes(), p.stem)
        self.assertEqual(decoded["side_sums_mod3"], [0, 0])
        self.assert_fails_closed("--json", "--verify")

    def test_ledger_mismatch_or_missing_fails_closed(self):
        self.change_ledger("tseitin3-N8-s2-unbalanced", "family", "mod3-tseitin/balanced")
        self.assert_fails_closed("--verify")
        (self.root / "harness/136/ledger.csv").unlink()
        self.assert_fails_closed("--verify")

    def test_open_state_change_rejected_by_verify(self):
        self.change_ledger("tseitin3-N8-s2-unbalanced", "fallback_charge", "1")
        self.assert_fails_closed("--json", "--verify")

    def test_n09_recheck(self):
        p = self.run_cli("--n09", "--json", "--verify")
        self.assertEqual(p.returncode, 0, p.stderr)
        rec = json.loads(p.stdout)
        self.assertEqual(rec["open_rows"], 56)
        self.assertEqual(rec["cells"], 280)
        self.assertEqual(rec["silent_cells"], 280)
        self.assertEqual(rec["ledger_rule_count"], 7)
        self.assertEqual(rec["rules_reading_det_pair_or_det_affine"], [])

    def test_n09_detector_change_fails_closed(self):
        for detector in gf3.DETECTORS:
            with self.subTest(detector=detector):
                self.change_ledger("tseitin3-N8-s2-unbalanced", detector, "1")
                self.assert_fails_closed("--n09", "--verify")
                self.assert_fails_closed("--verify")
                self.change_ledger("tseitin3-N8-s2-unbalanced", detector, "0")
        self.change_ledger("tseitin3-N8-s2-unbalanced", "det_affine", "2")
        self.assert_fails_closed("--n09", "--verify")

    def test_n09_recorded_row_change_fails_closed(self):
        p = self.root / "pack_side/checked_negative_results.md"
        text = p.read_text(encoding="utf-8")
        row = next(l for l in text.splitlines(keepends=True) if l.startswith("| N09 |"))
        for changed in (
            text.replace(row, ""),
            text.replace(row, row + row),
            text.replace(row, row.replace("280/280", "279/280")),
            text.replace(row, row.replace("0/7", "1/7")),
        ):
            p.write_text(changed, encoding="utf-8")
            self.assert_fails_closed("--n09", "--verify")
        p.unlink()
        self.assert_fails_closed("--n09", "--verify")

    def test_timing_change_does_not_change_record(self):
        before = gf3.build_report(self.root)
        self.change_ledger("tseitin3-N8-s2-unbalanced", "solver_ms", "999")
        self.assertEqual(before, gf3.build_report(self.root))

    def test_note_is_commentary_beside_neighbor_170(self):
        note = (HERE / "mod3_tseitin_gf3_note.md").read_text(encoding="utf-8")
        self.assertIn("complements neighbor 170", note)
        self.assertIn("different calculus on different graphs", note)
        self.assertIn("closed is never certified", note)


if __name__ == "__main__":
    unittest.main()
