#!/usr/bin/env python3
"""Recorded-receipt residual across the six recorded receipts (pack-side only).

Read-only commentary record. On the six recorded mbcad.receipt.v0 receipts,
three clauses of the declared receipt rule set receipt_v0_rules() never
match: hold-run-not-successful, close-pump-live, and
hold-load-above-soft-threshold. For every receipt and each of those three
clauses, this record lists the fields the clause needs, whether each field
is named in mbcad.receipt.v0, whether it is present on the receipt, the
recorded value, and the atom value (true, false, or unknown). It then says
whether a clause that does not match does so because a needed field is
absent, and if so whether the absence is a schema gap (the field is not
named in mbcad.receipt.v0) or a recording gap (the field is named in the
schema but absent from the recorded receipt).

The schema keys Qstar and center are absent on every recorded receipt. The
record states whether either key is needed by any of the three clauses.

Beside the verdict, uncovered_stages names every stage this record does not
cover.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files and
  writes nothing. No network. Does not import the kernel or the stepper.
* Commentary record only. No schema change. The rule set and the bound are
  declared parameters, not findings. The record closes no open row, changes
  neither the rule set nor the bound, modifies no receipt, and reruns no
  solver. Closed is never certified. Schema remains mbcad.receipt.v0.

Run
---
python3 recorded_receipt_residual.py [--receipts PATH] [--json] [--verify]
Exit 0 when the record is produced (and, with --verify, when every check
passes), 1 on a malformed input or a failed --verify check (fail closed, no
partial record), 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

FORMAT = "pack-side.recorded-receipt-residual.v0"
HERE = Path(__file__).resolve().parent
DEFAULT_RECEIPTS = HERE / "receipts_v0_recorded.jsonl"
SOFT_LOAD = 0.15  # receipt.schema.md: pump_live is LIVE and load_final > 0.15

# Keys named in receipt.schema.md (mbcad.receipt.v0), read-only.
SCHEMA_KEYS: frozenset[str] = frozenset({
    "schema", "file", "thesis", "y_shape", "FACE_BUNDLE", "PAIR", "SINK",
    "R_event", "R_event_gate", "ness", "seed", "holonomy_mean", "holonomy_rms",
    "coupling", "theta_dot", "load_final", "load_floor", "contain_E_end",
    "final_global_E", "final_ema", "gate_frac_on", "y0_mean", "nfev", "success",
    "pump_live", "Qstar", "center",
})
REQUIRED_KEYS: frozenset[str] = frozenset({"thesis", "y_shape", "SINK", "R_event"})

# receipt_v0_rules(), in declared order. Each atom is (field, op, value).
RULES: tuple[tuple[str, tuple[tuple[str, str, Any], ...], str], ...] = (
    ("hold-run-not-successful", (("success", "==", False),), "hold"),
    ("close-deferred-holonomy-withheld",
     (("thesis", "==", "DEFERRED"), ("SINK", "==", ["holonomy"])), "close"),
    ("close-live-empty-sink", (("thesis", "==", "LIVE"), ("SINK", "==", [])), "close"),
    ("close-native-event-record", (("R_event_gate", "==", "NATIVE"),), "close"),
    ("close-pump-live", (("pump_live", "==", True),), "close"),
    ("hold-load-above-soft-threshold", (("load_final", ">", SOFT_LOAD),), "hold"),
)
TARGET_CLAUSES = (
    "hold-run-not-successful",
    "close-pump-live",
    "hold-load-above-soft-threshold",
)
ABSENT_SCHEMA_KEYS = ("Qstar", "center")

UNCOVERED_STAGES: tuple[dict[str, str], ...] = (
    {"stage": "receipt_file_reading",
     "why": "the recorded receipts are read as JSON lines before any clause is evaluated"},
    {"stage": "receipt_transcription",
     "why": "each recorded receipt is a transcription of a printed kernel receipt, which is not rechecked"},
    {"stage": "rule_table_parsing",
     "why": "the receipt rule set is restated here as a declared table"},
    {"stage": "schema_text_reading",
     "why": "the schema key list is restated here from receipt.schema.md and the schema text is not parsed"},
    {"stage": "python_runtime_and_stdlib",
     "why": "the evaluation runs on the Python interpreter and standard library"},
    {"stage": "report_rendering",
     "why": "the text and JSON rendering of this record is not compared"},
    {"stage": "upstream_solver_execution",
     "why": "the kernel runs that printed the receipts are not rerun or checked here"},
)


class ReceiptResidualError(ValueError):
    """Fail-closed input or consistency error. No partial record."""


def load_receipts(path: Path) -> list[tuple[str, dict[str, Any]]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ReceiptResidualError("receipt file not found: %s. No partial record." % path.name)
    except UnicodeDecodeError:
        raise ReceiptResidualError("receipt file is not UTF-8. No partial record.")
    out: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for n, line in enumerate((l for l in text.splitlines() if l.strip()), start=1):
        try:
            item = json.loads(line)
        except ValueError:
            raise ReceiptResidualError("receipt line %d is not valid JSON. No partial record." % n)
        if not isinstance(item, dict) or set(item) != {"key", "receipt"}:
            raise ReceiptResidualError(
                "receipt line %d must be a {key, receipt} wrapper. No partial record." % n)
        key, rec = item["key"], item["receipt"]
        if not isinstance(key, str) or not key.strip() or not isinstance(rec, dict):
            raise ReceiptResidualError("receipt line %d: bad key or receipt. No partial record." % n)
        if key in seen:
            raise ReceiptResidualError("duplicate receipt key %r. No partial record." % key)
        unknown = sorted(set(rec) - SCHEMA_KEYS)
        if unknown:
            raise ReceiptResidualError(
                "receipt %r: keys outside mbcad.receipt.v0 %s. No partial record." % (key, unknown))
        missing = sorted(REQUIRED_KEYS - set(rec))
        if missing:
            raise ReceiptResidualError(
                "receipt %r: missing keys %s. No partial record." % (key, missing))
        if rec.get("R_event") != "DIRTY":
            raise ReceiptResidualError("receipt %r: R_event must be DIRTY. No partial record." % key)
        seen.add(key)
        out.append((key, rec))
    if not out:
        raise ReceiptResidualError("receipt file holds no receipts. No partial record.")
    return out


def _same_type(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    return type(a) is type(b)


def atom_value(field: str, op: str, want: Any, rec: Mapping[str, Any]) -> Any:
    if field not in rec:
        return "unknown"
    have = rec[field]
    if not _same_type(have, want):
        raise ReceiptResidualError("type mismatch on %r. No partial record." % field)
    if op == "==":
        ok = have == want
    elif op == ">":
        ok = have > want
    else:
        raise ReceiptResidualError("unsupported operator %r. No partial record." % op)
    return "true" if ok else "false"


def clause_value(atoms: Sequence[tuple[str, str, Any]], rec: Mapping[str, Any]) -> str:
    vals = [atom_value(f, op, v, rec) for f, op, v in atoms]
    if "false" in vals:
        return "false"
    if "unknown" in vals:
        return "unknown"
    return "true"


def first_match(rec: Mapping[str, Any]) -> dict[str, Any]:
    pending: list[str] = []
    for name, atoms, verdict in RULES:
        v = clause_value(atoms, rec)
        if v == "false":
            continue
        if v == "unknown":
            pending.append(name)
            continue
        if pending:
            return {"outcome": "open", "decided_by": None, "pending": pending, "then": name}
        return {"outcome": "closed" if verdict == "close" else "held",
                "decided_by": name, "pending": [], "then": None}
    return {"outcome": "held" if pending else "open", "decided_by": None,
            "pending": pending, "then": None}


def _gap(fields: Sequence[dict[str, Any]]) -> str:
    absent = [f for f in fields if not f["present"]]
    if not absent:
        return "none"
    if any(not f["in_schema"] for f in absent):
        return "schema_gap"
    return "recording_gap"


def clause_record(name: str, rec: Mapping[str, Any]) -> dict[str, Any]:
    rule = next(r for r in RULES if r[0] == name)
    fields = []
    for field, op, want in rule[1]:
        present = field in rec
        fields.append({
            "field": field,
            "op": op,
            "expected": want,
            "in_schema": field in SCHEMA_KEYS,
            "present": present,
            "recorded_value": rec[field] if present else None,
            "atom_value": atom_value(field, op, want, rec),
        })
    value = clause_value(rule[1], rec)
    gap = _gap(fields)
    if value == "unknown":
        reason = gap
    elif value == "false":
        reason = "recorded_value_does_not_satisfy_clause"
    else:
        reason = "clause_matches"
    return {
        "clause": name,
        "verdict": rule[2],
        "fields_needed": [f["field"] for f in fields],
        "fields": fields,
        "clause_value": value,
        "decidable": value != "unknown",
        "absence_gap": gap,
        "non_match_reason": reason,
    }


def build_report(receipts: Path) -> dict[str, Any]:
    items = load_receipts(receipts)
    raw = receipts.read_bytes()
    per_receipt = []
    usage = {name: {"true": 0, "false": 0, "unknown": 0} for name, _, _ in RULES}
    for key, rec in items:
        decision = first_match(rec)
        for name, atoms, _ in RULES:
            usage[name][clause_value(atoms, rec)] += 1
        clauses = [clause_record(name, rec) for name in TARGET_CLAUSES]
        per_receipt.append({
            "key": key,
            "keys_present": len(rec),
            "schema_keys_absent": sorted(SCHEMA_KEYS - set(rec)),
            "outcome": decision["outcome"],
            "decided_by": decision["decided_by"],
            "clauses": clauses,
        })
    n = len(items)
    unmatched = [name for name, _, _ in RULES if usage[name]["true"] == 0 and usage[name]["unknown"] == 0]
    pairs = [c for r in per_receipt for c in r["clauses"]]
    summary = {
        "receipts": n,
        "closed": sum(1 for r in per_receipt if r["outcome"] == "closed"),
        "held": sum(1 for r in per_receipt if r["outcome"] == "held"),
        "open": sum(1 for r in per_receipt if r["outcome"] == "open"),
        "closed_by": {name: sum(1 for r in per_receipt if r["decided_by"] == name)
                      for name, _, verdict in RULES if verdict == "close"
                      and any(r["decided_by"] == name for r in per_receipt)},
        "unmatched_clauses": unmatched,
        "target_clause_receipt_pairs": len(pairs),
        "pairs_decidable": sum(1 for c in pairs if c["decidable"]),
        "pairs_false": sum(1 for c in pairs if c["clause_value"] == "false"),
        "pairs_unknown": sum(1 for c in pairs if c["clause_value"] == "unknown"),
        "schema_gaps": sum(1 for c in pairs if c["absence_gap"] == "schema_gap"),
        "recording_gaps": sum(1 for c in pairs if c["absence_gap"] == "recording_gap"),
        "pairs_without_absence": sum(1 for c in pairs if c["absence_gap"] == "none"),
    }
    absent_counts = {k: sum(1 for _, rec in items if k not in rec) for k in ABSENT_SCHEMA_KEYS}
    needed = sorted({f for name in TARGET_CLAUSES for f in
                     next(r[1] for r in RULES if r[0] == name) for f in [f[0]]})
    problems: list[str] = []
    if tuple(unmatched) != TARGET_CLAUSES:
        problems.append("unmatched clauses differ from the three recorded clauses")
    if not UNCOVERED_STAGES:
        problems.append("uncovered_stages is empty")
    return {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": not problems,
        "problems": problems,
        "source": "pack_side/receipts_v0_recorded.jsonl"
        if receipts.resolve() == DEFAULT_RECEIPTS.resolve() else receipts.name,
        "receipts_sha256": hashlib.sha256(raw).hexdigest(),
        "rule_set": "receipt_v0_rules()",
        "rule_order": [name for name, _, _ in RULES],
        "target_clauses": [
            {"clause": name,
             "fields_needed": [a[0] for a in next(r[1] for r in RULES if r[0] == name)],
             "atoms": [{"field": f, "op": op, "value": v}
                       for f, op, v in next(r[1] for r in RULES if r[0] == name)]}
            for name in TARGET_CLAUSES
        ],
        "fields_needed_by_target_clauses": needed,
        "absent_schema_keys": {
            "keys": list(ABSENT_SCHEMA_KEYS),
            "absent_on_receipts": absent_counts,
            "needed_by_target_clauses": [k for k in ABSENT_SCHEMA_KEYS if k in needed],
        },
        "clause_usage": {name: dict(usage[name]) for name, _, _ in RULES},
        "per_receipt": per_receipt,
        "summary": summary,
        "verdict": (
            "the three unmatched clauses are decidable on every recorded receipt and false "
            "because the recorded values do not satisfy them; no needed field is absent, so "
            "the non-match is neither a schema gap nor a recording gap"
            if summary["pairs_unknown"] == 0 and summary["pairs_false"] == len(pairs)
            else "at least one target clause is not decided false on every recorded receipt"
        ),
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
        "uncovered_stages_note": "this record covers only the evaluation of the three clauses "
                                 "on the recorded receipts; the stages listed here are not covered",
    }


def format_report(rec: dict[str, Any]) -> str:
    s = rec["summary"]
    lines = [
        "recorded_receipt_residual (%s; format label only, not a schema; schema remains "
        "mbcad.receipt.v0; closed is never certified)" % rec["format"],
        "ok: %s" % rec["ok"],
        "source: %s  receipts sha256: %s" % (rec["source"], rec["receipts_sha256"]),
        "rule set: %s  order: %s" % (rec["rule_set"], ", ".join(rec["rule_order"])),
        "receipts: %d  closed: %d  held: %d  open: %d" % (
            s["receipts"], s["closed"], s["held"], s["open"]),
        "closed by: %s" % ", ".join("%s=%d" % kv for kv in s["closed_by"].items()),
        "unmatched clauses: %s" % ", ".join(s["unmatched_clauses"]),
    ]
    for t in rec["target_clauses"]:
        lines.append("  %s needs: %s" % (t["clause"], ", ".join(t["fields_needed"])))
    a = rec["absent_schema_keys"]
    lines.append("schema keys absent: %s" % ", ".join(
        "%s on %d/%d" % (k, a["absent_on_receipts"][k], s["receipts"]) for k in a["keys"]))
    lines.append("absent schema keys needed by the three clauses: %s" % (
        ", ".join(a["needed_by_target_clauses"]) or "(none)"))
    lines.append("")
    for r in rec["per_receipt"]:
        lines.append("%s: %s by %s  schema keys absent: %s" % (
            r["key"], r["outcome"], r["decided_by"], ", ".join(r["schema_keys_absent"])))
        for c in r["clauses"]:
            vals = ", ".join("%s=%s" % (f["field"], json.dumps(f["recorded_value"]))
                             if f["present"] else "%s=(absent)" % f["field"] for f in c["fields"])
            lines.append("  %s: %s  %s  decidable: %s  absence: %s  reason: %s" % (
                c["clause"], c["clause_value"], vals, c["decidable"], c["absence_gap"],
                c["non_match_reason"]))
    lines += [
        "",
        "clause-receipt pairs: %d  decidable: %d  false: %d  unknown: %d" % (
            s["target_clause_receipt_pairs"], s["pairs_decidable"], s["pairs_false"],
            s["pairs_unknown"]),
        "absence: schema gaps %d  recording gaps %d  no absence %d" % (
            s["schema_gaps"], s["recording_gaps"], s["pairs_without_absence"]),
        "verdict: %s" % rec["verdict"],
        "uncovered stages (%d):" % len(rec["uncovered_stages"]),
    ]
    for st in rec["uncovered_stages"]:
        lines.append("  %s: %s" % (st["stage"], st["why"]))
    for p in rec["problems"]:
        lines.append("  PROBLEM " + p)
    return "\n".join(lines) + "\n"


def verify_report(rec: dict[str, Any]) -> list[str]:
    problems = list(rec["problems"])
    s = rec["summary"]
    if (s["receipts"], s["closed"], s["held"], s["open"]) != (6, 6, 0, 0):
        problems.append("receipt counts differ from 6 closed of 6")
    if (s["target_clause_receipt_pairs"], s["pairs_decidable"], s["pairs_false"]) != (18, 18, 18):
        problems.append("target clause-receipt pairs are not 18/18 decidable and false")
    if s["schema_gaps"] or s["recording_gaps"]:
        problems.append("an absence gap is recorded")
    if rec["absent_schema_keys"]["needed_by_target_clauses"]:
        problems.append("an absent schema key is needed by a target clause")
    if not rec["uncovered_stages"]:
        problems.append("uncovered_stages is empty")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Recorded-receipt residual: fields needed by the three unmatched receipt "
                    "clauses, and whether any absence is a schema gap or a recording gap "
                    "(read-only)."
    )
    parser.add_argument("--receipts", default=None,
                        help="recorded receipts (default pack_side/receipts_v0_recorded.jsonl)")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    parser.add_argument("--verify", action="store_true",
                        help="also check the recorded counts, gaps, and uncovered stages")
    args = parser.parse_args(list(argv) if argv is not None else None)
    receipts = Path(args.receipts) if args.receipts else DEFAULT_RECEIPTS
    try:
        rec = build_report(receipts)
    except ReceiptResidualError as exc:
        print("recorded_receipt_residual: " + str(exc), file=sys.stderr)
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
