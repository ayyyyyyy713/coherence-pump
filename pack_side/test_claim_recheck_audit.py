"""Tests for claim_recheck_audit (pack-side only). Run:
python -m unittest test_claim_recheck_audit   (from pack_side/)
No claim command runs this test file or unittest discover.
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import claim_recheck_audit as cra

# The C32 and C33 kernel spot reruns need numpy and scipy. Without them C32 and C33 are
# reported as unavailable (not a pass), with kill status not-checked.
HAVE_SCIPY = all(importlib.util.find_spec(m) is not None for m in ("numpy", "scipy"))
SPOT_PASSED = 24 if HAVE_SCIPY else 22
SPOT_UNAVAILABLE = 0 if HAVE_SCIPY else 2
SPOT_NOT_CHECKED = 9 if HAVE_SCIPY else 11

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
        self.assertEqual(len(reg), 33)

    def test_rows_match_registry(self):
        by_id = {r[0]: r for r in _table_rows()}
        for c in cra.CLAIMS:
            row = by_id[c.claim_id]
            self.assertEqual(len(row), 8, c.claim_id)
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
            "unavailable": SPOT_UNAVAILABLE,
            "claims": 33, "executable_recheck": 24, "passed": SPOT_PASSED, "failed": 0,
            "commentary_only": 9, "skipped_unverified": 9,
            "human_reviewed_yes": 0, "human_reviewed_no": 33,
            "not_yet_falsified": SPOT_PASSED, "falsified": 0, "kill_not_checked": SPOT_NOT_CHECKED,
            "statement_anchored": 33, "statement_drift": 0,
            "checked_by": {"self-replay": 0, "separate-verifier": 24, "none": 9},
            "reaches": {"claim-output": 22, "source-note": 2, "repo-note-only": 9},
            "executable_non_empty": 24, "executable_empty": 0,
            "unfinished": SPOT_UNAVAILABLE, "unfinished_rows": 0})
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

    def test_unfinished_lists_on_live_rows(self):
        rows = {r["claim_id"]: r for r in self.record["claims"]}
        self.assertNotIn("tally_problems", self.record)
        for cid, r in rows.items():
            self.assertIsInstance(r["unfinished"], list)
            for u in r["unfinished"]:
                self.assertIn(u["reason"], cra.UNFINISHED_REASONS)
                self.assertEqual(u["limit_s"], cra.CLAIM_TIMEOUT_S)
            if r["kind"] == cra.COMMENTARY:
                self.assertEqual(r["unfinished"], [])
            if cid not in ("C32", "C33"):
                self.assertEqual(r["unfinished"], [], cid)
            if r["unfinished"]:
                self.assertNotEqual(r["status"], cra.PASSED)
        for cid in ("C32", "C33"):
            if HAVE_SCIPY:
                self.assertEqual(rows[cid]["unfinished"], [])
                self.assertEqual(rows[cid]["status"], cra.PASSED)
            else:
                self.assertEqual(rows[cid]["unfinished"], [{
                    "check": "kernel spot rerun", "reason": "unavailable",
                    "module": "scipy", "limit_s": 300}])
                self.assertEqual(rows[cid]["status"], cra.UNAVAILABLE)
                self.assertEqual(rows[cid]["kill_status"], cra.NOT_CHECKED)
        text = cra.format_audit(self.record)
        self.assertIn("unfinished: %d\n" % SPOT_UNAVAILABLE, text)
        self.assertEqual(text.count("unfinished: kernel spot rerun: unavailable (scipy); limit 300 s"),
                         SPOT_UNAVAILABLE)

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


def _md_text():
    return TABLE.read_text(encoding="utf-8")


def _md_section_list(heading):
    text = _md_text()
    start = text.index(heading) + len(heading)
    items = []
    for line in text[start:].splitlines():
        if line.startswith("- "):
            items.append(line[2:])
        elif items and line.strip():
            break
    return items


class TestHumanReviewedAndBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = cra.audit()

    def test_header_has_human_reviewed_column(self):
        header = [l for l in _md_text().splitlines() if l.startswith("| Claim ID |")]
        self.assertEqual(len(header), 1)
        self.assertEqual(
            [c.strip() for c in header[0].strip().strip("|").split(" | ")][-2],
            "Human reviewed",
        )

    def test_human_reviewed_parity(self):
        by_id = {r[0]: r for r in _table_rows()}
        for c in cra.CLAIMS:
            cell = by_id[c.claim_id][6]
            self.assertIn(cell, ("yes", "no"), c.claim_id)
            self.assertIsInstance(c.human_reviewed, bool, c.claim_id)
            self.assertEqual(cell, c.human_reviewed_text(), c.claim_id)

    def test_every_row_is_no_without_recorded_review(self):
        # No recorded human line-by-line review is on file in this repository.
        for c in cra.CLAIMS:
            self.assertIs(c.human_reviewed, False, c.claim_id)
        for r in _table_rows():
            self.assertEqual(r[6], "no", r[0])

    def test_invalid_table_value_detected(self):
        for bad in ("maybe", "Yes", "", "true"):
            self.assertNotIn(bad, ("yes", "no"))
        rows = [list(r) for r in _table_rows()]
        rows[0][6] = "maybe"
        mismatched = [r for r in rows if r[6] not in ("yes", "no")]
        self.assertEqual(len(mismatched), 1)

    def test_registry_mismatch_detected(self):
        changed = _replace("C01", human_reviewed=True)
        by_id = {r[0]: r for r in _table_rows()}
        diffs = [c.claim_id for c in changed if by_id[c.claim_id][6] != c.human_reviewed_text()]
        self.assertEqual(diffs, ["C01"])
        rec = cra.audit(changed)
        self.assertEqual(rec["summary"]["human_reviewed_yes"], 1)
        self.assertEqual(rec["summary"]["human_reviewed_no"], 32)
        row = next(r for r in rec["claims"] if r["claim_id"] == "C01")
        self.assertEqual(row["human_reviewed"], "yes")

    def test_non_bool_human_reviewed_fails_closed(self):
        for bad in ("yes", 1, None):
            with self.assertRaises(cra.AuditError):
                cra.audit(_replace("C02", human_reviewed=bad))

    def test_record_human_reviewed_values_and_counts(self):
        r = self.record
        self.assertEqual(len(r["claims"]), 33)
        for row in r["claims"]:
            self.assertIn(row["human_reviewed"], ("yes", "no"))
        self.assertEqual(
            r["summary"]["human_reviewed_yes"],
            sum(row["human_reviewed"] == "yes" for row in r["claims"]),
        )
        self.assertEqual(
            r["summary"]["human_reviewed_no"],
            sum(row["human_reviewed"] == "no" for row in r["claims"]),
        )
        self.assertEqual(r["summary"]["human_reviewed_yes"] + r["summary"]["human_reviewed_no"], 33)
        self.assertEqual(r["summary"]["human_reviewed_yes"], 0)

    def test_trusted_base_and_known_holes_present(self):
        r = self.record
        for key in ("trusted_base", "known_holes"):
            self.assertIn(key, r)
            self.assertIsInstance(r[key], list)
            self.assertGreater(len(r[key]), 0)
            for item in r[key]:
                self.assertIsInstance(item, str)
                self.assertTrue(item.strip())
        self.assertEqual(r["trusted_base"], list(cra.TRUSTED_BASE))
        self.assertEqual(r["known_holes"], list(cra.KNOWN_HOLES))
        joined_tb = " ".join(r["trusted_base"])
        for name in ("Python", "residual_dual_order.py", "residual_dual_specialize.py",
                     "residual_ledger.py", "claim_recheck_audit.py",
                     "receipts_v0_recorded.jsonl", "test_claim_recheck_audit.py"):
            self.assertIn(name, joined_tb)
        joined_kh = " ".join(r["known_holes"])
        for phrase in ("second, separate evaluator", "Lean 4", "C11-C19",
                       "no trust anchor outside this repository", "internal consistency only"):
            self.assertIn(phrase, joined_kh)

    def test_md_section_matches_record(self):
        self.assertIn("## Trusted base and known holes", _md_text())
        self.assertEqual(_md_section_list("**Trusted base.**"), self.record["trusted_base"])
        self.assertEqual(_md_section_list("**Known holes / not covered.**"), self.record["known_holes"])

    def test_boundary_blocks_deterministic(self):
        a, b = cra.audit(), cra.audit()
        self.assertEqual(a["trusted_base"], b["trusted_base"])
        self.assertEqual(a["known_holes"], b["known_holes"])

    def test_cli_text_reports_counts_and_boundary(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cra.main([]), 0)
        text = out.getvalue()
        self.assertIn("human-reviewed: yes 0  no 33", text)
        self.assertIn("trusted base:", text)
        self.assertIn("known holes:", text)
        self.assertIn("human-reviewed=no", text)


def _copy_checkout(dest):
    shutil.copytree(
        cra.REPO,
        dest,
        ignore=shutil.ignore_patterns(".git", "__pycache__"),
    )


def _cli_json(root):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        [sys.executable, "pack_side/claim_recheck_audit.py", "--json"],
        cwd=root, env=env, capture_output=True, timeout=600, check=False,
    )
    return proc.returncode, proc.stdout


class TestCliRepeatability(unittest.TestCase):
    def test_repeat_cli_runs_byte_identical(self):
        codes, outs = zip(*[_cli_json(cra.REPO) for _ in range(2)])
        self.assertEqual(codes, (0, 0))
        self.assertEqual(outs[0], outs[1])
        rec = json.loads(outs[0])
        self.assertEqual(rec["audit_sha256"], cra.audit_digest(rec))

    def test_cli_json_identical_across_two_checkout_paths(self):
        with tempfile.TemporaryDirectory(prefix="claim-recheck-copy-") as tmp:
            a = Path(tmp) / "checkout-a"
            b = Path(tmp) / "a-much-longer-checkout-path-name" / "checkout-b"
            _copy_checkout(a)
            _copy_checkout(b)
            code_a, out_a = _cli_json(a)
            code_b, out_b = _cli_json(b)
        self.assertEqual((code_a, code_b), (0, 0))
        self.assertEqual(out_a, out_b)
        self.assertEqual(
            json.loads(out_a)["audit_sha256"], cra.audit()["audit_sha256"]
        )


class TestSeparateVerifierClaim(unittest.TestCase):
    def test_c20_runs_separate_verifier(self):
        c = next(c for c in cra.CLAIMS if c.claim_id == "C20")
        self.assertEqual(c.kind, cra.EXECUTABLE)
        self.assertIs(c.human_reviewed, False)
        self.assertEqual(c.steps[0].args[0], "verify_split_record.py")
        row = next(r for r in cra.audit()["claims"] if r["claim_id"] == "C20")
        self.assertEqual(row["status"], cra.PASSED)
        self.assertEqual(row["human_reviewed"], "no")

    def test_known_holes_name_separate_verifier_and_remaining_holes(self):
        joined = " ".join(cra.KNOWN_HOLES)
        self.assertIn("verify_split_record.py", joined)
        self.assertIn("same Python standard library and host runtime", joined)
        self.assertIn("verify_pack_computations.py", joined)
        self.assertIn("second, separate evaluator", joined)
        self.assertNotIn(
            "no second, separate evaluator: split-record verification replays", joined
        )


class TestNegativeResultClaim(unittest.TestCase):
    def test_c21_reruns_negative_result_n01(self):
        c = next(c for c in cra.CLAIMS if c.claim_id == "C21")
        self.assertEqual(c.kind, cra.EXECUTABLE)
        self.assertEqual(c.source, "pack_side/checked_negative_results.md")
        self.assertIs(c.human_reviewed, False)
        self.assertEqual(c.steps[1].exit_code, 1)
        row = next(r for r in cra.audit()["claims"] if r["claim_id"] == "C21")
        self.assertEqual(row["status"], cra.PASSED)
        self.assertEqual([x["exit_code"] for x in row["runs"]], [0, 1])

    def test_c21_fails_if_anchor_unexpectedly_passes(self):
        c = next(c for c in cra.CLAIMS if c.claim_id == "C21")
        wrong = dataclasses.replace(c.steps[1], exit_code=0)
        claims = tuple(
            dataclasses.replace(x, steps=(x.steps[0], wrong)) if x.claim_id == "C21" else x
            for x in cra.CLAIMS
        )
        self.assertFalse(cra.audit(claims)["ok"])


class TestKillConditions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = cra.audit()

    def test_header_has_kill_condition_column(self):
        header = [l for l in _md_text().splitlines() if l.startswith("| Claim ID |")]
        self.assertEqual(len(header), 1)
        cols = [c.strip() for c in header[0].strip().strip("|").split(" | ")]
        self.assertEqual(cols[-1], "Kill condition")
        self.assertEqual(cols[-2], "Human reviewed")

    def test_every_row_has_non_empty_kill_condition_matching_registry(self):
        by_id = {r[0]: r for r in _table_rows()}
        self.assertEqual(len(by_id), 33)
        for c in cra.CLAIMS:
            self.assertIsInstance(c.kill_condition, str, c.claim_id)
            self.assertTrue(c.kill_condition.strip(), c.claim_id)
            self.assertEqual(by_id[c.claim_id][7], c.kill_condition, c.claim_id)

    def test_executable_rows_state_concrete_conditions(self):
        for c in cra.CLAIMS:
            if c.kind == cra.EXECUTABLE:
                self.assertTrue(c.kill_condition.startswith("falsified if "), c.claim_id)
                self.assertIn("exit code is not", c.kill_condition, c.claim_id)
                self.assertTrue(c.kill_condition.endswith("otherwise not-yet-falsified"), c.claim_id)
                for s in c.steps:
                    self.assertIn(s.display(), c.kill_condition, c.claim_id)
            else:
                self.assertTrue(
                    c.kill_condition.startswith("manual falsification only (no executable check):"),
                    c.claim_id,
                )

    def test_missing_or_blank_kill_condition_fails_closed(self):
        for bad in ("", "   ", None, 3):
            with self.assertRaises(cra.AuditError):
                cra.audit(_replace("C01", kill_condition=bad))
            with self.assertRaises(cra.AuditError):
                cra.audit(_replace("C11", kill_condition=bad))

    def test_json_exposes_kill_condition_and_status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cra.main(["--json"]), 0)
        rec = json.loads(out.getvalue())
        by_id = {c.claim_id: c for c in cra.CLAIMS}
        self.assertEqual(len(rec["claims"]), 33)
        for row in rec["claims"]:
            self.assertEqual(row["kill_condition"], by_id[row["claim_id"]].kill_condition)
            if row["kind"] == cra.COMMENTARY:
                self.assertEqual(row["kill_status"], "not-checked")
            elif row["claim_id"] in ("C32", "C33") and not HAVE_SCIPY:
                self.assertEqual(row["kill_status"], "not-checked")
                self.assertEqual(row["status"], "unavailable")
            else:
                self.assertEqual(row["kill_status"], "not-yet-falsified")
        self.assertEqual(rec["summary"]["not_yet_falsified"], SPOT_PASSED)
        self.assertEqual(rec["summary"]["falsified"], 0)
        self.assertEqual(rec["summary"]["kill_not_checked"], SPOT_NOT_CHECKED)
        self.assertEqual(rec["summary"]["human_reviewed_yes"], 0)
        self.assertEqual(rec["summary"]["human_reviewed_no"], 33)

    def test_failed_row_is_falsified(self):
        step = dataclasses.replace(_claim("C01").steps[0], exit_code=3)
        rec = cra.audit(_replace("C01", steps=(step,)))
        row = next(r for r in rec["claims"] if r["claim_id"] == "C01")
        self.assertEqual(row["kill_status"], "falsified")
        self.assertEqual(rec["summary"]["falsified"], 1)
        self.assertEqual(rec["summary"]["not_yet_falsified"], SPOT_PASSED - 1)

    def test_audit_sha256_changes_if_kill_condition_changes(self):
        base = cra.audit()["audit_sha256"]
        c = _claim("C03")
        changed = cra.audit(_replace("C03", kill_condition=c.kill_condition + " "))
        self.assertNotEqual(changed["audit_sha256"], base)
        changed2 = cra.audit(_replace("C12", kill_condition="manual falsification only (no executable check): other"))
        self.assertNotEqual(changed2["audit_sha256"], base)
        self.assertEqual(cra.audit()["audit_sha256"], base)

    def test_cli_text_reports_kill_status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cra.main([]), 0)
        text = out.getvalue()
        self.assertIn("kill-condition status: not-yet-falsified %d  falsified 0  not-checked %d"
                      % (SPOT_PASSED, SPOT_NOT_CHECKED), text)
        self.assertIn("kill=not-yet-falsified", text)
        self.assertIn("kill=not-checked", text)



def _subset_audit(ids):
    import statement_anchor_check as sac
    claims = tuple(c for c in cra.CLAIMS if c.claim_id in ids)
    return cra.audit(
        claims,
        statements=tuple(s for s in sac.STATEMENTS if s.claim_id in ids),
        profiles={cid: cra.PROFILES[cid] for cid in ids},
    )


_REAL_RUN = cra._run
_UNAVAILABLE_OUT = "spot rerun: unavailable (No module named 'scipy'); not a pass\n"


def _stub_run(raise_for=None, spot_unavailable=False):
    """Injected command runner: no real slow run is needed for these paths."""
    def run(args, cwd):
        if spot_unavailable and args and args[0] == "kernel_liveness_record.py":
            return subprocess.CompletedProcess(list(args), 2, _UNAVAILABLE_OUT, "")
        if raise_for is not None and args and args[0] == raise_for[0]:
            raise raise_for[1]
        return _REAL_RUN(args, cwd)
    return run


_REAL_SETTLE = cra._settle_unfinished


def _force_passed(row):
    # A faulty settling step that tallies the row as passed.
    _REAL_SETTLE(row)
    row["status"] = cra.PASSED


def _drop_and_pass(row):
    # A faulty settling step that drops the unfinished entries and keeps the row passed.
    _force_passed(row)
    row["unfinished"] = []


class TestUnfinishedChecks(unittest.TestCase):
    """Unfinished checks: injected timeouts, resource limits and missing modules."""

    SPOT = {"C20": "kernel_liveness_record.py"}

    def first_script(self):
        return _claim("C20").steps[0].args[0]

    def timeout_run(self):
        return _stub_run(raise_for=(self.first_script(),
                                    subprocess.TimeoutExpired(["python3"], cra.CLAIM_TIMEOUT_S)))

    def row(self, rec):
        return next(r for r in rec["claims"] if r["claim_id"] == "C20")

    def test_baseline_subset_has_no_unfinished(self):
        rec = _subset_audit(("C20",))
        self.assertTrue(rec["ok"])
        self.assertEqual(self.row(rec)["unfinished"], [])
        self.assertEqual(rec["summary"]["unfinished"], 0)

    def assertUnfinishedRow(self, rec, row):
        self.assertFalse(rec["ok"])
        self.assertEqual(row["status"], cra.UNFINISHED)
        self.assertNotIn(row["status"], (cra.FAILED, cra.PASSED))
        self.assertEqual(row["kill_status"], cra.NOT_CHECKED)
        self.assertNotEqual(row["kill_status"], cra.FALSIFIED)
        self.assertEqual(row["problems"], [])
        self.assertEqual(rec["summary"]["failed"], 0)
        self.assertEqual(rec["summary"]["falsified"], 0)
        self.assertEqual(rec["summary"]["passed"], 0)
        self.assertEqual(rec["summary"]["unfinished_rows"], 1)

    def test_timeout_is_unfinished_and_fails(self):
        with mock.patch.object(cra, "_run", self.timeout_run()):
            rec = _subset_audit(("C20",))
        row = self.row(rec)
        self.assertUnfinishedRow(rec, row)
        self.assertEqual([u["reason"] for u in row["unfinished"]], ["timeout"])
        u = row["unfinished"][0]
        self.assertEqual((u["reason"], u["limit_s"]), ("timeout", 300))
        self.assertEqual(rec["summary"]["unfinished"], 1)
        self.assertIn("unfinished: 1  rows unfinished: 1", cra.format_audit(rec))
        self.assertIn("C20  unfinished ", cra.format_audit(rec))

    def test_later_step_after_timeout_is_not_run(self):
        first = _claim("C21").steps[0].args[0]
        stub = _stub_run(raise_for=(first, subprocess.TimeoutExpired(["python3"], cra.CLAIM_TIMEOUT_S)))
        with mock.patch.object(cra, "_run", stub):
            rec = _subset_audit(("C21",))
        row = next(r for r in rec["claims"] if r["claim_id"] == "C21")
        self.assertFalse(rec["ok"])
        self.assertEqual(row["status"], cra.UNFINISHED)
        self.assertEqual(row["kill_status"], cra.NOT_CHECKED)
        self.assertEqual([u["reason"] for u in row["unfinished"]], ["timeout", "not-run"])
        self.assertEqual(rec["summary"]["failed"], 0)
        self.assertNotIn("tally_problems", rec)
        self.assertIn("timeout; limit 300 s", cra.format_audit(rec))

    def test_resource_limit_is_unfinished_and_fails(self):
        exc = OSError(errno.ENOMEM, "Cannot allocate memory")
        with mock.patch.object(cra, "_run", _stub_run(raise_for=(self.first_script(), exc))):
            rec = _subset_audit(("C20",))
        row = self.row(rec)
        self.assertUnfinishedRow(rec, row)
        self.assertEqual([u["reason"] for u in row["unfinished"]], ["resource-limit"])

    def test_resource_signal_is_unfinished_not_falsified(self):
        script = self.first_script()

        def run(args, cwd):
            if args and args[0] == script:
                return subprocess.CompletedProcess(list(args), -9, "", "")
            return _REAL_RUN(args, cwd)
        with mock.patch.object(cra, "_run", run):
            rec = _subset_audit(("C20",))
        row = self.row(rec)
        self.assertUnfinishedRow(rec, row)
        self.assertEqual([u["reason"] for u in row["unfinished"]], ["resource-limit"])

    def test_unavailable_module_is_named_and_never_passed(self):
        with mock.patch.object(cra, "_run", _stub_run(spot_unavailable=True)), \
                mock.patch.object(cra, "KERNEL_SPOT_RERUNS", self.SPOT):
            rec = _subset_audit(("C20",))
        row = self.row(rec)
        self.assertEqual(row["unfinished"], [{
            "check": "kernel spot rerun", "reason": "unavailable", "module": "scipy", "limit_s": 300}])
        self.assertEqual(row["status"], cra.UNAVAILABLE)
        self.assertEqual(row["kill_status"], cra.NOT_CHECKED)
        self.assertEqual(rec["summary"]["passed"], 0)
        self.assertEqual(rec["summary"]["unfinished"], 1)
        self.assertNotIn("tally_problems", rec)
        self.assertIn("unfinished: kernel spot rerun: unavailable (scipy); limit 300 s", cra.format_audit(rec))

    def test_timeout_tallied_as_pass_fails_the_audit(self):
        with mock.patch.object(cra, "_run", self.timeout_run()), \
                mock.patch.object(cra, "_settle_unfinished", _force_passed):
            rec = _subset_audit(("C20",))
        row = self.row(rec)
        self.assertEqual(row["status"], cra.PASSED)
        self.assertNotEqual(row["status"], cra.FAILED)
        self.assertEqual(row["kill_status"], cra.NOT_CHECKED)
        self.assertEqual(rec["summary"]["failed"], 0)
        self.assertEqual(rec["summary"]["falsified"], 0)
        self.assertFalse(rec["ok"])
        self.assertTrue(any("counted as passed with an unfinished check" in p for p in rec["tally_problems"]))
        self.assertTrue(any(p.startswith("pass tally 1 includes") for p in rec["tally_problems"]))
        self.assertIn("tally problem:", cra.format_audit(rec))

    def test_unavailable_tallied_as_pass_fails_the_audit(self):
        with mock.patch.object(cra, "_run", _stub_run(spot_unavailable=True)), \
                mock.patch.object(cra, "KERNEL_SPOT_RERUNS", self.SPOT), \
                mock.patch.object(cra, "_settle_unfinished", _force_passed):
            rec = _subset_audit(("C20",))
        row = self.row(rec)
        self.assertEqual(row["status"], cra.PASSED)
        self.assertNotEqual(row["status"], cra.FAILED)
        self.assertEqual(row["kill_status"], cra.NOT_CHECKED)
        self.assertEqual(rec["summary"]["failed"], 0)
        self.assertEqual(rec["summary"]["falsified"], 0)
        self.assertFalse(rec["ok"])
        self.assertTrue(any("counted as passed with an unfinished check" in p for p in rec["tally_problems"]))

    def test_dropped_unfinished_entry_on_passed_row_fails_the_audit(self):
        with mock.patch.object(cra, "_run", _stub_run(spot_unavailable=True)), \
                mock.patch.object(cra, "KERNEL_SPOT_RERUNS", self.SPOT), \
                mock.patch.object(cra, "_settle_unfinished", _drop_and_pass):
            rec = _subset_audit(("C20",))
        row = self.row(rec)
        self.assertEqual(row["unfinished"], [])
        self.assertEqual(row["status"], cra.PASSED)
        self.assertEqual(row["kill_status"], cra.NOT_CHECKED)
        self.assertEqual(rec["summary"]["failed"], 0)
        self.assertEqual(rec["summary"]["falsified"], 0)
        self.assertFalse(rec["ok"])
        self.assertTrue(any("differs from the checks recorded as unfinished" in p for p in rec["tally_problems"]))

    def test_tally_problems_on_synthetic_rows(self):
        entry = cra.unfinished_entry("x", "timeout")
        rows = [{"claim_id": "C01", "status": cra.PASSED, "unfinished": [entry]}]
        summary = {"passed": 1, "unfinished": 1}
        self.assertTrue(cra.tally_problems(rows, summary, {"C01": [entry]}))
        rows[0]["status"] = cra.FAILED
        summary["passed"] = 0
        self.assertEqual(cra.tally_problems(rows, summary, {"C01": [entry]}), [])

    def test_unknown_reason_fails_closed(self):
        with self.assertRaises(cra.AuditError):
            cra.unfinished_entry("x", "slow")
        self.assertEqual(cra.UNFINISHED_REASONS, ("timeout", "resource-limit", "not-run", "unavailable"))

    def test_repeat_subset_runs_byte_identical_with_unavailable_entry(self):
        outs = []
        for _ in range(2):
            with mock.patch.object(cra, "_run", _stub_run(spot_unavailable=True)), \
                    mock.patch.object(cra, "KERNEL_SPOT_RERUNS", self.SPOT):
                outs.append(json.dumps(_subset_audit(("C20",)), indent=2, sort_keys=True))
        self.assertEqual(outs[0], outs[1])


if __name__ == "__main__":
    unittest.main()
