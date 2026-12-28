#!/usr/bin/env python3
"""Second-pass specialization / self-application residual (pack-side only).

Read-only report. The specializer of residual_dual_specialize.py is applied
to its own ordered first-match rule set, for the 136-ledger rule set
ledger_136_rules(100000) on harness/136/ledger.csv and for the recorded
receipt rule set receipt_v0_rules() on receipts_v0_recorded.jsonl:

* pass 1: specialize the original rule set on the data and read the
  specializer's own residual (active = decided at least one row; shadowed;
  unmatched);
* specialized residual rule set: the original clauses minus the shadowed and
  unmatched clauses, in the original order;
* pass 2: specialize the specialized residual rule set on the same data and
  record its clause-usage residual (active, shadowed, unmatched, dropped);
* fixpoint check: whether the pass-2 residual rule set equals the pass-1
  residual rule set, and whether the pass-2 usage residual is empty.

Equivalence records compare the original rule set with the specialized
residual rule set on every ledger row and every recorded receipt: identical
outcome, identical deciding clause (or empty residual program), identical
closed/held/open counts, and byte-identical per-row classification, with the
exact mismatch count.

Beside the equivalence verdict, uncovered_stages names every stage the
equivalence record does not cover, so partial equivalence is not read as
end-to-end soundness.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files and
  writes nothing. No network. Does not import the kernel or the stepper.
* The rule sets and the bound are declared parameters, not findings.
  "open" means the declared rule set does not settle the row. Closed is
  never certified. The report closes no open row, changes neither the rule
  set nor the bound, modifies no receipt, and reruns no solver.
  Schema remains mbcad.receipt.v0.

Run
---
python3 second_pass_specialization.py [--ledger PATH] [--receipts PATH] [--json] [--verify]
Exit 0 when the report is produced (and, with --verify, when every check
passes), 1 on a malformed input or a failed --verify check (fail closed, no
partial report), 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import residual_dual_specialize as rds
import residual_ledger as rl

FORMAT = "pack-side.second-pass-specialization.v0"
HERE = Path(__file__).resolve().parent
BOUND = rds.DEFAULT_CHARGE_BOUND

UNCOVERED_STAGES: tuple[dict[str, str], ...] = (
    {"stage": "ledger_csv_reading",
     "why": "the ledger CSV is read by residual_ledger.load_ledger before either rule set runs"},
    {"stage": "receipt_file_reading",
     "why": "the recorded receipts are read by residual_dual_specialize.load_receipts"},
    {"stage": "rule_table_parsing",
     "why": "both rule sets are built in Python by ledger_136_rules and receipt_v0_rules"},
    {"stage": "python_runtime_and_stdlib",
     "why": "both evaluations run on the same Python interpreter and standard library"},
    {"stage": "report_rendering",
     "why": "the text and JSON rendering of this record is not compared"},
    {"stage": "upstream_solver_execution",
     "why": "the solver that produced the ledger rows is not rerun or checked here"},
)


class SecondPassError(ValueError):
    """Fail-closed input or consistency error. No partial report."""


def _usage(run: rds.SpecializeRun, dropped: Sequence[str]) -> dict[str, Any]:
    s = run.specializer
    fired = dict(s.fired)
    return {
        "n_clauses": s.n_clauses,
        "active": [n for n, k in s.fired if k > 0 and n not in s.outside_schema],
        "shadowed": list(s.shadowed),
        "unmatched": list(s.unmatched),
        "undecidable": [n for n, _ in s.undecidable],
        "dropped": list(dropped),
        "fired": {n: fired[n] for n in fired},
        "rules_sha256": s.rules_sha256,
    }


def classify(records: Mapping[str, Mapping[str, Any]],
             rules: Sequence[rds.Clause]) -> dict[str, dict[str, Any]]:
    """Per-key first-match classification, mirroring specialize() semantics."""
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(records):
        rec = records[key]
        values = {c.name: c.evaluate(rec, frozenset()) for c in rules}
        pending: list[str] = []
        decided: rds.Clause | None = None
        for c in rules:
            v = values[c.name]
            if v is False:
                continue
            if v is None:
                pending.append(c.name)
                continue
            decided = c
            break
        if decided is not None and not pending:
            outcome = "closed" if decided.verdict == "close" else "held"
            out[key] = {"outcome": outcome, "decided_by": decided.name, "pending": [],
                        "then": None}
        else:
            out[key] = {"outcome": "open", "decided_by": None, "pending": list(pending),
                        "then": decided.name if decided else None}
    return out


def _counts(cls: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    return {k: sum(1 for v in cls.values() if v["outcome"] == k)
            for k in ("closed", "held", "open")}


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def equivalence(records: Mapping[str, Mapping[str, Any]], original: Sequence[rds.Clause],
                specialized: Sequence[rds.Clause]) -> dict[str, Any]:
    a = classify(records, original)
    b = classify(records, specialized)
    rows = []
    mismatches = 0
    for key in sorted(a):
        same_outcome = a[key]["outcome"] == b[key]["outcome"]
        same_clause = (a[key]["decided_by"], a[key]["pending"], a[key]["then"]) == (
            b[key]["decided_by"], b[key]["pending"], b[key]["then"])
        same_bytes = _canon(a[key]) == _canon(b[key])
        ok = same_outcome and same_clause and same_bytes
        mismatches += 0 if ok else 1
        rows.append({
            "key": key,
            "original": a[key],
            "specialized": b[key],
            "same_outcome": same_outcome,
            "same_deciding_clause_or_residual_program": same_clause,
            "byte_identical_classification": same_bytes,
            "equivalent": ok,
        })
    ca, cb = _counts(a), _counts(b)
    return {
        "rows": len(rows),
        "equivalent_rows": len(rows) - mismatches,
        "mismatches": mismatches,
        "counts_original": ca,
        "counts_specialized": cb,
        "counts_identical": ca == cb,
        "byte_identical_classification": _canon(a) == _canon(b),
        "equivalent": mismatches == 0 and ca == cb and _canon(a) == _canon(b),
        "per_row": rows,
    }


def rule_set_pass(name: str, records: Mapping[str, Mapping[str, Any]],
                  rules: Sequence[rds.Clause], specialize) -> dict[str, Any]:
    run1 = specialize(records, rules)
    u1 = _usage(run1, ())
    drop1 = [c.name for c in rules if c.name in set(u1["shadowed"]) | set(u1["unmatched"])]
    residual1 = tuple(c for c in rules if c.name not in drop1)
    run2 = specialize(records, residual1)
    u2 = _usage(run2, drop1)
    drop2 = [c.name for c in residual1
             if c.name in set(u2["shadowed"]) | set(u2["unmatched"])]
    residual2 = tuple(c for c in residual1 if c.name not in drop2)
    names1 = [c.name for c in residual1]
    names2 = [c.name for c in residual2]
    fixpoint = names1 == names2 and not drop2
    eq = equivalence(records, rules, residual1)
    return {
        "rule_set": name,
        "original_clauses": [c.name for c in rules],
        "original_clause_count": len(rules),
        "pass_1": u1,
        "specialized_residual_rule_set": names1,
        "pass_1_clause_count": len(names1),
        "pass_2": u2,
        "pass_2_residual_rule_set": names2,
        "pass_2_clause_count": len(names2),
        "pass_2_dropped": drop2,
        "fixpoint": fixpoint,
        "pass_2_changes_residual": not fixpoint,
        "equivalence": eq,
    }


def build_report(ledger: Path, receipts: Path) -> dict[str, Any]:
    try:
        rows = rl.load_ledger(ledger)
    except (rl.LedgerError, OSError, UnicodeDecodeError) as exc:
        msg = str(exc).rstrip(".")
        if "No partial" not in msg:
            msg += ". No partial report."
        raise SecondPassError("ledger cannot be read: " + msg)
    if not rows:
        raise SecondPassError("ledger has no rows. No partial report.")
    try:
        recs = rds.load_receipts(receipts)
    except (rds.SpecializeError, OSError, UnicodeDecodeError, ValueError) as exc:
        msg = str(exc).rstrip(".")
        if "No partial" not in msg:
            msg += ". No partial report."
        raise SecondPassError("receipts cannot be read: " + msg)
    ledger_records = rds.ledger_records(rows)
    try:
        led = rule_set_pass("ledger_136_rules(%d)" % BOUND, ledger_records,
                            rds.ledger_136_rules(BOUND),
                            lambda rec, rules: rds.specialize_ledger(rows, rules))
        rcp = rule_set_pass("receipt_v0_rules()", recs, rds.receipt_v0_rules(),
                            rds.specialize_receipts)
    except rds.SpecializeError as exc:
        raise SecondPassError("specialization failed: %s. No partial report." % exc)

    problems: list[str] = []
    for part in (led, rcp):
        if not part["equivalence"]["equivalent"]:
            problems.append("%s: original and specialized rule sets are not equivalent"
                            % part["rule_set"])
        if not part["fixpoint"]:
            problems.append("%s: pass 2 changes the residual rule set" % part["rule_set"])
    if not UNCOVERED_STAGES:
        problems.append("uncovered_stages is empty")

    return {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": not problems,
        "problems": problems,
        "sources": {
            "ledger": "harness/136/ledger.csv" if ledger.resolve() == rl.default_ledger_path().resolve()
            else ledger.name,
            "receipts": "pack_side/receipts_v0_recorded.jsonl"
            if receipts.resolve() == rds.default_receipts_path().resolve() else receipts.name,
        },
        "declared_bound": BOUND,
        "ledger": led,
        "receipts": rcp,
        "equivalence_summary": {
            "ledger_rows": led["equivalence"]["rows"],
            "ledger_equivalent_rows": led["equivalence"]["equivalent_rows"],
            "ledger_mismatches": led["equivalence"]["mismatches"],
            "receipts": rcp["equivalence"]["rows"],
            "receipts_equivalent": rcp["equivalence"]["equivalent_rows"],
            "receipt_mismatches": rcp["equivalence"]["mismatches"],
        },
        "fixpoint_both": led["fixpoint"] and rcp["fixpoint"],
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
        "uncovered_stages_note": "the equivalence records cover only the evaluation of the two "
                                 "rule sets on the recorded inputs; the stages listed here are "
                                 "not covered",
    }


def _usage_line(label: str, u: Mapping[str, Any]) -> str:
    def j(xs: Sequence[str]) -> str:
        return ", ".join(xs) if xs else "(none)"
    return "  %s: clauses %d  active: %s  shadowed: %s  unmatched: %s  dropped: %s" % (
        label, u["n_clauses"], j(u["active"]), j(u["shadowed"]), j(u["unmatched"]),
        j(u["dropped"]))


def format_report(rec: dict[str, Any]) -> str:
    lines = [
        "second_pass_specialization (%s; format label only, not a schema; schema remains "
        "mbcad.receipt.v0; closed is never certified)" % rec["format"],
        "ok: %s" % rec["ok"],
        "ledger: %s  receipts: %s" % (rec["sources"]["ledger"], rec["sources"]["receipts"]),
        "declared bound: %d" % rec["declared_bound"],
    ]
    for key in ("ledger", "receipts"):
        p = rec[key]
        e = p["equivalence"]
        lines += [
            "",
            "%s (%s):" % (key, p["rule_set"]),
            "  original clauses: %d  %s" % (p["original_clause_count"],
                                            ", ".join(p["original_clauses"])),
            _usage_line("pass 1", p["pass_1"]),
            "  specialized residual rule set: %d  %s" % (
                p["pass_1_clause_count"], ", ".join(p["specialized_residual_rule_set"])),
            _usage_line("pass 2", p["pass_2"]),
            "  pass 2 residual rule set: %d  %s" % (
                p["pass_2_clause_count"], ", ".join(p["pass_2_residual_rule_set"])),
            "  fixpoint: %s  pass 2 changes residual: %s" % (
                p["fixpoint"], p["pass_2_changes_residual"]),
            "  equivalence: rows %d  equivalent %d  mismatches %d  counts identical: %s  "
            "byte-identical classification: %s" % (
                e["rows"], e["equivalent_rows"], e["mismatches"], e["counts_identical"],
                e["byte_identical_classification"]),
            "  counts original: closed %d  held %d  open %d" % (
                e["counts_original"]["closed"], e["counts_original"]["held"],
                e["counts_original"]["open"]),
            "  counts specialized: closed %d  held %d  open %d" % (
                e["counts_specialized"]["closed"], e["counts_specialized"]["held"],
                e["counts_specialized"]["open"]),
        ]
    s = rec["equivalence_summary"]
    lines += [
        "",
        "equivalence summary: ledger %d/%d equivalent, mismatches %d; receipts %d/%d equivalent, "
        "mismatches %d" % (s["ledger_equivalent_rows"], s["ledger_rows"], s["ledger_mismatches"],
                           s["receipts_equivalent"], s["receipts"], s["receipt_mismatches"]),
        "fixpoint on both rule sets: %s" % rec["fixpoint_both"],
        "uncovered stages (%d):" % len(rec["uncovered_stages"]),
    ]
    for st in rec["uncovered_stages"]:
        lines.append("  %s: %s" % (st["stage"], st["why"]))
    for p in rec["problems"]:
        lines.append("  PROBLEM " + p)
    return "\n".join(lines) + "\n"


def verify_report(rec: dict[str, Any]) -> list[str]:
    problems = list(rec["problems"])
    for key in ("ledger", "receipts"):
        p = rec[key]
        if not p["fixpoint"]:
            problems.append(key + ": not a fixpoint")
        if p["equivalence"]["mismatches"] != 0:
            problems.append(key + ": equivalence mismatches")
    if not rec["uncovered_stages"]:
        problems.append("uncovered_stages is empty")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Second-pass specialization of the pack-side rule sets on their own "
                    "clause usage, with equivalence records (read-only)."
    )
    parser.add_argument("--ledger", default=None, help="ledger CSV (default harness/136/ledger.csv)")
    parser.add_argument("--receipts", default=None,
                        help="recorded receipts (default pack_side/receipts_v0_recorded.jsonl)")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    parser.add_argument("--verify", action="store_true",
                        help="also check fixpoint, equivalence, and uncovered stages")
    args = parser.parse_args(list(argv) if argv is not None else None)
    ledger = Path(args.ledger) if args.ledger else rl.default_ledger_path()
    receipts = Path(args.receipts) if args.receipts else rds.default_receipts_path()
    try:
        rec = build_report(ledger, receipts)
    except SecondPassError as exc:
        print("second_pass_specialization: " + str(exc), file=sys.stderr)
        return 1
    problems: list[str] = []
    if args.verify:
        problems = verify_report(rec)
        rec = dict(rec, verify={"ok": not problems, "problems": problems})
    if args.json:
        json.dump(rec, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_report(rec))
        if args.verify:
            sys.stdout.write("verify: %s\n" % ("ok" if not problems else "FAILED"))
            for p in problems:
                sys.stdout.write("  PROBLEM " + p + "\n")
    return 0 if rec["ok"] and not problems else 1


if __name__ == "__main__":
    sys.exit(main())
