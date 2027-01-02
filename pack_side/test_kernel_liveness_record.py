"""Tests for pack_side/kernel_liveness_record.py (standard library only).

The recompute test runs the frozen kernel and is skipped when numpy or scipy
is not importable.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import kernel_liveness_record as klr  # noqa: E402

RECORD = HERE / "kernel_liveness_record.json"
KERNEL = HERE.parent / "coherence_pump.py"
HAVE_SCIPY = all(importlib.util.find_spec(m) is not None for m in ("numpy", "scipy"))

MARKERS = (
    "kernel liveness record (pack-side.kernel-liveness-record.v0)",
    "floor colder: node_E 1.44e-01  mean_E 6.80e-04  ema 6.48e-04  replayed_gate_fraction 0.00e+00",
    "cold holonomy: node_E 5.02e-01 LIVE  mean_E 3.94e-03 LIVE  replayed_gate_fraction 0.00e+00 zero",
    "switch cells: 234  zero 53  noise 10  WEAK 34  LIVE 119  structural-zero 18",
    "structural zeros: Z1, Z2, Z3, Z4",
    "readers of theta[2]: clock_rate_2",
    "gate reads: mean(E)",
    "kernel RTOL 1e-05 below measured colder floor (ema) 6.48e-04: True (observation only)",
    "rows closed: 0  bound: 100000",
    "uncovered stages (8):",
    "verify: ok",
)


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "kernel_liveness_record.py", *args], cwd=HERE,
                          capture_output=True, text=True, timeout=600)


class KernelLivenessRecordTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = RECORD.read_text(encoding="utf-8")
        cls.rec = json.loads(cls.text)
        cls.src = KERNEL.read_text(encoding="utf-8")
        cls.kernel_sha = klr.sha256_file(KERNEL)

    def problems(self, rec) -> list:
        return klr.check_record(rec, self.src, self.kernel_sha)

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
        self.assertEqual(klr.canonical(self.rec), self.text)
        self.assertEqual(self.problems(self.rec), [])
        self.assertEqual(self.rec["format"], "pack-side.kernel-liveness-record.v0")
        self.assertEqual(self.rec["rows_closed"], 0)
        self.assertEqual(self.rec["bound"], 100000)

    def test_kernel_is_unchanged(self):
        self.assertEqual(self.rec["kernel"]["sha256"], self.kernel_sha)
        self.assertEqual(self.rec["kernel"]["RTOL"], 1e-5)
        self.assertEqual(self.rec["kernel"]["LIVE_WEAK"], 1e-4)

    def test_classify(self):
        self.assertEqual(klr.classify(0.0, 1e-3, 1e-4), "zero")
        self.assertEqual(klr.classify(5e-4, 1e-3, 1e-4), "noise")
        self.assertEqual(klr.classify(1e-3, 1e-3, 1e-4), "noise")
        self.assertEqual(klr.classify(5e-3, 1e-3, 1e-4), "WEAK")
        self.assertEqual(klr.classify(5e-2, 1e-3, 1e-4), "LIVE")
        self.assertEqual(klr.classify(5e-5, 1e-6, 1e-4), "WEAK")

    def test_below_floor_is_never_promoted(self):
        for start, block in self.rec["starts"].items():
            for name, sw in list(block["switches"].items()) + list(block["aux"].items()):
                floor = sw.get("floor", block["floor"])
                for obs, d in sw["delta"].items():
                    if d <= floor[obs]:
                        self.assertIn(sw["class"][obs], ("zero", "noise", "structural-zero"),
                                      (start, name, obs))

    def test_holonomy_node_energy_and_mean_energy_recorded_separately(self):
        cold = self.rec["starts"]["cold"]["switches"]["holonomy"]
        self.assertEqual(cold["class"]["node_E"], "LIVE")
        self.assertEqual(cold["delta"]["gate_frac_on"], 0)
        for start in ("cold", "colder", "hot"):
            h = self.rec["starts"][start]["switches"]["holonomy"]
            self.assertEqual(h["delta"]["gate_frac_on"], 0)
            self.assertNotEqual(h["delta"]["node_E"], h["delta"]["mean_E"])
        ids = [z["id"] for z in self.rec["structural_zeros"]]
        self.assertEqual(ids, ["Z1", "Z2", "Z3", "Z4"])

    def test_read_drive_map_from_kernel_text(self):
        drive = klr.read_drive_map(self.src)
        self.assertEqual(drive, self.rec["read_drive_map"])
        self.assertEqual(drive["readers"]["theta[2]"], ["clock_rate_2"])
        self.assertEqual(drive["readers"]["mean(E)"], ["gate"])
        self.assertTrue(all(abs(x) == 0 for x in klr.default_cycle_column_sums(self.src)))
        self.assertEqual(klr.structural_zeros(self.src, drive), self.rec["structural_zeros"])

    def test_relabel_below_floor_cell_is_rejected(self):
        rec = copy.deepcopy(self.rec)
        cell = rec["starts"]["colder"]["switches"]["theta_mid_shift"]
        self.assertEqual(cell["class"]["node_E"], "noise")
        cell["class"]["node_E"] = "LIVE"
        cell["measured_class"]["node_E"] = "LIVE"
        self.assertTrue(self.problems(rec))

    def test_promoted_structural_zero_is_rejected(self):
        rec = copy.deepcopy(self.rec)
        cell = rec["starts"]["cold"]["switches"]["theta_slow_shift"]
        self.assertEqual(cell["class"]["node_E"], "structural-zero")
        cell["class"]["node_E"] = "LIVE"
        self.assertTrue(self.problems(rec))

    def test_tampered_delta_floor_or_counts_are_rejected(self):
        cases = []
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["switches"]["theta_mid_shift"]["delta"]["node_E"] = 1.0
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["starts"]["colder"]["floor"]["node_E"] = 1e-9
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["summary"]["classes"]["LIVE"] += 1
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["rows_closed"] = 1
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["bound"] = 200000
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["structural_zeros"] = rec["structural_zeros"][:3]
        cases.append(rec)
        rec = copy.deepcopy(self.rec)
        rec["uncovered_stages"] = rec["uncovered_stages"][:-1]
        cases.append(rec)
        for i, r in enumerate(cases):
            self.assertTrue(self.problems(r), i)

    def test_changed_kernel_digest_is_rejected(self):
        self.assertTrue(klr.check_record(self.rec, self.src, "0" * 64))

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
        rec["starts"]["colder"]["switches"]["theta_mid_shift"]["class"]["node_E"] = "LIVE"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.json"
            p.write_text(klr.canonical(rec), encoding="utf-8")
            proc = _run("--verify", "--record", str(p))
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("verify: ok", proc.stdout)

    def test_separate_verifier_section(self):
        proc = subprocess.run([sys.executable, "verify_pack_computations.py", "--kernel-liveness"],
                              cwd=HERE, capture_output=True, text=True, timeout=600)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("failed: 0", proc.stdout)

    @unittest.skipUnless(HAVE_SCIPY, "numpy and scipy are not importable")
    def test_recompute_reproduces_stored_record(self):
        proc = _run("--recompute")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


def _doctor_cold_holonomy(rec):
    """Set the cold holonomy node_E delta to 5.0e-05 and update its classes and the summary."""
    rec = copy.deepcopy(rec)
    cell = rec["starts"]["cold"]["switches"]["holonomy"]
    cell["delta"]["node_E"] = 5.0e-05
    lw = rec["kernel"]["LIVE_WEAK"]
    floor = rec["starts"]["cold"]["floor"]
    for o in klr.OBSERVABLES:
        cell["measured_class"][o] = klr.classify(cell["delta"][o], floor[o], lw)
        cell["class"][o] = cell["measured_class"][o]
    rec["summary"] = klr.summarize(rec)
    return rec


def _tamper_spot_cells(rec, cells):
    """Move the stored delta of each given spot cell by more than its floor, and
    update its classes and the summary to match, so only a rerun can tell."""
    rec = copy.deepcopy(rec)
    lw = rec["kernel"]["LIVE_WEAK"]
    for start, _, name, o in cells:
        sw = rec["starts"][start]["switches"][name]
        floor = rec["starts"][start]["floor"]
        sw["delta"][o] = klr.rnd(float(sw["delta"][o]) + 3.0 * float(floor[o]) + 1e-3)
        sw["measured_class"][o] = klr.classify(sw["delta"][o], floor[o], lw)
        if sw["class"][o] != klr.STRUCTURAL:
            sw["class"][o] = sw["measured_class"][o]
    rec["summary"] = klr.summarize(rec)
    return rec


class KernelSpotRerunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rec = json.loads(RECORD.read_text(encoding="utf-8"))
        cls.src = KERNEL.read_text(encoding="utf-8")
        cls.sha = klr.sha256_file(KERNEL)

    def test_spot_set_is_the_declared_one(self):
        self.assertEqual(klr.SPOT_KEPT, (("cold", "holonomy"), ("colder", "holonomy"), ("hot", "holonomy"),
                                        ("cold", "theta_slow_shift"), ("cold", "clock_coupling")))
        self.assertEqual(klr.SPOT_CELLS, (
            ("cold", "holonomy"), ("cold", "clock_coupling"), ("cold", "theta_slow_shift"),
            ("colder", "holonomy"), ("colder", "ness"), ("colder", "theta_mid_shift"), ("colder", "theta_slow_shift"),
            ("hot", "holonomy"), ("hot", "theta_slow_shift")))
        self.assertEqual(klr.SPOT_CELLS, klr.spot_switch_cells())

    def test_spot_class_cells_follow_the_declared_rule_on_the_stored_record(self):
        self.assertEqual(klr.spot_class_cells(self.rec), klr.SPOT_CLASS_CELLS)
        for start in klr.STARTS:
            sw = self.rec["starts"][start]["switches"]
            present = {sw[n]["class"][o] for n, _, _ in klr.SWITCHES for o in klr.OBSERVABLES}
            chosen = {c for s, c, _, _ in klr.SPOT_CLASS_CELLS if s == start}
            self.assertEqual(chosen, present)
        for start, cls, name, o in klr.SPOT_CLASS_CELLS:
            self.assertEqual(self.rec["starts"][start]["switches"][name]["class"][o], cls)
            self.assertIn((start, name), klr.SPOT_CELLS)

    def _tampered_spot_class_fails(self, cls):
        cells = [c for c in klr.SPOT_CLASS_CELLS if c[1] == cls]
        self.assertTrue(cells)
        rec = _tamper_spot_cells(self.rec, cells)
        self.assertEqual(klr.check_record(rec, self.src, self.sha), [])
        if HAVE_SCIPY:
            problems, _ = klr.spot_rerun(rec)
            for start, _, name, o in cells:
                self.assertTrue(any(p.startswith("%s %s %s:" % (start, name, o)) for p in problems), problems)
        else:
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "tampered.json"
                path.write_text(klr.canonical(rec), encoding="utf-8")
                proc = _run("--spot-rerun", "--record", str(path))
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn("not a pass", proc.stdout)
                self.assertNotIn("spot rerun: ok", proc.stdout)

    def test_tampered_live_spot_cells_fail_the_spot_rerun(self):
        self._tampered_spot_class_fails("LIVE")

    def test_tampered_weak_spot_cell_fails_the_spot_rerun(self):
        self._tampered_spot_class_fails("WEAK")

    def test_tampered_noise_spot_cell_fails_the_spot_rerun(self):
        self._tampered_spot_class_fails("noise")

    def test_tampered_zero_spot_cells_fail_the_spot_rerun(self):
        self._tampered_spot_class_fails("zero")

    def test_tampered_structural_zero_spot_cells_fail_the_spot_rerun(self):
        self._tampered_spot_class_fails(klr.STRUCTURAL)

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

    def test_doctored_cold_holonomy_delta_passes_verify_but_fails_the_spot_rerun(self):
        rec = _doctor_cold_holonomy(self.rec)
        self.assertEqual(rec["starts"]["cold"]["switches"]["holonomy"]["class"]["node_E"], "noise")
        self.assertEqual(klr.check_record(rec, self.src, self.sha), [])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "doctored.json"
            path.write_text(klr.canonical(rec), encoding="utf-8")
            proc = _run("--verify", "--record", str(path))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            proc = _run("--spot-rerun", "--record", str(path))
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("spot rerun: ok", proc.stdout)
            if HAVE_SCIPY:
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                self.assertIn("cold holonomy node_E", proc.stdout)
                self.assertIn("spot rerun: FAILED", proc.stdout)
            else:
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn("not a pass", proc.stdout)

    def test_audit_reports_c32_unavailable_without_scipy_and_never_passed(self):
        import claim_recheck_audit as cra
        rec = cra.audit()
        row = next(r for r in rec["claims"] if r["claim_id"] == "C32")
        spot = row["kernel_spot_rerun"]
        if HAVE_SCIPY:
            self.assertEqual(spot["status"], "passed")
            self.assertEqual(row["status"], "passed")
            self.assertEqual(rec["summary"]["unavailable"], 0)
        else:
            self.assertEqual(spot["status"], "unavailable")
            self.assertEqual(spot["exit_code"], 2)
            self.assertEqual(row["status"], "unavailable")
            self.assertNotEqual(row["status"], "passed")
            self.assertEqual(row["kill_status"], "not-checked")
            self.assertEqual(rec["summary"]["unavailable"], 2)
            self.assertEqual(rec["summary"]["passed"], 22)

    def test_audit_fails_c32_on_the_doctored_cold_holonomy_delta(self):
        import claim_recheck_audit as cra
        rec = _doctor_cold_holonomy(self.rec)
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "repo"
            shutil_copy = __import__("shutil")
            shutil_copy.copytree(HERE, repo / "pack_side",
                                 ignore=shutil_copy.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            shutil_copy.copy2(KERNEL, repo / "coherence_pump.py")
            ledger = HERE.parent / "harness"
            if ledger.is_dir():
                shutil_copy.copytree(ledger, repo / "harness")
            (repo / "pack_side" / "kernel_liveness_record.json").write_text(klr.canonical(rec), encoding="utf-8")
            out = cra.audit(repo=repo)
        row = next(r for r in out["claims"] if r["claim_id"] == "C32")
        self.assertEqual(row["status"], "failed", row["problems"])
        self.assertFalse(out["ok"])
        if HAVE_SCIPY:
            self.assertEqual(row["kernel_spot_rerun"]["status"], "failed")
            self.assertTrue(any("kernel spot rerun" in x for x in row["problems"]), row["problems"])


if __name__ == "__main__":
    unittest.main()
