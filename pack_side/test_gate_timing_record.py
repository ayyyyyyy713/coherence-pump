"""Tests for pack_side/gate_timing_record.py (standard library only).

The kernel runs (recompute, spot rerun and the colder regression check) need
numpy and scipy and are skipped, or reported as unavailable, without them.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import gate_timing_record as gtr  # noqa: E402

RECORD = HERE / "gate_timing_record.json"
KERNEL = HERE.parent / "coherence_pump.py"
HAVE_SCIPY = all(importlib.util.find_spec(m) is not None for m in ("numpy", "scipy"))

MARKERS = (
    "gate timing record (pack-side.gate-timing-record.v0)",
    "gate state statements: G1, G2, G3, G4, G5",
    "colder: open at start False  crossing 11.7034  earliest open-gate evaluation 9.8635  gap -1.8399  time floor 3.40e-03",
    "colder: integrator gate flips open at trial stage t=14.3410, on a rejected step: True; replayed gate opens at 12.0150",
    "colder divergence: node_E 7.59e-02  replay floor 1.14e-04  liveness floor 1.44e-01  above replay floor True  above liveness floor False",
    "close branch (GATE_OFF 0.42) fired: cold False  colder False  hot False",
    "conv (pack-side readout, not a receipt key): cold 0.300 -> 27.426  colder 0.300 -> 26.614  hot 0.300 -> 28.509",
    "pol (pack-side readout, not a receipt key): cold 0.104 -> 0.044  colder 0.061 -> 0.093  hot 0.159 -> 0.080",
    "rows closed: 0  bound: 100000",
    "uncovered stages (9):",
    "verify: ok",
)


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "gate_timing_record.py", *args], cwd=HERE,
                          capture_output=True, text=True, timeout=600)


def _resummarize(rec):
    for s in gtr.STARTS:
        rec["starts"][s]["flags"] = gtr.derive_flags(rec["starts"][s])
    rec["summary"] = gtr.summarize(rec)
    return rec


def _doctor_colder_gap(rec):
    """Move the colder earliest open-gate evaluation onto the crossing, so the
    gap is 0, and update the flags and summary to match."""
    rec = copy.deepcopy(rec)
    b = rec["starts"]["colder"]
    b["integrator"]["earliest_open_evaluation_t"] = b["crossing"]["event_t"]
    b["gap"] = gtr.gap_of(b["crossing"]["event_t"], b["crossing"]["event_t"])
    return _resummarize(rec)


def _doctor_colder_divergence(rec):
    """Set the colder divergence node_E to 5.0e-05 and update the flags and summary."""
    rec = copy.deepcopy(rec)
    rec["starts"]["colder"]["divergence"]["node_E"] = 5.0e-05
    return _resummarize(rec)


class GateTimingRecordTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = RECORD.read_text(encoding="utf-8")
        cls.rec = json.loads(cls.text)
        cls.src = KERNEL.read_text(encoding="utf-8")
        cls.kernel_sha = gtr.sha256_file(KERNEL)

    def problems(self, rec) -> list:
        return gtr.check_record(rec, self.src, self.kernel_sha)

    def test_verify_passes_with_markers(self):
        proc = _run("--verify")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for m in MARKERS:
            self.assertIn(m, proc.stdout)

    def test_default_mode_is_verify(self):
        proc = _run()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("verify: ok", proc.stdout)

    def test_stored_record_is_canonical_and_consistent(self):
        self.assertEqual(gtr.canonical(self.rec), self.text)
        self.assertEqual(self.problems(self.rec), [])
        self.assertEqual(self.rec["format"], "pack-side.gate-timing-record.v0")
        self.assertEqual(self.rec["rows_closed"], 0)
        self.assertEqual(self.rec["bound"], 100000)

    def test_kernel_is_unchanged(self):
        self.assertEqual(self.rec["kernel"]["sha256"], self.kernel_sha)
        self.assertEqual(self.rec["kernel"]["GATE_ON"], 0.55)
        self.assertEqual(self.rec["kernel"]["GATE_OFF"], 0.42)

    def test_gate_state_read_from_kernel_text(self):
        gs = gtr.read_gate_state(self.src)
        self.assertEqual(gs, self.rec["gate_state"])
        self.assertEqual(gs["state_attributes_set_in_call"], ["open"])
        self.assertNotIn("gate", gs["state_vector_keys"])
        self.assertEqual(gs["state_vector_sizes"], ["N", "N + 3"])
        self.assertEqual(gs["rhs_closure_reads"], ["gate_fn"])
        self.assertIs(gs["event"]["terminal"], False)
        self.assertEqual(gs["receipt_reads_conv_or_pol"], [])
        ids = [g["id"] for g in gtr.gate_state_statements(gs)]
        self.assertEqual(ids, ["G1", "G2", "G3", "G4", "G5"])

    def test_colder_gap_is_outside_the_time_floor(self):
        b = self.rec["starts"]["colder"]
        self.assertGreater(abs(b["gap"]), b["floors"]["time"])
        self.assertLess(b["gap"], 0)
        self.assertTrue(b["integrator"]["first_open_flip_on_rejected_step"])
        self.assertGreater(b["integrator"]["first_open_flip_t"], b["crossing"]["event_t"])
        for r in b["ladder"]:
            self.assertGreater(abs(r["gap"]), b["floors"]["time"], r["method"])

    def test_starts_that_begin_open_have_no_crossing_and_no_divergence(self):
        for s in ("cold", "hot"):
            b = self.rec["starts"][s]
            self.assertTrue(b["open_at_start"])
            self.assertIsNone(b["crossing"]["event_t"])
            self.assertIsNone(b["gap"])
            self.assertEqual(b["divergence"]["node_E"], 0)

    def test_close_branch_and_readouts(self):
        for s in gtr.STARTS:
            b = self.rec["starts"][s]
            self.assertFalse(b["flags"]["close_branch_fired"])
            self.assertEqual(b["readouts"]["conv"]["initial"], 0.3)
            self.assertEqual(b["flags"]["conv"], "grows")
        self.assertIn("not receipt keys", self.rec["readouts_note"])

    def test_tampered_values_are_rejected(self):
        cases = []
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["gap"] = 0.0
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["floors"]["time"] = 10.0
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["floors"]["liveness_node_E"] = 1e-9
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["flags"]["divergence_above_liveness_floor"] = True
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["close_branch"]["integrator_close_flips"] = 1
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["summary"]["divergence_above_replay_floor"] = []
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["rows_closed"] = 1
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["bound"] = 200000
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["gate_state_statements"] = rec["gate_state_statements"][:4]
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["uncovered_stages"] = rec["uncovered_stages"][:-1]
        cases.append(rec)
        for i, r in enumerate(cases):
            self.assertTrue(self.problems(r), i)

    def test_changed_kernel_digest_is_rejected(self):
        self.assertTrue(gtr.check_record(self.rec, self.src, "0" * 64))

    def test_missing_or_malformed_record_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            for path in (Path(d) / "missing.json", bad):
                proc = _run("--verify", "--record", str(path))
                self.assertNotEqual(proc.returncode, 0)
                self.assertNotIn("verify: ok", proc.stdout)

    def test_tampered_record_file_fails_closed(self):
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["gap"] = 0.0
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.json"
            p.write_text(gtr.canonical(rec), encoding="utf-8")
            proc = _run("--verify", "--record", str(p))
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("verify: ok", proc.stdout)

    def test_separate_verifier_section(self):
        proc = subprocess.run([sys.executable, "verify_pack_computations.py", "--gate-timing"],
                              cwd=HERE, capture_output=True, text=True, timeout=600)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("failed: 0", proc.stdout)

    @unittest.skipUnless(HAVE_SCIPY, "numpy and scipy are not importable")
    def test_recompute_reproduces_stored_record(self):
        proc = _run("--recompute")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class ColderRegressionTest(unittest.TestCase):
    """Documents the early open of the integrator's gate from the colder start.

    measure_gap() takes a kernel module and returns the gap between the
    earliest open-gate right-hand-side evaluation and the located crossing.
    On the current kernel the gap is outside the time floor and matches the
    stored record. A rewritten kernel can use the same function as its
    acceptance check: there the gap must come within the stored time floor.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.rec = json.loads(RECORD.read_text(encoding="utf-8"))

    @unittest.skipUnless(HAVE_SCIPY, "numpy and scipy are not importable")
    def test_current_kernel_colder_gap_is_outside_the_floor_and_matches_the_record(self):
        cp = gtr._load_kernel()
        m = gtr.measure_gap(cp, "colder")
        b = self.rec["starts"]["colder"]
        floor = b["floors"]["time"]
        self.assertGreater(abs(m["gap"]), floor)
        self.assertLessEqual(abs(m["gap"] - b["gap"]), floor)
        self.assertLessEqual(abs(m["crossing_t"] - b["crossing"]["event_t"]), floor)
        self.assertLessEqual(abs(m["first_open_flip_t"] - b["integrator"]["first_open_flip_t"]), floor)

    @unittest.skipUnless(HAVE_SCIPY, "numpy and scipy are not importable")
    def test_measurement_restores_the_kernel_module(self):
        cp = gtr._load_kernel()
        before = (cp.HysteresisGate, cp.solve_ivp, cp.METHOD, cp.RTOL, cp.ATOL)
        gtr.measure_start(cp, "colder", {"RTOL": 1e-6, "ATOL": 1e-7})
        self.assertEqual(before, (cp.HysteresisGate, cp.solve_ivp, cp.METHOD, cp.RTOL, cp.ATOL))

    def test_kernel_file_is_byte_identical_to_the_record(self):
        self.assertEqual(gtr.sha256_file(KERNEL), self.rec["kernel"]["sha256"])


class GateTimingSpotRerunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rec = json.loads(RECORD.read_text(encoding="utf-8"))
        cls.src = KERNEL.read_text(encoding="utf-8")
        cls.sha = gtr.sha256_file(KERNEL)

    def test_spot_set_is_the_declared_one(self):
        self.assertEqual(gtr.SPOT_SET, (("colder", "timing"), ("colder", "divergence"),
                                        ("colder", "ladder probe 0"), ("cold", "divergence")))
        self.assertEqual(gtr.SPOT_LADDER_PROBE, ("colder", 0))
        row = self.rec["starts"]["colder"]["ladder"][0]
        self.assertEqual([row["method"], row["rtol"], row["atol"]], list(gtr.FLOOR_PROBES[0]))
        self.assertIsNotNone(self.rec["starts"]["colder"]["crossing"]["event_t"])

    def test_spot_rerun_without_numpy_or_scipy_is_unavailable_not_a_pass(self):
        proc = _run("--spot-rerun")
        if HAVE_SCIPY:
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("spot rerun: ok", proc.stdout)
        else:
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("spot rerun: unavailable", proc.stdout)
            self.assertIn("not a pass", proc.stdout)
            self.assertNotIn("spot rerun: ok", proc.stdout)

    def _doctored_fails_spot_rerun(self, rec, needle):
        self.assertEqual(gtr.check_record(rec, self.src, self.sha), [])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "doctored.json"
            path.write_text(gtr.canonical(rec), encoding="utf-8")
            proc = _run("--verify", "--record", str(path))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            proc = _run("--spot-rerun", "--record", str(path))
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("spot rerun: ok", proc.stdout)
            if HAVE_SCIPY:
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn(needle, proc.stdout)
                self.assertIn("spot rerun: FAILED", proc.stdout)
            else:
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn("not a pass", proc.stdout)

    def test_doctored_colder_gap_passes_verify_but_fails_the_spot_rerun(self):
        rec = _doctor_colder_gap(self.rec)
        self.assertEqual(rec["starts"]["colder"]["gap"], 0.0)
        self.assertEqual(rec["summary"]["gap_outside_time_floor"], [])
        self._doctored_fails_spot_rerun(rec, "colder gap")

    def test_doctored_colder_divergence_passes_verify_but_fails_the_spot_rerun(self):
        rec = _doctor_colder_divergence(self.rec)
        self.assertEqual(rec["summary"]["divergence_above_replay_floor"], [])
        self._doctored_fails_spot_rerun(rec, "colder divergence node_E")

    def test_doctored_ladder_probe_row_passes_verify_but_fails_the_spot_rerun(self):
        rec = copy.deepcopy(self.rec)
        row = rec["starts"]["colder"]["ladder"][0]
        row["first_open_flip_t"] = gtr.rnd_or_none(float(row["first_open_flip_t"]) + 1.0)
        rec = _resummarize(rec)
        self._doctored_fails_spot_rerun(rec, "colder ladder probe 0 first open flip")

    def test_doctored_cold_divergence_passes_verify_but_fails_the_spot_rerun(self):
        rec = copy.deepcopy(self.rec)
        rec["starts"]["cold"]["divergence"]["node_E"] = 0.01
        rec = _resummarize(rec)
        self._doctored_fails_spot_rerun(rec, "cold divergence node_E")

    def test_audit_reports_c33_unavailable_without_scipy_and_never_passed(self):
        import claim_recheck_audit as cra
        rec = cra.audit()
        row = next(r for r in rec["claims"] if r["claim_id"] == "C33")
        spot = row["kernel_spot_rerun"]
        if HAVE_SCIPY:
            self.assertEqual(spot["status"], "passed")
            self.assertEqual(row["status"], "passed")
            self.assertEqual(rec["summary"]["unavailable"], 0)
        else:
            self.assertEqual(spot["status"], "unavailable")
            self.assertEqual(spot["exit_code"], 2)
            self.assertEqual(row["status"], "unavailable")
            self.assertEqual(row["kill_status"], "not-checked")
            self.assertEqual(rec["summary"]["unavailable"], 2)
            self.assertEqual(rec["summary"]["passed"], 22)

    def test_audit_fails_c33_on_the_doctored_colder_gap(self):
        import claim_recheck_audit as cra
        rec = _doctor_colder_gap(self.rec)
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "repo"
            shutil.copytree(HERE, repo / "pack_side", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            shutil.copy2(KERNEL, repo / "coherence_pump.py")
            ledger = HERE.parent / "harness"
            if ledger.is_dir():
                shutil.copytree(ledger, repo / "harness")
            (repo / "pack_side" / "gate_timing_record.json").write_text(gtr.canonical(rec), encoding="utf-8")
            out = cra.audit(repo=repo)
        row = next(r for r in out["claims"] if r["claim_id"] == "C33")
        self.assertEqual(row["status"], "failed", row["problems"])
        self.assertFalse(out["ok"])
        if HAVE_SCIPY:
            self.assertEqual(row["kernel_spot_rerun"]["status"], "failed")
            self.assertTrue(any("kernel spot rerun" in x for x in row["problems"]), row["problems"])


if __name__ == "__main__":
    unittest.main()
