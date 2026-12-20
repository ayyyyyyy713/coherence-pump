"""Out-of-repo trust anchor bundle (pack-side only).

Export a deterministic digest bundle of the pack_side/ files, the 136 ledger,
the quiet-center log, and the live claim-to-recheck audit digest, so the owner
can keep a copy outside the repository and later check the repository against
that external copy. Verify compares an external bundle with the live
repository and fails closed on any difference.

The bundle is a JSON record. Its top-level bundle_sha256 is the SHA-256 of the
canonical JSON of the bundle without that field, so the owner can pin either
the whole JSON file or the single 64-hex bundle_sha256 outside the repository.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Imports nothing
  from any other pack_side/ module. The live audit digest is read by running
  claim_recheck_audit.py --json as a separate process.
* Reads repository files and writes nothing inside the repository. --export
  refuses a path inside the repository tree unless --allow-in-repo-for-test
  is given. No bundle is kept in the repository.
* An external trust anchor takes effect only once the owner exports and pins
  a bundle outside the repository and verifies against that external copy.
  A bundle kept inside the repository and its git history anchors nothing
  outside it.
* The format label pack-side.trust-anchor-bundle.v0 names this record only;
  it is not a schema. Schema remains mbcad.receipt.v0.

Run
---
python3 trust_anchor_bundle.py --export PATH [--allow-in-repo-for-test]
python3 trust_anchor_bundle.py --verify PATH [--expected-bundle-sha256 HEX] [--json]
python3 trust_anchor_bundle.py --print [--json]
Exit 0 on success, 1 on any failure or refusal.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

FORMAT = "pack-side.trust-anchor-bundle.v0"
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PACK_SIDE_REL = "pack_side"
LEDGER_REL = "harness/136/ledger.csv"
LOG_REL = "pack_side/quiet_center_log.md"
EXCLUDED_DIRS = frozenset({"__pycache__"})
EXCLUDED_SUFFIXES = (".pyc", ".pyo")
HEX64 = re.compile(r"[0-9a-f]{64}")
TOP_KEYS = frozenset({
    "format", "files", "quiet_center_log_sha256", "audit_sha256", "bundle_sha256",
})


class BundleError(ValueError):
    """Fail-closed bundle error."""


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def file_text(obj: Any) -> str:
    """Deterministic file form: sorted keys, two-space indent, final newline."""
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bundle_digest(bundle: dict[str, Any]) -> str:
    body = {k: v for k, v in bundle.items() if k != "bundle_sha256"}
    return sha_bytes(canonical(body).encode("ascii"))


def collect_files(repo: Path) -> dict[str, str]:
    pack = repo / PACK_SIDE_REL
    if not pack.is_dir():
        raise BundleError("pack_side/ not found in " + str(repo))
    out: dict[str, str] = {}
    for root, dirs, names in os.walk(pack):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
        for name in sorted(names):
            if name.endswith(EXCLUDED_SUFFIXES):
                continue
            path = Path(root) / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(repo).as_posix()
            out[rel] = sha_bytes(path.read_bytes())
    ledger = repo / LEDGER_REL
    if not ledger.is_file():
        raise BundleError(LEDGER_REL + " not found")
    out[LEDGER_REL] = sha_bytes(ledger.read_bytes())
    if LOG_REL not in out:
        raise BundleError(LOG_REL + " not found")
    return {k: out[k] for k in sorted(out)}


def live_audit_sha256(repo: Path) -> str:
    script = repo / PACK_SIDE_REL / "claim_recheck_audit.py"
    if not script.is_file():
        raise BundleError("pack_side/claim_recheck_audit.py not found")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--json"],
            cwd=repo / PACK_SIDE_REL,
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BundleError("claim_recheck_audit.py could not run (%s)" % type(exc).__name__)
    if proc.returncode != 0:
        raise BundleError("claim_recheck_audit.py exited %d; no bundle" % proc.returncode)
    try:
        rec = json.loads(proc.stdout)
    except ValueError:
        raise BundleError("claim_recheck_audit.py --json did not print JSON")
    if not isinstance(rec, dict) or rec.get("ok") is not True:
        raise BundleError("claim_recheck_audit.py did not report ok true; no bundle")
    digest = rec.get("audit_sha256")
    if not isinstance(digest, str) or not HEX64.fullmatch(digest):
        raise BundleError("claim_recheck_audit.py audit_sha256 is not 64 hex digits")
    return digest


def build_bundle(repo: Path = REPO) -> dict[str, Any]:
    repo = repo.resolve()
    files = collect_files(repo)
    bundle = {
        "format": FORMAT,
        "files": files,
        "quiet_center_log_sha256": files[LOG_REL],
        "audit_sha256": live_audit_sha256(repo),
    }
    bundle["bundle_sha256"] = bundle_digest(bundle)
    return bundle


def inside_repo(path: Path, repo: Path) -> bool:
    target = path.resolve()
    root = repo.resolve()
    return target == root or root in target.parents


def load_bundle(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise BundleError("bundle file not found: " + str(path))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise BundleError("bundle is not valid JSON: %s" % exc)
    if not isinstance(data, dict):
        raise BundleError("bundle must be a JSON object")
    if data.get("format") != FORMAT:
        raise BundleError("bundle format must be %s" % FORMAT)
    keys = set(data)
    if keys != TOP_KEYS:
        raise BundleError(
            "bundle keys differ: missing %s, extra %s"
            % (sorted(TOP_KEYS - keys), sorted(keys - TOP_KEYS))
        )
    files = data["files"]
    if not isinstance(files, dict) or not files:
        raise BundleError("bundle files must be a non-empty object")
    for rel, digest in files.items():
        if not isinstance(rel, str) or rel.startswith("/") or ".." in Path(rel).parts:
            raise BundleError("bundle file path is not a relative POSIX path: %r" % (rel,))
        if not isinstance(digest, str) or not HEX64.fullmatch(digest):
            raise BundleError("bundle digest for %s is not 64 hex digits" % rel)
    for key in ("quiet_center_log_sha256", "audit_sha256", "bundle_sha256"):
        if not isinstance(data[key], str) or not HEX64.fullmatch(data[key]):
            raise BundleError("bundle %s is not 64 hex digits" % key)
    if LOG_REL not in files:
        raise BundleError("bundle files do not include " + LOG_REL)
    return data


def verify_bundle(path: Path, repo: Path = REPO,
                  expected: str | None = None) -> dict[str, Any]:
    repo = repo.resolve()
    problems: list[str] = []
    result: dict[str, Any] = {
        "format": "pack-side.trust-anchor-bundle-verify.v0",
        "bundle": str(path),
        "verified": False,
        "bundle_sha256": None,
        "problems": problems,
    }
    bundle = load_bundle(path)
    result["bundle_sha256"] = bundle["bundle_sha256"]
    recomputed = bundle_digest(bundle)
    if recomputed != bundle["bundle_sha256"]:
        problems.append("bundle_sha256 %s differs from recomputed %s"
                        % (bundle["bundle_sha256"][:12], recomputed[:12]))
    if expected is not None:
        if not HEX64.fullmatch(expected):
            raise BundleError("--expected-bundle-sha256 must be 64 lowercase hex digits")
        if expected != bundle["bundle_sha256"]:
            problems.append("bundle_sha256 differs from --expected-bundle-sha256")
        if expected != recomputed:
            problems.append("recomputed bundle_sha256 differs from --expected-bundle-sha256")
    live = collect_files(repo)
    recorded = bundle["files"]
    for rel in sorted(set(recorded) - set(live)):
        problems.append("file listed in bundle is missing in the repository: " + rel)
    for rel in sorted(set(live) - set(recorded)):
        problems.append("file in the repository is not listed in bundle: " + rel)
    for rel in sorted(set(live) & set(recorded)):
        if live[rel] != recorded[rel]:
            problems.append("sha256 differs for " + rel)
    if bundle["quiet_center_log_sha256"] != recorded[LOG_REL]:
        problems.append("quiet_center_log_sha256 differs from files[" + LOG_REL + "]")
    if LOG_REL in live and bundle["quiet_center_log_sha256"] != live[LOG_REL]:
        problems.append("quiet_center_log_sha256 differs from the repository " + LOG_REL)
    try:
        audit = live_audit_sha256(repo)
    except BundleError as exc:
        problems.append("live audit failed: " + str(exc))
    else:
        if audit != bundle["audit_sha256"]:
            problems.append("live audit_sha256 %s differs from bundle %s"
                            % (audit[:12], bundle["audit_sha256"][:12]))
    result["files_listed"] = len(recorded)
    result["files_live"] = len(live)
    result["verified"] = not problems
    return result


def summary_lines(bundle: dict[str, Any]) -> list[str]:
    return [
        "format: %s (format label only, not a schema; schema remains mbcad.receipt.v0)" % FORMAT,
        "files: %d" % len(bundle["files"]),
        "quiet_center_log_sha256: %s" % bundle["quiet_center_log_sha256"],
        "audit_sha256: %s" % bundle["audit_sha256"],
        "bundle_sha256: %s" % bundle["bundle_sha256"],
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export or verify an out-of-repo trust anchor bundle (pack-side)."
    )
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--export", metavar="PATH", help="write the bundle to PATH outside the repository")
    g.add_argument("--verify", metavar="PATH", help="verify the repository against the bundle at PATH")
    g.add_argument("--print", action="store_true", help="print the bundle without writing a file")
    parser.add_argument("--expected-bundle-sha256", metavar="HEX",
                        help="with --verify: also require this pinned bundle_sha256")
    parser.add_argument("--allow-in-repo-for-test", action="store_true",
                        help="with --export: allow a path inside the repository (test use only)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.export is not None:
            if args.expected_bundle_sha256 is not None:
                raise BundleError("--expected-bundle-sha256 is only used with --verify")
            target = Path(args.export)
            if inside_repo(target, REPO) and not args.allow_in_repo_for_test:
                raise BundleError(
                    "refusing to write a bundle inside the repository: %s. "
                    "Export it outside the repository." % target
                )
            if target.is_dir():
                raise BundleError("export path is a directory: %s" % target)
            bundle = build_bundle(REPO)
            target.write_text(file_text(bundle), encoding="utf-8")
            if args.json:
                json.dump({"exported": str(target), **bundle}, sys.stdout, indent=2, sort_keys=True)
                sys.stdout.write("\n")
            else:
                print("trust_anchor_bundle: exported " + str(target))
                print("\n".join(summary_lines(bundle)))
            return 0
        if args.print:
            if args.expected_bundle_sha256 is not None:
                raise BundleError("--expected-bundle-sha256 is only used with --verify")
            bundle = build_bundle(REPO)
            if args.json:
                sys.stdout.write(file_text(bundle))
            else:
                print("trust_anchor_bundle (%s; pack-side; inspection only)" % FORMAT)
                print("\n".join(summary_lines(bundle)))
            return 0
        if args.allow_in_repo_for_test:
            raise BundleError("--allow-in-repo-for-test is only used with --export")
        result = verify_bundle(Path(args.verify), REPO, args.expected_bundle_sha256)
        if args.json:
            json.dump(result, sys.stdout, indent=2, sort_keys=True)
            sys.stdout.write("\n")
        else:
            print("trust_anchor_bundle verify (pack-side; internal consistency against the bundle)")
            print("verified: %s" % result["verified"])
            print("bundle_sha256: %s" % result["bundle_sha256"])
            for p in result["problems"]:
                print("  problem: " + p)
        return 0 if result["verified"] else 1
    except (BundleError, OSError) as exc:
        print("trust_anchor_bundle: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
