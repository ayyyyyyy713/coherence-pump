"""Tests for checked_negative_results.md (pack-side only). Run:
python -m unittest test_checked_negative_results   (from pack_side/)

Every executable witness is rerun here and must reproduce its documented
negative or fail-closed outcome. Temporary files live outside the repository.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = HERE / "checked_negative_results.md"
OUTCOMES = ("did not hold", "fails closed", "unverified-commentary-only")
COLUMNS = (
    "ID", "Claim tested", "Outcome", "Exact reproducible command or witness",
    "Observed result", "What it rules out for future builds", "Human reviewed",
)


def _rows():
    rows = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        if line.startswith("| N"):
            rows.append([c.strip() for c in line.strip().strip("|").split(" | ")])
    return rows


def _run(args, stdin=None):
    return subprocess.run(
        [sys.executable, *args], cwd=HERE, input=stdin,
        capture_output=True, text=True, timeout=300,
    )


def _emit_then_verify(emit_args):
    emit = _run(emit_args)
    with tempfile.TemporaryDirectory(prefix="checked-negative-") as tmp:
        split = Path(tmp) / "SPLIT.json"
        split.write_text(emit.stdout, encoding="utf-8")
        verify = _run(["verify_split_record.py", "--record", str(split)])
    return emit, verify


def _raw_receipts(tmp):
    raw = Path(tmp) / "RAW.jsonl"
    lines = [
        json.dumps(json.loads(line)["receipt"], sort_keys=True)
        for line in (HERE / "receipts_v0_recorded.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    raw.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return raw


class TestLedgerShape(unittest.TestCase):
    def test_header_and_columns(self):
        header = [l for l in LEDGER.read_text(encoding="utf-8").splitlines() if l.startswith("| ID |")]
        self.assertEqual(len(header), 1)
        self.assertEqual(
            tuple(c.strip() for c in header[0].strip().strip("|").split(" | ")), COLUMNS
        )
        for row in _rows():
            self.assertEqual(len(row), len(COLUMNS), row[0])

    def test_ids_unique_well_formed_sequential(self):
        ids = [r[0] for r in _rows()]
        self.assertEqual(len(ids), len(set(ids)))
        for i in ids:
            self.assertRegex(i, r"^N\d\d$")
        self.assertEqual(ids, ["N%02d" % n for n in range(1, len(ids) + 1)])
        self.assertGreaterEqual(len(ids), 5)
        self.assertLessEqual(len(ids), 9)

    def test_outcomes_and_human_reviewed(self):
        for row in _rows():
            self.assertIn(row[2], OUTCOMES, row[0])
            self.assertIn(row[6], ("yes", "no"), row[0])
            self.assertEqual(row[6], "no", row[0])
            for cell in (row[1], row[3], row[4], row[5]):
                self.assertTrue(cell, row[0])

    def test_referenced_files_exist(self):
        text = LEDGER.read_text(encoding="utf-8")
        for name in re.findall(r"`(pack_side/[A-Za-z0-9_./]+)`", text):
            self.assertTrue((HERE.parent / name).exists(), name)


class TestWitnessesReproduce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.by_id = {r[0]: r for r in _rows()}

    def test_every_row_has_a_witness_check(self):
        checks = {n for n in dir(self) if re.match(r"^test_N\d\d_", n)}
        self.assertEqual({n[5:8] for n in checks}, set(self.by_id))

    def test_N01_ledger_split_not_anchored(self):
        emit, verify = _emit_then_verify(["residual_dual_specialize.py", "--emit-split"])
        self.assertEqual(emit.returncode, 0)
        self.assertEqual(verify.returncode, 1)
        for m in ("anchor: FAILED", "spec sha256:       0087f84d3859",
                  "input sha256:      077ab07ebdf9", "derivation sha256: b4dc1c7b1154"):
            self.assertIn(m, verify.stdout)
        for m in ("shape: ok", "steps: ok", "output: ok"):
            self.assertIn(m, verify.stdout)

    def test_N02_dynamic_thesis_split_not_anchored(self):
        emit, verify = _emit_then_verify(
            ["residual_dual_specialize.py", "--receipts", "--emit-split", "--dynamic", "thesis"]
        )
        self.assertEqual(emit.returncode, 0)
        self.assertEqual(verify.returncode, 1)
        self.assertIn("anchor: FAILED", verify.stdout)
        self.assertIn("anchor mismatch: derivation_sha256 6a2075af8fd4", verify.stdout)
        self.assertIn("derivation sha256: 6a2075af8fd4", verify.stdout)

    def test_N03_bare_receipt_lines_rejected_by_separate_verifier(self):
        with tempfile.TemporaryDirectory(prefix="checked-negative-") as tmp:
            raw = _raw_receipts(tmp)
            self.assertEqual(len(raw.read_text(encoding="utf-8").splitlines()), 6)
            p = _run(["verify_split_record.py", "--receipts", str(raw)])
            q = _run(["residual_dual_specialize.py", "--receipts", str(raw)])
        self.assertEqual(p.returncode, 1)
        self.assertIn("receipt line 1 must be a {key, receipt} wrapper", p.stderr)
        self.assertEqual(q.returncode, 0)

    def test_N04_solver_ms_dynamic_refused(self):
        p = _run(["residual_dual_specialize.py", "--dynamic", "solver_ms"])
        self.assertEqual(p.returncode, 1)
        self.assertIn("['solver_ms'] is non-residual and cannot be dynamic. No partial result.", p.stderr)

    def test_N05_max_steps_hit_not_closed(self):
        p = _run(["residual_dual_order.py"])
        self.assertEqual(p.returncode, 0)
        self.assertIn("fail-closed demo (max_steps=2): closed=False period=None", p.stdout)

    def test_N06_fallback_charge_dynamic_closes_nothing(self):
        p = _run(["residual_dual_specialize.py", "--dynamic", "fallback_charge"])
        self.assertEqual(p.returncode, 0)
        self.assertIn("rows: 97  closed: 0  held: 0  open: 97", p.stdout)
        self.assertIn("undecidable: close-pre-branch-exit=25, close-charge-within-bound=72", p.stdout)

    def test_N07_ledger_not_fully_closed(self):
        p = _run(["residual_dual_specialize.py"])
        self.assertEqual(p.returncode, 0)
        self.assertIn("rows: 97  closed: 41  held: 0  open: 56", p.stdout)

    def test_N08_commentary_only_rows_unverified(self):
        p = _run(["claim_recheck_audit.py", "--json"])
        self.assertEqual(p.returncode, 0)
        rec = json.loads(p.stdout)
        self.assertEqual(rec["summary"]["commentary_only"], 9)
        self.assertEqual(rec["summary"]["skipped_unverified"], 9)
        for row in rec["claims"]:
            if row["kind"] == "commentary-only":
                self.assertEqual(row["status"], "skipped-unverified")
        self.assertEqual(self.by_id["N08"][2], "unverified-commentary-only")

    def test_N09_detector_silence_on_open_rows(self):
        p = _run(["mod3_tseitin_gf3.py", "--n09", "--verify"])
        self.assertEqual(p.returncode, 0, p.stderr)
        marker = ("N09 detector silence: 280/280 cells on 56 open rows; "
                  "ledger rules reading det_pair or det_affine: 0/7")
        self.assertIn(marker, p.stdout)
        row = self.by_id["N09"]
        self.assertEqual(row[2], "did not hold")
        self.assertIn(marker, row[4])

    def test_witnesses_write_nothing_in_repo(self):
        before = sorted(p.name for p in HERE.iterdir())
        _emit_then_verify(["residual_dual_specialize.py", "--emit-split"])
        _run(["residual_dual_specialize.py"])
        self.assertEqual(sorted(p.name for p in HERE.iterdir()), before)


if __name__ == "__main__":
    unittest.main()
