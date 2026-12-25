"""Tests for statement_anchor_check (pack-side only). Run:
python -m unittest test_statement_anchor_check   (from pack_side/)

Drift cases copy the repository's pack_side/ and harness/ into a temporary
directory outside the repository and change only the copy.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import claim_recheck_audit as cra
import statement_anchor_check as sac

HERE = Path(__file__).resolve().parent


def _statement(claim_id, statements=sac.STATEMENTS):
    return next(s for s in statements if s.claim_id == claim_id)


def _replace_statement(claim_id, **changes):
    return tuple(
        dataclasses.replace(s, **changes) if s.claim_id == claim_id else s
        for s in sac.STATEMENTS
    )


class _CopyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="statement-anchor-")
        self.repo = Path(self._tmp.name) / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(cra.REPO / "pack_side", self.repo / "pack_side", ignore=ignore)
        shutil.copytree(cra.REPO / "harness", self.repo / "harness", ignore=ignore)

    def tearDown(self):
        self._tmp.cleanup()

    def note(self, rel):
        return self.repo / rel

    def edit(self, rel, old, new):
        """Replace every occurrence, so the anchor is gone from the note."""
        p = self.note(rel)
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text)
        p.write_text(text.replace(old, new), encoding="utf-8")

    def row(self, record, claim_id):
        return next(r for r in record["claims"] if r["claim_id"] == claim_id)


class TestLiveStatements(_CopyCase):
    def test_all_live_claims_anchored(self):
        rows = sac.check_all(cra.CLAIMS)
        self.assertEqual(len(rows), 22)
        for r in rows:
            self.assertEqual(r["statement_status"], "anchored", (r["claim_id"], r["problems"]))
            self.assertEqual(r["source_sha256"], r["recorded_source_sha256"])

    def test_recorded_hashes_are_current_file_hashes(self):
        for s in sac.STATEMENTS:
            got = hashlib.sha256((cra.REPO / s.source).read_bytes()).hexdigest()
            self.assertEqual(got, s.source_sha256, s.claim_id)

    def test_registry_matches_claims_both_ways(self):
        self.assertEqual(
            sorted(s.claim_id for s in sac.STATEMENTS), sorted(c.claim_id for c in cra.CLAIMS)
        )
        sources = {c.claim_id: c.source for c in cra.CLAIMS}
        for s in sac.STATEMENTS:
            self.assertEqual(s.source, sources[s.claim_id])

    def test_audit_rows_carry_statement_block(self):
        rec = cra.audit()
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["summary"]["statement_anchored"], 22)
        self.assertEqual(rec["summary"]["statement_drift"], 0)
        for r in rec["claims"]:
            self.assertEqual(r["statement"]["status"], "anchored")
            self.assertEqual(r["statement"]["recorded_source_sha256"], _statement(r["claim_id"]).source_sha256)

    def test_cli(self):
        for args in ([], ["--json"]):
            p = subprocess.run([sys.executable, "statement_anchor_check.py", *args], cwd=HERE,
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        rec = json.loads(p.stdout)
        self.assertEqual(rec["summary"], {"claims": 22, "anchored": 22, "drift": 0})


class TestDriftFailsClosed(_CopyCase):
    def test_source_note_sha256_drift(self):
        p = self.note("pack_side/residual_ledger_note.md")
        p.write_text(p.read_text(encoding="utf-8") + "\nAdded line.\n", encoding="utf-8")
        rec = cra.audit(repo=self.repo)
        self.assertFalse(rec["ok"])
        row = self.row(rec, "C02")
        self.assertEqual(row["status"], cra.FAILED)
        self.assertEqual(row["statement"]["status"], "drift")
        self.assertTrue(any("source note sha256" in x for x in row["statement"]["problems"]))
        self.assertEqual(rec["summary"]["statement_drift"], 1)

    def test_commentary_source_drift_is_failed_not_skipped(self):
        p = self.note("pack_side/ris13_residuals.md")
        p.write_text(p.read_text(encoding="utf-8") + "\nAdded line.\n", encoding="utf-8")
        rec = cra.audit(repo=self.repo)
        row = self.row(rec, "C11")
        self.assertEqual(row["status"], cra.FAILED)
        self.assertNotEqual(row["status"], cra.SKIPPED)
        self.assertFalse(rec["ok"])

    def test_quiet_center_log_append_is_drift_for_c20(self):
        p = self.note("pack_side/quiet_center_log.md")
        p.write_text(p.read_text(encoding="utf-8") + "[2026-12-21] residual: extra line.\n", encoding="utf-8")
        row = self.row(cra.audit(repo=self.repo), "C20")
        self.assertEqual(row["statement"]["status"], "drift")

    def test_anchor_changed_in_source_note(self):
        self.edit("pack_side/residual_dual_specialize_note.md", "71ec6117d24e", "71ec6117d24f")
        rows = {r["claim_id"]: r for r in sac.check_all(cra.CLAIMS, repo=self.repo)}
        self.assertIn("71ec6117d24e", rows["C07"]["missing_anchors"])
        self.assertEqual(rows["C07"]["statement_status"], "drift")

    def test_count_anchor_changed_in_source_note(self):
        self.edit("pack_side/residual_dual_specialize_note.md", "41 / 97", "42 / 97")
        self.edit("pack_side/residual_dual_specialize_note.md", "41/97", "42/97")
        rows = {r["claim_id"]: r for r in sac.check_all(cra.CLAIMS, repo=self.repo)}
        self.assertIn("41 / 97", rows["C03"]["missing_anchors"])

    def test_exit_code_anchor_changed_in_source_note(self):
        self.edit("pack_side/checked_negative_results.md", "exit 1", "exit 0")
        rows = {r["claim_id"]: r for r in sac.check_all(cra.CLAIMS, repo=self.repo)}
        self.assertIn("exit 1", rows["C21"]["missing_anchors"])

    def test_missing_listed_anchor(self):
        st = _replace_statement("C09", anchors=("0087f84d3859", "077ab07ebdf9", "b4dc1c7b1154", "deadbeef0000"))
        rows = {r["claim_id"]: r for r in sac.check_all(cra.CLAIMS, st)}
        self.assertEqual(rows["C09"]["statement_status"], "drift")
        self.assertIn("deadbeef0000", rows["C09"]["missing_anchors"])

    def test_summary_anchor_not_covered(self):
        claims = tuple(
            dataclasses.replace(c, summary=c.summary.replace("41/97", "42/97")) if c.claim_id == "C03" else c
            for c in cra.CLAIMS
        )
        rec = cra.audit(claims)
        row = self.row(rec, "C03")
        self.assertEqual(row["statement"]["status"], "drift")
        self.assertIn("42/97", row["statement"]["problems"][0])
        self.assertFalse(rec["ok"])

    def test_summary_digest_changed_not_covered(self):
        claims = tuple(
            dataclasses.replace(c, summary=c.summary.replace("71ec6117d24e", "71ec6117d24f")) if c.claim_id == "C07" else c
            for c in cra.CLAIMS
        )
        row = self.row(cra.audit(claims), "C07")
        self.assertEqual(row["statement"]["status"], "drift")

    def test_missing_source_note_fails_closed(self):
        self.note("pack_side/residual_dual_order_note.md").unlink()
        with self.assertRaises(cra.AuditError):
            cra.audit(repo=self.repo)
        s = _statement("C01")
        r = sac.check_statement(s, "x", self.repo)
        self.assertEqual(r["statement_status"], "drift")
        self.assertTrue(any("not found" in p for p in r["problems"]))

    def test_registry_mismatch_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(statements=tuple(s for s in sac.STATEMENTS if s.claim_id != "C05"))
        with self.assertRaises(cra.AuditError):
            cra.audit(statements=sac.STATEMENTS + (sac.STATEMENTS[0],))
        with self.assertRaises(cra.AuditError):
            cra.audit(statements=_replace_statement("C05", source="pack_side/ris13_residuals.md"))
        with self.assertRaises(cra.AuditError):
            cra.audit(statements=_replace_statement("C05", source_sha256="abc"))
        with self.assertRaises(cra.AuditError):
            cra.audit(statements=_replace_statement("C05", anchors=()))

    def test_no_auto_repair(self):
        p = self.note("pack_side/residual_ledger_note.md")
        p.write_text(p.read_text(encoding="utf-8") + "\nAdded line.\n", encoding="utf-8")
        before = {q.name: q.read_bytes() for q in (self.repo / "pack_side").iterdir() if q.is_file()}
        recorded = {s.claim_id: (s.source_sha256, s.anchors) for s in sac.STATEMENTS}
        cra.audit(repo=self.repo)
        cra.audit(repo=self.repo)
        after = {q.name: q.read_bytes() for q in (self.repo / "pack_side").iterdir() if q.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(recorded, {s.claim_id: (s.source_sha256, s.anchors) for s in sac.STATEMENTS})
        self.assertFalse(cra.audit(repo=self.repo)["ok"])

    def test_human_reviewed_stays_zero(self):
        rec = cra.audit()
        self.assertEqual(rec["summary"]["human_reviewed_yes"], 0)
        self.assertEqual(rec["summary"]["human_reviewed_no"], 22)


class TestStatementTableParity(unittest.TestCase):
    """The statement table in claim_recheck_audit.md repeats the STATEMENTS registry."""

    def rows(self):
        text = (HERE / "claim_recheck_audit.md").read_text(encoding="utf-8")
        start = text.index("## Statement-vs-implementation separation check")
        end = text.index("## Per-row verification profile")
        rows = []
        for line in text[start:end].splitlines():
            if line.startswith("| " + chr(96) + "C") and line[6:9] == chr(96) + " |":
                body = line.strip()[1:-1].strip()  # drop the leading and trailing "|"
                # Split on unescaped " | " only; pipes inside an anchor are written "\|".
                cells, cur, i = [], "", 0
                while i < len(body):
                    if body[i] == "\\":
                        cur += body[i:i + 2]
                        i += 2
                    elif body.startswith(" | ", i):
                        cells.append(cur.strip())
                        cur = ""
                        i += 3
                    else:
                        cur += body[i]
                        i += 1
                cells.append(cur.strip())
                if cells and cells[-1] == "|":
                    cells = cells[:-1]
                rows.append(cells)
        return rows

    def test_table_matches_statement_registry(self):
        q = chr(96)
        rows = self.rows()
        self.assertEqual([r[0] for r in rows], [q + s.claim_id + q for s in sac.STATEMENTS])
        for cells, s in zip(rows, sac.STATEMENTS):
            self.assertEqual(len(cells), 4, s.claim_id)
            self.assertEqual(cells[1], q + s.source + q, s.claim_id)
            self.assertEqual(cells[2], q + s.source_sha256 + q, s.claim_id)
            anchors = cells[3].split("; ")
            self.assertEqual(anchors, [q + a.replace("|", "\\|") + q for a in s.anchors], s.claim_id)


if __name__ == "__main__":
    unittest.main()
