#!/usr/bin/env python3
"""Pre-registered, generator-independent checks for executable audit rows (pack-side only).

Each executable row of pack_side/claim_recheck_audit.py declares an expected
exit code and expected stdout markers (and, where declared, file digests).
This utility stores that expectation next to a SHA-256 digest of the
expectation, fixed before the row's command is run. The stored expectation is
read from pack_side/preregistered_checks.json. It is not produced by running
the row's command.

Before any row command is run, the live expectation in the claim registry is
compared with the stored expectation. If the live expectation changed and no
recorded spec change names both the stored digest and the new digest, the
check fails closed. Each row records that the checked goal was fixed before
the run.

Beside the verdict, uncovered_stages names every stage this check does not
cover.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files and
  writes nothing. No network. Does not import the kernel or the stepper.
* The row commands are not run here. The declared bound stays 100000. No
  open row is closed, and no receipt, rule set, or bound is changed.
  Closed is never certified. Schema remains mbcad.receipt.v0.

Run
---
python3 preregistered_checks.py [--json] [--verify]
Exit 0 when the record is produced (and, with --verify, when every check
passes), 1 on a missing or malformed input or a failed check (fail closed, no
partial record), 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Sequence

FORMAT = "pack-side.preregistered-checks.v0"
STORED_FORMAT = "pack-side.preregistered-checks.v0"
HERE = Path(__file__).resolve().parent
DEFAULT_STORED = HERE / "preregistered_checks.json"
HEX64 = set("0123456789abcdef")

UNCOVERED_STAGES = (
    {
        "stage": "claim_command_execution",
        "why": "the executable row commands are not rerun here; only the stored expectation is compared with the claim registry",
    },
    {
        "stage": "expectation_authorship",
        "why": "who wrote each expectation, and whether it was chosen before any earlier run, is not dated beyond the stored record",
    },
    {
        "stage": "spec_change_justification",
        "why": "a recorded spec change is checked for digest linkage, not for whether the change was justified",
    },
    {
        "stage": "statement_fidelity",
        "why": "whether the stored expectation matches the prose of the source note is not checked",
    },
    {
        "stage": "git_history_ordering",
        "why": "git history is not read to prove that the stored digest was committed before the row command ran",
    },
    {
        "stage": "python_runtime_and_stdlib",
        "why": "the comparison runs on the Python interpreter and standard library",
    },
    {
        "stage": "report_rendering",
        "why": "the text and JSON rendering of this record is not compared",
    },
)


class CheckError(ValueError):
    """Fail-closed input error. No partial record is returned."""


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest_of(expectation: Any) -> str:
    return hashlib.sha256(canonical(expectation).encode("ascii")).hexdigest()


def _hex64(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX64


def live_expectations(audit_path: Path) -> list[dict[str, Any]]:
    """Read executable expectations from the claim registry without running commands."""
    if not audit_path.is_file():
        raise CheckError("claim registry %s not found. No partial record." % audit_path.name)
    import importlib.util
    spec = importlib.util.spec_from_file_location("preregistered_claim_registry", audit_path)
    if spec is None or spec.loader is None:
        raise CheckError("claim registry could not be loaded. No partial record.")
    cra = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = cra
    try:
        spec.loader.exec_module(cra)
    except Exception as exc:
        raise CheckError("claim registry could not be read (%s). No partial record." % type(exc).__name__)
    rows = []
    for claim in cra.CLAIMS:
        if claim.kind != cra.EXECUTABLE:
            continue
        expectation = {
            "claim_id": claim.claim_id,
            "file_checks": [{"path": p, "sha256": h} for p, h in claim.file_checks],
            "steps": [
                {
                    "args": list(step.args),
                    "exit_code": step.exit_code,
                    "stdout_markers": list(step.stdout_markers),
                    "stdout_sha256": step.stdout_sha256,
                    "file_sha256": step.file_sha256,
                }
                for step in claim.steps
            ],
        }
        rows.append(expectation)
    rows.sort(key=lambda r: r["claim_id"])
    return rows


def load_stored(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise CheckError("stored expectations %s not found. No partial record." % path.name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckError("stored expectations are not readable JSON (%s). No partial record." % type(exc).__name__)
    if not isinstance(data, dict):
        raise CheckError("stored expectations must be a JSON object. No partial record.")
    if data.get("format") != STORED_FORMAT:
        raise CheckError("stored expectations have an unexpected format. No partial record.")
    if not isinstance(data.get("rows"), list) or not isinstance(data.get("spec_changes"), list):
        raise CheckError("stored expectations must list rows and spec_changes. No partial record.")
    return data


def _spec_allows(changes: list[Any], claim_id: str, previous: str, new: str, problems: list[str]) -> bool:
    allowed = False
    for i, change in enumerate(changes):
        if not isinstance(change, dict):
            continue
        cid = change.get("claim_id")
        prev = change.get("previous_expectation_sha256")
        nxt = change.get("new_expectation_sha256")
        note = change.get("note")
        if not isinstance(cid, str) or not _hex64(prev) or not _hex64(nxt) or not isinstance(note, str) or not note.strip():
            continue
        if cid == claim_id and prev == previous and nxt == new:
            allowed = True
    return allowed


def build_report(stored_path: Path, audit_path: Path) -> dict[str, Any]:
    stored = load_stored(stored_path)
    live = live_expectations(audit_path)
    live_by = {row["claim_id"]: row for row in live}
    problems: list[str] = []
    seen: set[str] = set()
    out_rows: list[dict[str, Any]] = []
    changes = stored["spec_changes"]
    for i, change in enumerate(changes):
        if not isinstance(change, dict):
            problems.append("spec change %d is not an object" % i)
            continue
        cid0 = change.get("claim_id")
        prev0 = change.get("previous_expectation_sha256")
        nxt0 = change.get("new_expectation_sha256")
        note0 = change.get("note")
        if (not isinstance(cid0, str) or not _hex64(prev0) or not _hex64(nxt0)
                or not isinstance(note0, str) or not note0.strip()):
            problems.append("spec change %d is malformed" % i)

    for raw in stored["rows"]:
        if not isinstance(raw, dict):
            problems.append("stored row is not an object")
            continue
        cid = raw.get("claim_id")
        expectation = raw.get("expectation")
        stored_digest = raw.get("expectation_sha256")
        fixed = raw.get("goal_fixed_before_run")
        independent = raw.get("generator_independent")
        if not isinstance(cid, str) or not isinstance(expectation, dict):
            problems.append("stored row is missing claim_id or expectation")
            continue
        if cid in seen:
            problems.append("%s: duplicate stored row" % cid)
            continue
        seen.add(cid)
        if expectation.get("claim_id") != cid:
            problems.append("%s: stored expectation claim_id differs" % cid)
        recomputed = digest_of(expectation)
        digest_ok = _hex64(stored_digest) and stored_digest == recomputed
        if not digest_ok:
            problems.append("%s: stored expectation digest does not match the stored expectation" % cid)
        if fixed is not True:
            problems.append("%s: goal_fixed_before_run is not true" % cid)
        if independent is not True:
            problems.append("%s: generator_independent is not true" % cid)
        live_exp = live_by.get(cid)
        if live_exp is None:
            problems.append("%s: stored row is not an executable audit row" % cid)
            live_digest = None
            match = False
            via_spec = False
        else:
            live_digest = digest_of(live_exp)
            match = live_digest == stored_digest and live_exp == expectation
            via_spec = False
            if not match:
                via_spec = _spec_allows(changes, cid, str(stored_digest), str(live_digest), problems)
                if not via_spec:
                    problems.append(
                        "%s: expectation changed without a recorded spec change" % cid
                    )
        steps = expectation.get("steps") if isinstance(expectation.get("steps"), list) else []
        marker_count = 0
        exit_codes = []
        for step in steps:
            if isinstance(step, dict):
                exit_codes.append(step.get("exit_code"))
                markers = step.get("stdout_markers")
                if isinstance(markers, list):
                    marker_count += len(markers)
        out_rows.append({
            "claim_id": cid,
            "exit_codes": exit_codes,
            "marker_count": marker_count,
            "file_check_count": len(expectation.get("file_checks") or []) if isinstance(expectation.get("file_checks"), list) else 0,
            "expectation_sha256": stored_digest,
            "recomputed_expectation_sha256": recomputed,
            "live_expectation_sha256": live_digest,
            "stored_digest_matches_expectation": digest_ok,
            "live_matches_stored": bool(match),
            "recorded_spec_change": bool(via_spec),
            "goal_fixed_before_run": fixed is True,
            "generator_independent": independent is True,
        })

    missing = sorted(set(live_by) - seen)
    for cid in missing:
        problems.append("%s: executable audit row has no stored expectation" % cid)

    out_rows.sort(key=lambda r: r["claim_id"])
    fixed_count = sum(1 for r in out_rows if r["goal_fixed_before_run"])
    matched = sum(1 for r in out_rows if r["live_matches_stored"])
    spec_used = sum(1 for r in out_rows if r["recorded_spec_change"])
    if not UNCOVERED_STAGES:
        problems.append("uncovered_stages is empty")

    return {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": not problems,
        "problems": problems,
        "stored": "pack_side/preregistered_checks.json" if stored_path.resolve() == DEFAULT_STORED.resolve() else stored_path.name,
        "executable_rows": len(live),
        "stored_rows": len(out_rows),
        "matched_rows": matched,
        "recorded_spec_changes": len(changes),
        "spec_changes_used": spec_used,
        "goal_fixed_before_run_rows": fixed_count,
        "rows": out_rows,
        "verdict": (
            "each executable audit row has a stored expected exit code and markers with a digest "
            "of that expectation; the live expectation matches the stored expectation, and each "
            "row records that the checked goal was fixed before the run"
            if not problems else
            "the stored expectations do not match the executable audit rows"
        ),
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
        "uncovered_stages_note": (
            "this check compares stored expectations with the claim registry and does not rerun "
            "the row commands; the stages listed here are not covered"
        ),
    }


def format_report(rec: dict[str, Any]) -> str:
    lines = [
        "preregistered_checks (%s; format label only, not a schema; schema remains "
        "mbcad.receipt.v0; closed is never certified)" % rec["format"],
        "ok: %s" % rec["ok"],
        "stored: %s" % rec["stored"],
        "executable rows: %d  stored rows: %d  matched rows: %d" % (
            rec["executable_rows"], rec["stored_rows"], rec["matched_rows"]),
        "recorded spec changes: %d  spec changes used: %d" % (
            rec["recorded_spec_changes"], rec["spec_changes_used"]),
        "goal fixed before run: %d/%d" % (rec["goal_fixed_before_run_rows"], rec["stored_rows"]),
        "",
        "rows:",
    ]
    for row in rec["rows"]:
        lines.append(
            "  %s  exit %s  markers %d  expectation %s  live matches stored: %s  "
            "goal fixed before run: %s  generator independent: %s" % (
                row["claim_id"],
                ",".join(str(x) for x in row["exit_codes"]),
                row["marker_count"],
                row["expectation_sha256"],
                row["live_matches_stored"],
                row["goal_fixed_before_run"],
                row["generator_independent"],
            )
        )
    lines += ["", "verdict: %s" % rec["verdict"], "uncovered stages (%d):" % len(rec["uncovered_stages"])]
    for st in rec["uncovered_stages"]:
        lines.append("  %s: %s" % (st["stage"], st["why"]))
    for p in rec["problems"]:
        lines.append("  PROBLEM " + p)
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pre-registered, generator-independent checks of executable audit-row expectations."
    )
    parser.add_argument("--stored", default=None, help="stored expectations JSON")
    parser.add_argument("--audit", default=None, help="claim registry module")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    parser.add_argument("--verify", action="store_true", help="also check the stored expectations")
    args = parser.parse_args(list(argv) if argv is not None else None)
    stored = Path(args.stored) if args.stored else DEFAULT_STORED
    audit = Path(args.audit) if args.audit else HERE / "claim_recheck_audit.py"
    try:
        rec = build_report(stored, audit)
    except CheckError as exc:
        print("preregistered_checks: " + str(exc), file=sys.stderr)
        return 1
    if args.json:
        json.dump(rec, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_report(rec))
        if args.verify:
            sys.stdout.write("verify: %s\n" % ("ok" if rec["ok"] else "FAILED"))
            for p in rec["problems"]:
                sys.stdout.write("  PROBLEM " + p + "\n")
    if args.verify and not rec["ok"]:
        return 1
    return 0 if rec["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
