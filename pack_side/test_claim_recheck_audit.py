"""Tests for claim_recheck_audit (pack-side only). Run:
python -m unittest test_claim_recheck_audit   (from pack_side/)
No claim command runs this test file or unittest discover.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import re
import unittest
from pathlib import Path

import claim_recheck_audit as cra

HERE = Path(__file__).resolve().parent
TABLE = HERE / "claim_recheck_audit.md"
Q = chr(96)


def _table_rows():
    rows = []
    for line in TABLE.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\| C\d\d \|", line):
            rows.append([c.strip() for c in line.strip().strip("|").split(" | ")])
    return rows


class TestTableParity(unittest.TestCase):
    def test_ids_match_both_ways_no_duplicates(self):
        reg = [c.claim_id for c in cra.CLAIMS]
        tab = [r[0] for r in _table_rows()]
        self.assertEqual(len(reg), len(set(reg)))
        self.assertEqual(len(tab), len(set(tab)))
        self.assertEqual(sorted(reg), sorted(tab))
        self.assertEqual(len(reg), 19)

    def test_rows_match_registry(self):
        by_id = {r[0]: r for r in _table_rows()}
        for c in cra.CLAIMS:
            row = by_id[c.claim_id]
            self.assertEqual(len(row), 6, c.claim_id)
            self.assertEqual(row[1], Q + c.source + Q, c.claim_id)
            self.assertEqual(row[2], c.summary.replace("|", "\\|"), c.claim_id)
            self.assertEqual(row[3], c.kind, c.claim_id)
            if c.kind == cra.COMMENTARY:
                self.assertEqual(row[4], cra.COMMENTARY_COMMAND, c.claim_id)
            else:
                self.assertEqual(row[4], Q + c.command().replace("|", "\\|") + Q, c.claim_id)
                for s in c.steps:
                    for mk in s.stdout_markers:
                        self.assertIn(Q + mk + Q, row[5], (c.claim_id, mk))
                for _, h in c.file_checks:
                    self.assertIn(h, row[5], c.claim_id)

    def test_sources_exist_and_every_note_is_covered(self):
        sources = {c.source for c in cra.CLAIMS}
        for s in sources:
            self.assertTrue((cra.REPO / s).is_file(), s)
        notes = {
            "pack_side/" + p.name
            for p in HERE.glob("*.md")
            if p.name not in {"claim_recheck_audit.md", "quiet_center_log.md"}
        }
        self.assertEqual(notes - sources, set())

    def test_commentary_sources(self):
        com = {c.source for c in cra.CLAIMS if c.kind == cra.COMMENTARY}
        for name in ("ris13_residuals.md", "address_first_companion_records.md",
                     "language_companion_references.md"):
            self.assertIn("pack_side/" + name, com)

    def test_commands_are_not_recursive(self):
        for c in cra.CLAIMS:
            for s in c.steps:
                joined = " ".join(s.args)
                self.assertNotIn("unittest", joined)
                self.assertNotIn("discover", joined)
                self.assertNotIn("claim_recheck_audit", joined)
                self.assertNotIn("harness.py", joined)


class TestLiveRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = cra.audit()

    def test_live_run_ok(self):
        r = self.record
        self.assertTrue(r["ok"])
        self.assertEqual(r["format"], cra.FORMAT)
        self.assertEqual(r["summary"], {
            "claims": 19, "executable_recheck": 10, "passed": 10, "failed": 0,
            "commentary_only": 9, "skipped_unverified": 9})
        self.assertEqual(r["audit_sha256"], cra.audit_digest(r))

    def test_repeat_runs_byte_identical(self):
        a = json.dumps(cra.audit(), indent=2, sort_keys=True)
        b = json.dumps(cra.audit(), indent=2, sort_keys=True)
        self.assertEqual(a, b)
        self.assertEqual(json.loads(a)["audit_sha256"], self.record["audit_sha256"])

    def test_audit_digest_portable_across_checkouts(self):
        # residual_ledger.py prints the absolute ledger path and solver_ms
        # timings; the recorded stdout digests must not depend on either.
        text = (
            "ledger: " + str(cra.REPO.resolve()) + "/harness/136/ledger.csv\n"
            "solver_ms (non-residual: wall-clock): min=0  max=443  sum=3580  n=97\n"
        )
        other = (
            "/somewhere/else/harness/136/ledger.csv\n"
            "solver_ms (non-residual: wall-clock): min=3  max=9  sum=12  n=97\n"
        )
        norm = cra.normalize_stdout(text, cra.REPO)
        self.assertEqual(norm, "ledger: <repo>/harness/136/ledger.csv\nsolver_ms (non-residual: wall-clock): <timing>\n")
        self.assertNotIn(str(cra.REPO.resolve()), norm)
        self.assertIn("<timing>", cra.normalize_stdout(other, cra.REPO))
        for row in self.record["claims"]:
            self.assertNotIn(str(cra.REPO.resolve()), json.dumps(row))

    def test_commentary_never_passed(self):
        rows = [r for r in self.record["claims"] if r["kind"] == cra.COMMENTARY]
        self.assertEqual(len(rows), 9)
        for r in rows:
            self.assertEqual(r["status"], cra.SKIPPED)
            self.assertNotIn(r["status"], (cra.PASSED, "verified"))
            self.assertEqual(r["command"], cra.COMMENTARY_COMMAND)

    def test_run_writes_nothing_in_repo(self):
        before = sorted(p.name for p in HERE.iterdir())
        cra.audit()
        self.assertEqual(sorted(p.name for p in HERE.iterdir()), before)

    def test_cli(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cra.main([]), 0)
        self.assertIn("ok: True", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cra.main(["--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["audit_sha256"], self.record["audit_sha256"])


def _replace(claim_id, **changes):
    return tuple(
        dataclasses.replace(c, **changes) if c.claim_id == claim_id else c for c in cra.CLAIMS
    )


def _claim(claim_id):
    return next(c for c in cra.CLAIMS if c.claim_id == claim_id)


class TestDriftAndTamper(unittest.TestCase):
    def assertFails(self, claims):
        r = cra.audit(claims)
        self.assertFalse(r["ok"])
        self.assertGreaterEqual(r["summary"]["failed"], 1)
        return r

    def test_wrong_marker(self):
        step = dataclasses.replace(
            _claim("C03").steps[0], stdout_markers=("rows: 97  closed: 42  held: 0  open: 55",)
        )
        r = self.assertFails(_replace("C03", steps=(step,)))
        row = next(x for x in r["claims"] if x["claim_id"] == "C03")
        self.assertIn("missing marker", row["problems"][0])

    def test_wrong_file_digest(self):
        self.assertFails(
            _replace("C05", file_checks=(("pack_side/receipts_v0_recorded.jsonl", "0" * 64),))
        )

    def test_wrong_exit_code(self):
        step = dataclasses.replace(_claim("C01").steps[0], exit_code=3)
        self.assertFails(_replace("C01", steps=(step,)))

    def test_nonzero_exit_from_bad_arguments(self):
        step = dataclasses.replace(
            _claim("C06").steps[0],
            args=("residual_dual_specialize.py", "--receipts", "--dynamic", "no_such_key"),
        )
        self.assertFails(_replace("C06", steps=(step,)))

    def test_missing_command_file(self):
        step = dataclasses.replace(_claim("C01").steps[0], args=("no_such_module.py",))
        self.assertFails(_replace("C01", steps=(step,)))

    def test_missing_checked_file(self):
        self.assertFails(_replace("C05", file_checks=(("pack_side/absent.jsonl", "0" * 64),)))

    def test_tampered_split_verify_fails(self):
        emit, verify = _claim("C07").steps
        bad_emit = dataclasses.replace(emit, args=("residual_dual_specialize.py", "--receipts"))
        self.assertFails(_replace("C07", steps=(bad_emit, verify)))

    def test_unknown_kind_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(_replace("C01", kind="maybe"))

    def test_duplicate_id_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(cra.CLAIMS + (cra.CLAIMS[0],))

    def test_missing_source_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(_replace("C11", source="pack_side/absent.md"))

    def test_commentary_with_command_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(_replace("C11", steps=_claim("C01").steps))


if __name__ == "__main__":
    unittest.main()
