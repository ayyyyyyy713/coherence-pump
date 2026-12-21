"""Tests for trust_anchor_bundle (pack-side only). Run:
python -m unittest test_trust_anchor_bundle   (from pack_side/)

Bundles are written only to temporary directories outside the repository.
Repository changes are made only on copies in a temporary directory.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import trust_anchor_bundle as tab

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPT = HERE / "trust_anchor_bundle.py"
PACK_MODULES = (
    "residual_dual_order", "residual_ledger", "residual_dual_specialize",
    "verify_split_record", "verify_pack_computations", "claim_recheck_audit",
    "statement_anchor_check", "coherence_pump",
)


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def redigest(bundle):
    body = {k: v for k, v in bundle.items() if k != "bundle_sha256"}
    bundle["bundle_sha256"] = hashlib.sha256(canon(body).encode("ascii")).hexdigest()
    return bundle


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="trust-anchor-")
        self.tmp = Path(self._tmp.name)
        self.repo = self.tmp / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(REPO, self.repo, ignore=ignore)
        self.bundle_path = self.tmp / "bundle.json"

    def tearDown(self):
        self._tmp.cleanup()

    def export(self, path=None):
        bundle = tab.build_bundle(self.repo)
        (path or self.bundle_path).write_text(tab.file_text(bundle), encoding="utf-8")
        return bundle

    def write(self, bundle):
        self.bundle_path.write_text(tab.file_text(bundle), encoding="utf-8")

    def verify(self, expected=None):
        return tab.verify_bundle(self.bundle_path, self.repo, expected)

    def snapshot(self):
        out = {}
        for p in sorted(self.repo.rglob("*")):
            if p.is_file():
                out[p.relative_to(self.repo).as_posix()] = p.read_bytes()
        return out


class TestLiveBundle(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="trust-anchor-live-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def cli(self, *args, cwd=HERE):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd,
                              capture_output=True, text=True)

    def test_export_verify_round_trip(self):
        out = self.tmp / "b.json"
        p = self.cli("--export", str(out))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("bundle_sha256:", p.stdout)
        v = self.cli("--verify", str(out))
        self.assertEqual(v.returncode, 0, v.stdout + v.stderr)
        self.assertIn("verified: True", v.stdout)

    def test_repeat_exports_byte_identical(self):
        a, b = self.tmp / "a.json", self.tmp / "b.json"
        self.assertEqual(self.cli("--export", str(a)).returncode, 0)
        self.assertEqual(self.cli("--export", str(b)).returncode, 0)
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_print_json_equals_exported_file(self):
        out = self.tmp / "b.json"
        self.cli("--export", str(out))
        p = self.cli("--print", "--json")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.encode("utf-8"), out.read_bytes())

    def test_bundle_contents(self):
        b = tab.build_bundle(REPO)
        self.assertEqual(b["format"], "pack-side.trust-anchor-bundle.v0")
        self.assertEqual(set(b), {"format", "files", "quiet_center_log_sha256",
                                  "audit_sha256", "bundle_sha256"})
        self.assertEqual(list(b["files"]), sorted(b["files"]))
        self.assertIn("harness/136/ledger.csv", b["files"])
        self.assertIn("pack_side/quiet_center_log.md", b["files"])
        self.assertIn("pack_side/trust_anchor_bundle.py", b["files"])
        self.assertFalse(any("__pycache__" in k or k.endswith((".pyc", ".pyo")) for k in b["files"]))
        for rel, digest in b["files"].items():
            self.assertEqual(digest, hashlib.sha256((REPO / rel).read_bytes()).hexdigest(), rel)
        self.assertEqual(b["quiet_center_log_sha256"], b["files"]["pack_side/quiet_center_log.md"])
        audit = subprocess.run([sys.executable, "claim_recheck_audit.py", "--json"], cwd=HERE,
                               capture_output=True, text=True)
        self.assertEqual(b["audit_sha256"], json.loads(audit.stdout)["audit_sha256"])
        self.assertEqual(b["bundle_sha256"], tab.bundle_digest(b))

    def test_expected_bundle_sha256_pin(self):
        out = self.tmp / "b.json"
        self.cli("--export", str(out))
        digest = json.loads(out.read_text(encoding="utf-8"))["bundle_sha256"]
        ok = self.cli("--verify", str(out), "--expected-bundle-sha256", digest)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        bad = self.cli("--verify", str(out), "--expected-bundle-sha256", "0" * 64)
        self.assertEqual(bad.returncode, 1)
        malformed = self.cli("--verify", str(out), "--expected-bundle-sha256", "xyz")
        self.assertEqual(malformed.returncode, 1)

    def test_verify_json_deterministic(self):
        out = self.tmp / "b.json"
        self.cli("--export", str(out))
        a = self.cli("--verify", str(out), "--json")
        b = self.cli("--verify", str(out), "--json")
        self.assertEqual(a.returncode, 0)
        self.assertEqual(a.stdout, b.stdout)
        self.assertTrue(json.loads(a.stdout)["verified"])

    def test_pycache_files_are_ignored(self):
        out = self.tmp / "b.json"
        self.cli("--export", str(out))
        before = out.read_bytes()
        stray = HERE / "__pycache__" / "trust_anchor_test_stray.pyc"
        stray.parent.mkdir(exist_ok=True)
        stray.write_bytes(b"x")
        try:
            self.cli("--export", str(out))
            self.assertEqual(out.read_bytes(), before)
        finally:
            stray.unlink()


class TestInRepoRefusal(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="trust-anchor-refuse-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=HERE,
                              capture_output=True, text=True)

    def test_export_inside_pack_side_refused(self):
        target = HERE / "bundle_should_not_exist.json"
        p = self.cli("--export", str(target))
        self.assertEqual(p.returncode, 1)
        self.assertIn("refusing", p.stderr)
        self.assertFalse(target.exists())

    def test_export_inside_repo_root_refused_relative(self):
        p = self.cli("--export", "../bundle_should_not_exist.json")
        self.assertEqual(p.returncode, 1)
        self.assertFalse((REPO / "bundle_should_not_exist.json").exists())

    def test_export_through_symlink_into_repo_refused(self):
        link = self.tmp / "link"
        link.symlink_to(HERE)
        target = link / "bundle_should_not_exist.json"
        p = self.cli("--export", str(target))
        self.assertEqual(p.returncode, 1)
        self.assertFalse((HERE / "bundle_should_not_exist.json").exists())

    def test_export_through_dotdot_into_repo_refused(self):
        target = REPO / "harness" / ".." / "pack_side" / ".." / "bundle_should_not_exist.json"
        p = self.cli("--export", str(target))
        self.assertEqual(p.returncode, 1)
        self.assertFalse((REPO / "bundle_should_not_exist.json").exists())

    def test_allow_in_repo_for_test_override(self):
        target = HERE / "bundle_test_override.json"
        try:
            p = self.cli("--export", str(target), "--allow-in-repo-for-test")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(target.exists())
        finally:
            if target.exists():
                target.unlink()

    def test_no_bundle_committed_in_repo(self):
        # The utility and its tests are Python sources named *anchor_bundle.py;
        # they are not bundles. A bundle is a data file.
        sources = {"pack_side/trust_anchor_bundle.py", "pack_side/test_trust_anchor_bundle.py"}
        tracked = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(tracked.returncode, 0, tracked.stderr)
        names = [n for n in tracked.stdout.split("\0") if n]
        for src in sorted(sources):
            self.assertIn(src, names)
        for name in names:
            if name in sources:
                continue
            self.assertNotIn("trust-anchor-bundle", name)
            self.assertNotIn("anchor_bundle", Path(name).name)
        # Any tracked file, or any file under pack_side/, that parses as JSON
        # with the bundle format label is a committed bundle.
        candidates = {REPO / n for n in names}
        candidates.update(p for p in (REPO / "pack_side").rglob("*") if p.is_file())
        for p in sorted(candidates):
            if not p.is_file() or p.suffix in (".py", ".pyc"):
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(data, dict):
                self.assertNotEqual(data.get("format"), tab.FORMAT, p.relative_to(REPO).as_posix())


class TestIsolation(unittest.TestCase):
    def test_imports_are_stdlib_only(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id == "__import__":
                    names.add("<dynamic>")
                if isinstance(f, ast.Attribute) and f.attr in ("import_module", "spec_from_file_location"):
                    names.add("<dynamic>")
        self.assertFalse(names & set(PACK_MODULES), names)
        self.assertNotIn("<dynamic>", names)
        stdlib = set(sys.stdlib_module_names)
        self.assertTrue(names <= stdlib | {"__future__"}, names - stdlib)

    def test_fresh_import_loads_no_pack_module(self):
        code = (
            "import sys; sys.path.insert(0, %r); import trust_anchor_bundle; "
            "print(','.join(m for m in %r if m in sys.modules))"
        ) % (str(HERE), list(PACK_MODULES))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=HERE)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "")


class TestVerifyFailsClosed(_Base):
    def assertFails(self, result, phrase=None):
        self.assertFalse(result["verified"], result)
        if phrase:
            self.assertTrue(any(phrase in p for p in result["problems"]), result["problems"])

    def test_copy_verifies(self):
        self.export()
        r = self.verify()
        self.assertTrue(r["verified"], r["problems"])

    def test_missing_bundle_fails(self):
        with self.assertRaises(tab.BundleError):
            self.verify()

    def test_malformed_json_fails(self):
        self.bundle_path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(tab.BundleError):
            self.verify()

    def test_wrong_format_fails(self):
        b = self.export()
        b["format"] = "other"
        self.write(redigest(b))
        with self.assertRaises(tab.BundleError):
            self.verify()

    def test_missing_top_key_fails(self):
        b = self.export()
        del b["audit_sha256"]
        self.write(b)
        with self.assertRaises(tab.BundleError):
            self.verify()

    def test_extra_top_key_fails(self):
        b = self.export()
        b["extra"] = 1
        self.write(b)
        with self.assertRaises(tab.BundleError):
            self.verify()

    def test_non_hex_digest_fails(self):
        b = self.export()
        b["files"]["pack_side/ris13_residuals.md"] = "Z" * 64
        self.write(redigest(b))
        with self.assertRaises(tab.BundleError):
            self.verify()

    def test_bundle_sha256_mismatch_fails(self):
        b = self.export()
        b["bundle_sha256"] = "0" * 64
        self.write(b)
        self.assertFails(self.verify(), "bundle_sha256")

    def test_edited_entry_without_redigest_fails(self):
        b = self.export()
        b["files"]["pack_side/ris13_residuals.md"] = "0" * 64
        self.write(b)
        self.assertFails(self.verify(), "bundle_sha256")

    def test_changed_pack_side_file_fails(self):
        self.export()
        p = self.repo / "pack_side" / "ris13_residuals.md"
        p.write_text(p.read_text(encoding="utf-8") + "\nadded\n", encoding="utf-8")
        self.assertFails(self.verify(), "sha256 differs for pack_side/ris13_residuals.md")

    def test_changed_ledger_fails(self):
        self.export()
        p = self.repo / "harness" / "136" / "ledger.csv"
        p.write_text(p.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assertFails(self.verify(), "harness/136/ledger.csv")

    def test_changed_quiet_center_log_fails(self):
        self.export()
        p = self.repo / "pack_side" / "quiet_center_log.md"
        p.write_text(p.read_text(encoding="utf-8") + "[2026-12-20] added\n", encoding="utf-8")
        r = self.verify()
        self.assertFails(r, "quiet_center_log_sha256 differs from the repository")

    def test_quiet_center_field_disagrees_with_files_fails(self):
        b = self.export()
        b["quiet_center_log_sha256"] = "1" * 64
        self.write(redigest(b))
        self.assertFails(self.verify(), "quiet_center_log_sha256 differs from files")

    def test_missing_repo_file_fails(self):
        self.export()
        (self.repo / "pack_side" / "mnet_residual_note.md").unlink()
        self.assertFails(self.verify(), "missing in the repository")

    def test_extra_pack_side_file_fails(self):
        self.export()
        (self.repo / "pack_side" / "extra_note.md").write_text("extra\n", encoding="utf-8")
        self.assertFails(self.verify(), "not listed in bundle")

    def test_audit_digest_mismatch_fails(self):
        b = self.export()
        b["audit_sha256"] = "2" * 64
        self.write(redigest(b))
        self.assertFails(self.verify(), "live audit_sha256")

    def test_live_audit_failing_fails(self):
        self.export()
        p = self.repo / "pack_side" / "claim_recheck_audit.py"
        text = p.read_text(encoding="utf-8")
        marker = '\nif __name__ == "__main__":'
        self.assertIn(marker, text)
        p.write_text(text.replace(marker, "\nraise SystemExit(3)\n" + marker, 1), encoding="utf-8")
        self.assertFails(self.verify(), "live audit failed")

    def test_export_fails_when_audit_fails(self):
        p = self.repo / "pack_side" / "claim_recheck_audit.py"
        text = p.read_text(encoding="utf-8")
        marker = '\nif __name__ == "__main__":'
        self.assertIn(marker, text)
        p.write_text(text.replace(marker, "\nraise SystemExit(3)\n" + marker, 1), encoding="utf-8")
        with self.assertRaises(tab.BundleError):
            tab.build_bundle(self.repo)

    def test_verify_and_export_do_not_mutate_repo(self):
        self.export()
        before = self.snapshot()
        self.verify()
        tab.build_bundle(self.repo)
        p = self.repo / "pack_side" / "ris13_residuals.md"
        p.write_text(p.read_text(encoding="utf-8") + "\nadded\n", encoding="utf-8")
        changed = self.snapshot()
        self.assertFalse(self.verify()["verified"])
        self.assertEqual(self.snapshot(), changed)
        self.assertNotEqual(before, changed)

    def test_cli_verify_exit_codes_on_copy(self):
        self.export()
        p = subprocess.run([sys.executable, str(self.repo / "pack_side" / "trust_anchor_bundle.py"),
                            "--verify", str(self.bundle_path)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        (self.repo / "pack_side" / "extra_note.md").write_text("extra\n", encoding="utf-8")
        p = subprocess.run([sys.executable, str(self.repo / "pack_side" / "trust_anchor_bundle.py"),
                            "--verify", str(self.bundle_path)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)


if __name__ == "__main__":
    unittest.main()
