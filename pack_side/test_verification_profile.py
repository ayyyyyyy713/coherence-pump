"""Tests for the per-row verification profile (pack-side only). Run:
python -m unittest test_verification_profile   (from pack_side/)
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import subprocess
from unittest import mock
import sys
import unittest
from pathlib import Path

import claim_recheck_audit as cra

HERE = Path(__file__).resolve().parent
Q = chr(96)

EXPECTED = {
    "C01": ("separate-verifier", "claim-output", True, 14),
    "C02": ("separate-verifier", "claim-output", True, 8),
    "C03": ("separate-verifier", "claim-output", True, 10),
    "C04": ("separate-verifier", "claim-output", True, 5),
    "C05": ("separate-verifier", "claim-output", True, 11),
    "C06": ("separate-verifier", "claim-output", True, 6),
    "C07": ("separate-verifier", "claim-output", True, 7),
    "C08": ("separate-verifier", "claim-output", True, 5),
    "C09": ("separate-verifier", "claim-output", True, 6),
    "C10": ("separate-verifier", "claim-output", True, 4),
    "C11": ("none", "repo-note-only", False, 0),
    "C12": ("none", "repo-note-only", False, 0),
    "C13": ("none", "repo-note-only", False, 0),
    "C14": ("none", "repo-note-only", False, 0),
    "C15": ("none", "repo-note-only", False, 0),
    "C16": ("none", "repo-note-only", False, 0),
    "C17": ("none", "repo-note-only", False, 0),
    "C18": ("none", "repo-note-only", False, 0),
    "C19": ("none", "repo-note-only", False, 0),
    "C20": ("separate-verifier", "source-note", True, 6),
    "C21": ("separate-verifier", "source-note", True, 6),
    "C22": ("separate-verifier", "claim-output", True, 9),
    "C23": ("separate-verifier", "claim-output", True, 8),
    "C24": ("separate-verifier", "claim-output", True, 8),
    "C25": ("separate-verifier", "claim-output", True, 8),
    "C26": ("separate-verifier", "claim-output", True, 8),
    "C27": ("separate-verifier", "claim-output", True, 6),
    "C28": ("separate-verifier", "claim-output", True, 8),
    "C29": ("separate-verifier", "claim-output", True, 11),
    "C30": ("separate-verifier", "claim-output", True, 11),
    "C31": ("separate-verifier", "claim-output", True, 9),
    "C32": ("separate-verifier", "claim-output", True, 12),
    "C33": ("separate-verifier", "claim-output", True, 12),
}


def _claim(claim_id):
    return next(c for c in cra.CLAIMS if c.claim_id == claim_id)


def _row(record, claim_id):
    return next(r for r in record["claims"] if r["claim_id"] == claim_id)


def _profiles(**changes):
    p = dict(cra.PROFILES)
    p.update(changes)
    return p


def _profile_table_rows():
    text = (HERE / "claim_recheck_audit.md").read_text(encoding="utf-8")
    start = text.index("## Per-row verification profile")
    end = text.index("## Trusted base and known holes")
    rows = []
    for line in text[start:end].splitlines():
        if line.startswith("| " + Q + "C"):
            rows.append([c.strip() for c in line.strip().strip("|").split(" | ")])
    return rows


class TestLiveProfiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = cra.audit()

    def test_every_live_row_has_exact_expected_profile(self):
        self.assertTrue(self.record["ok"])
        self.assertEqual(len(self.record["claims"]), 33)
        for r in self.record["claims"]:
            p = r["profile"]
            got = (p["checked_by"], p["reaches"], p["non_empty"], p["checks_compared"])
            self.assertEqual(got, EXPECTED[r["claim_id"]], r["claim_id"])

    def test_profile_counts_add_up(self):
        for r in self.record["claims"]:
            p = r["profile"]
            self.assertEqual(
                p["checks_compared"],
                p["exit_codes_compared"] + p["markers_compared"] + p["digests_compared"],
                r["claim_id"],
            )

    def test_commentary_rows_distinguish_zero_checks_from_statement_anchors(self):
        for cid in ["C%02d" % i for i in range(11, 20)]:
            p = _row(self.record, cid)["profile"]
            self.assertEqual(p["checks_compared"], 0, cid)
            self.assertFalse(p["non_empty"], cid)
            self.assertGreater(p["statement_anchors_checked"], 0, cid)
            self.assertEqual(_row(self.record, cid)["status"], cra.SKIPPED, cid)

    def test_executable_rows_compared_exit_code_and_content(self):
        for r in self.record["claims"]:
            if r["kind"] == cra.EXECUTABLE:
                self.assertGreater(r["profile"]["exit_codes_compared"], 0, r["claim_id"])
                self.assertGreater(
                    r["profile"]["markers_compared"] + r["profile"]["digests_compared"], 0, r["claim_id"]
                )

    def test_summary_profile_counts(self):
        s = self.record["summary"]
        self.assertEqual(s["checked_by"], {"self-replay": 0, "separate-verifier": 24, "none": 9})
        self.assertEqual(s["reaches"], {"claim-output": 22, "source-note": 2, "repo-note-only": 9})
        self.assertEqual(s["executable_non_empty"], 24)
        self.assertEqual(s["executable_empty"], 0)
        self.assertEqual(s["human_reviewed_yes"], 0)
        self.assertEqual(s["human_reviewed_no"], 33)

    def test_vocabulary_is_closed_and_documented(self):
        self.assertEqual(cra.CHECKED_BY_VALUES, ("self-replay", "separate-verifier", "none"))
        self.assertEqual(cra.REACHES_VALUES, ("claim-output", "source-note", "repo-note-only"))
        text = (HERE / "claim_recheck_audit.md").read_text(encoding="utf-8")
        start = text.index("## Per-row verification profile")
        section = text[start:text.index("## Trusted base and known holes")]
        for v in cra.CHECKED_BY_VALUES + cra.REACHES_VALUES:
            self.assertIn("- " + Q + v + Q + ":", section, v)

    def test_profile_does_not_mark_human_reviewed(self):
        self.assertTrue(all(c.human_reviewed is False for c in cra.CLAIMS))
        self.assertTrue(all(r["human_reviewed"] == "no" for r in self.record["claims"]))


class TestRegistryFailClosed(unittest.TestCase):
    def test_executable_row_with_zero_markers_and_digests_fails_closed(self):
        c = _claim("C01")
        step = dataclasses.replace(c.steps[0], stdout_markers=(), stdout_sha256=None, file_sha256=None)
        claims = tuple(dataclasses.replace(x, steps=(step,)) if x.claim_id == "C01" else x for x in cra.CLAIMS)
        with self.assertRaises(cra.AuditError) as ctx:
            cra.audit(claims)
        self.assertIn("empty check", str(ctx.exception))

    def test_split_round_trip_with_no_markers_fails_closed(self):
        c = _claim("C10")
        steps = tuple(dataclasses.replace(s, stdout_markers=()) for s in c.steps)
        claims = tuple(dataclasses.replace(x, steps=steps) if x.claim_id == "C10" else x for x in cra.CLAIMS)
        with self.assertRaises(cra.AuditError):
            cra.audit(claims)

    def test_invalid_checked_by_fails_closed(self):
        for bad in ("kernel", "", None, "Self-Replay"):
            with self.assertRaises(cra.AuditError, msg=repr(bad)):
                cra.audit(profiles=_profiles(C01=(bad, "claim-output")))

    def test_invalid_reaches_fails_closed(self):
        for bad in ("model-only", "", None):
            with self.assertRaises(cra.AuditError, msg=repr(bad)):
                cra.audit(profiles=_profiles(C02=("self-replay", bad)))

    def test_missing_profile_value_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(profiles=_profiles(C03=None))
        with self.assertRaises(cra.AuditError):
            cra.audit(profiles=_profiles(C03=("self-replay",)))

    def test_missing_or_extra_profile_fails_closed(self):
        p = dict(cra.PROFILES)
        del p["C04"]
        with self.assertRaises(cra.AuditError):
            cra.audit(profiles=p)
        with self.assertRaises(cra.AuditError):
            cra.audit(profiles=_profiles(C34=("self-replay", "claim-output")))

    def test_executable_with_checked_by_none_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(profiles=_profiles(C01=("none", "claim-output")))

    def test_executable_with_repo_note_only_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(profiles=_profiles(C01=("self-replay", "repo-note-only")))

    def test_commentary_with_checked_by_not_none_fails_closed(self):
        for cb in ("self-replay", "separate-verifier"):
            with self.assertRaises(cra.AuditError, msg=cb):
                cra.audit(profiles=_profiles(C11=(cb, "repo-note-only")))

    def test_commentary_with_reaches_other_than_repo_note_only_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.audit(profiles=_profiles(C12=("none", "claim-output")))

    def test_cli_exits_1_on_profile_error(self):
        script = (
            "import sys; sys.path.insert(0, %r); import claim_recheck_audit as cra; "
            "cra.PROFILES = dict(cra.PROFILES, C01=('none', 'claim-output')); sys.exit(cra.main([]))"
        ) % str(HERE)
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=HERE)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("checked_by", proc.stderr)
        self.assertEqual(proc.stdout, "")


class TestRuntimeEmptyCheck(unittest.TestCase):
    def test_command_that_cannot_start_is_empty_failed_and_falsified(self):
        with mock.patch.object(cra, "_run", side_effect=OSError("cannot start")):
            rec = cra.audit()
        row = _row(rec, "C01")
        self.assertFalse(rec["ok"])
        self.assertEqual(row["status"], cra.FAILED)
        self.assertEqual(row["kill_status"], cra.FALSIFIED)
        self.assertFalse(row["profile"]["non_empty"])
        self.assertEqual(row["profile"]["checks_compared"], 0)
        self.assertTrue(any("empty check" in p for p in row["problems"]), row["problems"])
        self.assertEqual(rec["summary"]["executable_empty"], 24)
        self.assertEqual(rec["summary"]["executable_non_empty"], 0)

    def test_ran_but_wrong_output_is_not_empty(self):
        c = _claim("C01")
        step = dataclasses.replace(c.steps[0], exit_code=3)
        claims = tuple(dataclasses.replace(x, steps=(step,)) if x.claim_id == "C01" else x for x in cra.CLAIMS)
        row = _row(cra.audit(claims), "C01")
        self.assertEqual(row["status"], cra.FAILED)
        self.assertTrue(row["profile"]["non_empty"])


class TestProfileTableParity(unittest.TestCase):
    def test_table_matches_profiles_and_record(self):
        record = cra.audit()
        rows = _profile_table_rows()
        self.assertEqual([r[0] for r in rows], [Q + c.claim_id + Q for c in cra.CLAIMS])
        for cells, c in zip(rows, cra.CLAIMS):
            self.assertEqual(len(cells), 5, c.claim_id)
            cb, rc = cra.PROFILES[c.claim_id]
            p = _row(record, c.claim_id)["profile"]
            self.assertEqual(cells[1], Q + cb + Q, c.claim_id)
            self.assertEqual(cells[2], Q + rc + Q, c.claim_id)
            self.assertEqual(cells[3], "yes" if p["non_empty"] else "no", c.claim_id)
            self.assertEqual(int(cells[4]), p["checks_compared"], c.claim_id)

    def test_table_detects_mismatch(self):
        rows = {r[0]: r for r in _profile_table_rows()}
        self.assertNotEqual(rows[Q + "C01" + Q][1], Q + "self-replay" + Q)


class TestRepeatRuns(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "claim_recheck_audit.py", *args], cwd=HERE, capture_output=True, text=True
        )

    def test_text_repeat_identical(self):
        a, b = self.run_cli(), self.run_cli()
        self.assertEqual(a.returncode, 0)
        self.assertEqual(a.stdout, b.stdout)
        self.assertIn("verification profile: checked_by self-replay 0  separate-verifier 24  none 9", a.stdout)
        self.assertIn("checked_by=separate-verifier  reaches=source-note", a.stdout)

    def test_json_repeat_identical_and_carries_profile(self):
        a, b = self.run_cli("--json"), self.run_cli("--json")
        self.assertEqual(a.returncode, 0)
        self.assertEqual(a.stdout, b.stdout)
        rec = json.loads(a.stdout)
        self.assertIn("profile", rec["claims"][0])
        self.assertIn("checked_by", rec["summary"])


class TestTrustedBaseNit(unittest.TestCase):
    def test_statement_anchor_check_in_trusted_base(self):
        joined = " ".join(cra.TRUSTED_BASE)
        self.assertIn("statement_anchor_check.py", joined)
        md = (HERE / "claim_recheck_audit.md").read_text(encoding="utf-8")
        self.assertIn("verify_split_record.py, verify_pack_computations.py, statement_anchor_check.py, and claim_recheck_audit.py", md)


if __name__ == "__main__":
    unittest.main()
