"""Tests for verify_split_record (pack-side only). Run:
python -m unittest test_verify_split_record   (from pack_side/)

Split records under test are built here with verify_split_record itself
(--receipts path) and, for ledger records, read from the checked-in ledger
through residual_dual_specialize only to obtain a record to check.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import verify_split_record as vsr

HERE = Path(__file__).resolve().parent
MODULE = HERE / "verify_split_record.py"
LOG = HERE / "quiet_center_log.md"
FORBIDDEN = ("residual_dual_specialize", "residual_ledger", "residual_dual_order",
             "coherence_pump")


def _receipt_split(dynamic=()):
    return vsr.build_receipt_split(
        vsr.read_recorded_receipts(vsr.DEFAULT_RECEIPTS), dynamic, "receipts_v0_recorded.jsonl"
    )


def _ledger_split(dynamic=()):
    proc = subprocess.run(
        [sys.executable, "residual_dual_specialize.py", "--emit-split", *dynamic],
        cwd=HERE, capture_output=True, text=True, timeout=300, check=True,
    )
    return json.loads(proc.stdout)


def _run_cli(args, stdin=None):
    return subprocess.run(
        [sys.executable, "verify_split_record.py", *args],
        cwd=HERE, input=stdin, capture_output=True, text=True, timeout=300,
    )


class TestHappyPath(unittest.TestCase):
    def test_recorded_receipts_against_log(self):
        r = vsr.verify(_receipt_split(), LOG)
        self.assertTrue(r["ok"], r["problems"])
        self.assertEqual(r["digests"], {
            "spec_sha256": "8ba86b36b2bd9cc68ce2c5a74b02f4a222c8d2452065718f91a5b139f52b3139",
            "input_sha256": "214f241b748b82413e2c51ac133b527491acf0a56bc0e426d0d5009d6bc54cfd",
            "derivation_sha256": "71ec6117d24e88e1b4487829321b4814eb93e97bc6e978a5d808dcd4fcc385d3",
        })
        self.assertTrue(all(good for _, good in r["checks"]))

    def test_built_record_matches_emitted_record(self):
        proc = subprocess.run(
            [sys.executable, "residual_dual_specialize.py", "--receipts", "--emit-split"],
            cwd=HERE, capture_output=True, text=True, timeout=300, check=True,
        )
        self.assertEqual(vsr.canonical(json.loads(proc.stdout)), vsr.canonical(_receipt_split()))

    def test_ledger_records_pass_internal_checks(self):
        for dyn in ((), ("--dynamic", "fallback_charge")):
            r = vsr.verify_record(_ledger_split(dyn))
            self.assertTrue(r["ok"], r["problems"])

    def test_cli_receipts_record_and_stdin(self):
        p = _run_cli(["--receipts"])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("verified: True", p.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "SPLIT.json"
            f.write_text(json.dumps(_receipt_split()), encoding="utf-8")
            p = _run_cli(["--record", str(f), "--json"])
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertTrue(json.loads(p.stdout)["ok"])
        p = _run_cli([], stdin=json.dumps(_receipt_split()))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_cli_json_repeat_identical(self):
        a = _run_cli(["--receipts", "--json"])
        b = _run_cli(["--receipts", "--json"])
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(a.returncode, 0)

    def test_cli_writes_nothing(self):
        before = sorted(p.name for p in HERE.iterdir())
        _run_cli(["--receipts"])
        self.assertEqual(sorted(p.name for p in HERE.iterdir()), before)


class TestTamperingFailsClosed(unittest.TestCase):
    def assertRejected(self, split, fragment=None):
        r = vsr.verify(split, LOG)
        self.assertFalse(r["ok"])
        self.assertTrue(r["problems"])
        if fragment is not None:
            self.assertTrue(any(fragment in p for p in r["problems"]), r["problems"])
        return r

    def test_tampered_spec_sha256(self):
        s = _receipt_split()
        s["derivation"]["spec_sha256"] = "0" * 64
        r = self.assertRejected(s, "spec_sha256 does not match")
        self.assertFalse(r["internal_ok"])

    def test_tampered_input_sha256(self):
        s = _receipt_split()
        s["derivation"]["input_sha256"] = "0" * 64
        self.assertRejected(s, "input_sha256 does not match")

    def test_tampered_derivation_sha256(self):
        s = _receipt_split()
        s["derivation"]["derivation_sha256"] = "0" * 64
        self.assertRejected(s, "derivation_sha256 does not match")

    def test_tampered_rule_payload_rehashed(self):
        # Change a rule and recompute every digest: internal digests agree,
        # but replay and the log anchor must still reject it.
        s = _receipt_split()
        s["spec"]["clauses"][2]["atoms"][0]["value"] = "DEFERRED"
        s["derivation"]["spec_sha256"] = vsr.sha(s["spec"])
        body = {k: v for k, v in s["derivation"].items() if k != "derivation_sha256"}
        s["derivation"]["derivation_sha256"] = vsr.sha(body)
        r = self.assertRejected(s)
        self.assertFalse(r["anchor"]["ok"])

    def test_tampered_derivation_step(self):
        s = _receipt_split()
        s["derivation"]["steps"][0]["outcome"] = "open"
        self.assertRejected(s, "step 0")

    def test_tampered_output(self):
        s = _receipt_split()
        s["derivation"]["output"]["specialized"]["n_closed"] = 5
        self.assertRejected(s, "output differs")

    def test_tampered_input_value(self):
        s = _receipt_split()
        key = sorted(s["inputs"])[0]
        s["inputs"][key]["thesis"] = "LIVE" if s["inputs"][key]["thesis"] != "LIVE" else "DEFERRED"
        self.assertRejected(s, "input_sha256 does not match")

    def test_bad_format_labels(self):
        s = _receipt_split()
        s["format"] = "pack-side.something-else.v0"
        self.assertRejected(s, "split record must have format")
        s = _receipt_split()
        s["derivation"]["format"] = "pack-side.other.v0"
        self.assertRejected(s, "derivation must have format")
        s = _receipt_split()
        s["spec"]["format"] = "pack-side.other.v0"
        self.assertRejected(s, "spec format must be")

    def test_malformed_records(self):
        for bad in ([], "text", 3, None, {}, {"format": vsr.SPLIT_FORMAT}):
            self.assertRejected(bad)
        s = _receipt_split()
        s["extra"] = 1
        self.assertRejected(s)

    def test_dynamic_record_internally_ok_but_not_anchored(self):
        r = vsr.verify(_receipt_split(("thesis",)), LOG)
        self.assertTrue(r["internal_ok"], r["problems"])
        self.assertFalse(r["anchor"]["ok"])
        self.assertFalse(r["ok"])

    def test_cli_exit_1_on_tamper_and_malformed(self):
        s = _receipt_split()
        s["derivation"]["derivation_sha256"] = "0" * 64
        p = _run_cli(["--record", "-"], stdin=json.dumps(s))
        self.assertEqual(p.returncode, 1)
        self.assertIn("derivation_sha256 does not match", p.stdout)
        p = _run_cli(["--record", "-"], stdin="{not json")
        self.assertEqual(p.returncode, 1)
        self.assertIn("not valid JSON", p.stderr)
        p = _run_cli(["--record", "no_such_split.json"])
        self.assertEqual(p.returncode, 1)
        self.assertIn("not found", p.stderr)


class TestAnchorLog(unittest.TestCase):
    def _log_copy(self, tmp, text):
        p = Path(tmp) / "quiet_center_log.md"
        p.write_text(text, encoding="utf-8")
        return p

    def test_tampered_anchor(self):
        text = LOG.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            for old, new in (("71ec6117d24e", "71ec6117d24f"),
                             ("214f241b748b", "214f241b748c"),
                             ("8ba86b36b2bd", "8ba86b36b2be")):
                self.assertIn(old, text)
                log = self._log_copy(tmp, text.replace(old, new))
                r = vsr.verify(_receipt_split(), log)
                self.assertFalse(r["ok"], old)
                self.assertTrue(any("anchor mismatch" in p for p in r["problems"]), r["problems"])

    def test_missing_anchor(self):
        text = LOG.read_text(encoding="utf-8")
        kept = [l for l in text.splitlines() if "derivation sha256" not in l]
        with tempfile.TemporaryDirectory() as tmp:
            log = self._log_copy(tmp, "\n".join(kept) + "\n")
            r = vsr.verify(_receipt_split(), log)
        self.assertFalse(r["ok"])
        self.assertTrue(any("no spec/input/derivation anchor" in p for p in r["problems"]))

    def test_missing_log_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = vsr.verify(_receipt_split(), Path(tmp) / "absent.md")
        self.assertFalse(r["ok"])
        self.assertTrue(any("anchor log not found" in p for p in r["problems"]))

    def test_cli_anchor_log_flag(self):
        text = LOG.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            good = self._log_copy(tmp, text)
            p = _run_cli(["--receipts", "--anchor-log", str(good)])
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            bad = Path(tmp) / "bad.md"
            bad.write_text(text.replace("71ec6117d24e", "000000000000"), encoding="utf-8")
            p = _run_cli(["--receipts", "--anchor-log", str(bad)])
            self.assertEqual(p.returncode, 1)
            self.assertIn("anchor mismatch", p.stdout)
            p = _run_cli(["--receipts", "--anchor-log", str(Path(tmp) / "absent.md")])
            self.assertEqual(p.returncode, 1)


class TestNoSharedCode(unittest.TestCase):
    def test_ast_imports(self):
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, "__import__")
        for name in FORBIDDEN:
            self.assertNotIn(name, imported)
        stdlib = set(sys.stdlib_module_names)
        self.assertTrue(imported <= stdlib, imported - stdlib)

    def test_no_dynamic_loading_or_exec_of_other_modules(self):
        # Names used in code (the module docstring may name the other
        # modules to state the boundary).
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        used = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                used.add(node.id)
            elif isinstance(node, ast.Attribute):
                used.add(node.attr)
            elif isinstance(node, ast.alias):
                used.add(node.name.split(".")[0])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if not node.value.startswith("\n") and len(node.value) < 200:
                    used.add(node.value)
        for name in FORBIDDEN + ("importlib", "runpy"):
            self.assertFalse(any(name in x for x in used), name)

    def test_import_loads_no_forbidden_module(self):
        code = (
            "import sys; sys.path.insert(0, %r); import verify_split_record; "
            "print(','.join(m for m in sys.modules if m in %r))" % (str(HERE), FORBIDDEN)
        )
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           timeout=60, check=True)
        self.assertEqual(p.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
