#!/usr/bin/env python3
"""Open-row residual structure on the 136 ledger (pack-side only).

Read-only report. It takes the rows that the declared ledger rule set
`ledger_136_rules(100000)` of `residual_dual_specialize.py` leaves open
(56 of 97 on `harness/136/ledger.csv`) and describes their structure by
recorded fields, without closing any row and without changing the rule set
or its declared bound:

* partition by family: row count, fallback-charge min, median, max and sum,
  the charge as a multiple of the declared bound (min and max), and the
  recorded path, status, oracle, agreement and detector values;
* clause reachability: for every open row, the value of every clause of the
  rule set on that row, with the unmatched and shadowed clauses of the
  specializer's own residual named, so the empty residual program of each
  open row is accounted for clause by clause;
* partition by reachability signature: open rows grouped by the tuple of
  clause values, and the recorded fields that are the same on every open
  row of a signature.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files and
  writes nothing. No network. Does not import the kernel or the stepper.
* The rule set and the bound are declared parameters, not findings.
  "open" means the declared rule set does not settle the row. Closed is
  never certified. Schema remains mbcad.receipt.v0.

Run
---
python3 open_row_residual_structure.py [--ledger PATH] [--json]
Exit 0 when the report is produced, 1 on a malformed or unexpected ledger
or rule-set result (fail closed, no partial report), 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
from typing import Any, Sequence

import residual_dual_specialize as rds
import residual_ledger as rl

FORMAT = "pack-side.open-row-residual-structure.v0"
HERE = Path(__file__).resolve().parent
BOUND = rds.DEFAULT_CHARGE_BOUND
DETECTORS = ("det_binary", "det_local", "det_pair", "det_affine", "det_resolution")


class OpenRowError(ValueError):
    """Fail-closed input or consistency error. No partial report."""


def _median(values: Sequence[int]) -> int | float:
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        raise OpenRowError("median of no values. No partial report.")
    if n % 2:
        return ordered[n // 2]
    total = ordered[n // 2 - 1] + ordered[n // 2]
    return total // 2 if total % 2 == 0 else total / 2


def _ratio(charge: int, bound: int) -> str:
    frac = Fraction(charge, bound)
    return "%d/%d" % (frac.numerator, frac.denominator)


def _counts(values: Sequence[Any]) -> dict[str, int]:
    c = Counter(str(v) for v in values)
    return {k: c[k] for k in sorted(c)}


def _clause_values(rules: Sequence[Any], record: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for clause in rules:
        v = clause.evaluate(record, frozenset())
        out[clause.name] = "unknown" if v is None else ("true" if v else "false")
    return out


def build_report(ledger: Path) -> dict[str, Any]:
    try:
        rows = rl.load_ledger(ledger)
    except (rl.LedgerError, OSError, UnicodeDecodeError) as exc:
        msg = str(exc).rstrip(".")
        if "No partial" not in msg:
            msg += ". No partial report."
        raise OpenRowError("ledger cannot be read: " + msg)
    if not rows:
        raise OpenRowError("ledger has no rows. No partial report.")
    rules = rds.ledger_136_rules(BOUND)
    try:
        run = rds.specialize_ledger(rows, rules)
    except rds.SpecializeError as exc:
        raise OpenRowError("specialization failed: %s. No partial report." % exc)
    spec = run.specialized
    if spec.n_rows != len(rows):
        raise OpenRowError("specializer row count differs from ledger. No partial report.")
    open_entries = {e.key: e for e in spec.residual if e.state == "open"}
    by_key = {r.instance: r for r in rows}
    missing = sorted(set(open_entries) - set(by_key))
    if missing:
        raise OpenRowError("open rows not in ledger: %s. No partial report." % missing)

    shadowed = tuple(run.specializer.shadowed)
    unmatched = tuple(run.specializer.unmatched)
    clause_names = [c.name for c in rules]

    open_rows: list[dict[str, Any]] = []
    for key in sorted(open_entries):
        row = by_key[key]
        entry = open_entries[key]
        record = {k: v for k, v in asdict(row).items() if k != "solver_ms"}
        values = _clause_values(rules, record)
        open_rows.append({
            "instance": key,
            "family": row.family,
            "path": row.path,
            "fallback_charge": row.fallback_charge,
            "charge_over_bound": _ratio(row.fallback_charge, BOUND),
            "oracle": row.oracle,
            "agree": row.agree,
            "status": row.status,
            "detectors": {d: getattr(row, d) for d in DETECTORS},
            "residual_program": {"pending": list(entry.pending), "then": entry.then},
            "clause_values": values,
            "reachability_signature": [values[n] for n in clause_names],
        })

    families: list[dict[str, Any]] = []
    for fam in sorted({r["family"] for r in open_rows}):
        members = [r for r in open_rows if r["family"] == fam]
        charges = [r["fallback_charge"] for r in members]
        families.append({
            "family": fam,
            "open_rows": len(members),
            "charge_min": min(charges),
            "charge_median": _median(charges),
            "charge_max": max(charges),
            "charge_sum": sum(charges),
            "charge_over_bound_min": _ratio(min(charges), BOUND),
            "charge_over_bound_max": _ratio(max(charges), BOUND),
            "path": _counts([r["path"] for r in members]),
            "status": _counts([r["status"] for r in members]),
            "oracle": _counts([r["oracle"] for r in members]),
            "agree": _counts([r["agree"] for r in members]),
            "detector_hits": {d: sum(r["detectors"][d] for r in members) for d in DETECTORS},
            "instances": [r["instance"] for r in members],
        })

    clause_reach: list[dict[str, Any]] = []
    for name in clause_names:
        vals = Counter(r["clause_values"][name] for r in open_rows)
        if name in shadowed:
            kind = "shadowed"
        elif name in unmatched:
            kind = "unmatched"
        else:
            kind = "decides-other-rows"
        clause_reach.append({
            "clause": name,
            "specializer_residual": kind,
            "on_open_rows": {k: vals[k] for k in sorted(vals)},
        })

    signatures: list[dict[str, Any]] = []
    sig_keys = sorted({tuple(r["reachability_signature"]) for r in open_rows})
    for sig in sig_keys:
        members = [r for r in open_rows if tuple(r["reachability_signature"]) == sig]
        shared: dict[str, Any] = {}
        for field in ("path", "status", "agree"):
            vals = sorted({str(r[field]) for r in members})
            if len(vals) == 1:
                shared[field] = vals[0]
        det_same = all(r["detectors"][d] == 0 for r in members for d in DETECTORS)
        if det_same:
            shared["detectors"] = "all zero"
        charges = [r["fallback_charge"] for r in members]
        signatures.append({
            "signature": dict(zip(clause_names, sig)),
            "open_rows": len(members),
            "families": _counts([r["family"] for r in members]),
            "fields_same_on_every_row": shared,
            "charge_min": min(charges),
            "charge_max": max(charges),
            "charge_above_bound_on_every_row": all(c > BOUND for c in charges),
            "empty_residual_program_on_every_row": all(
                r["residual_program"] == {"pending": [], "then": None} for r in members
            ),
        })

    n_open = len(open_rows)
    problems: list[str] = []
    if sum(f["open_rows"] for f in families) != n_open:
        problems.append("family counts do not add up to the open rows")
    if sum(s["open_rows"] for s in signatures) != n_open:
        problems.append("signature counts do not add up to the open rows")
    if spec.n_closed + spec.n_held + spec.n_open != spec.n_rows:
        problems.append("closed, held and open do not add up to the rows")
    if n_open != spec.n_open:
        problems.append("open-row list differs from the specializer open count")

    return {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": not problems,
        "problems": problems,
        "source": "harness/136/ledger.csv" if ledger.resolve() == rl.default_ledger_path().resolve()
        else ledger.name,
        "declared_bound": BOUND,
        "rules_sha256": run.specializer.rules_sha256,
        "rows": spec.n_rows,
        "closed": spec.n_closed,
        "held": spec.n_held,
        "open": spec.n_open,
        "open_charge_sum": sum(r["fallback_charge"] for r in open_rows),
        "specializer_residual": {"shadowed": list(shadowed), "unmatched": list(unmatched)},
        "families": families,
        "clause_reachability": clause_reach,
        "reachability_signatures": signatures,
        "open_rows": open_rows,
    }


def _fmt_num(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def format_report(rec: dict[str, Any]) -> str:
    lines = [
        "open_row_residual_structure (%s; format label only, not a schema; schema remains "
        "mbcad.receipt.v0; closed is never certified)" % rec["format"],
        "ok: %s" % rec["ok"],
        "source: %s" % rec["source"],
        "declared bound: %d" % rec["declared_bound"],
        "rows: %d  closed: %d  held: %d  open: %d" % (
            rec["rows"], rec["closed"], rec["held"], rec["open"]),
        "open charge sum: %d" % rec["open_charge_sum"],
        "",
        "open rows by family:",
        "  family  open  charge_min  charge_median  charge_max  charge_sum  min/bound  max/bound  "
        "oracle  detectors",
    ]
    for f in rec["families"]:
        det = sum(f["detector_hits"].values())
        lines.append("  %s  %d  %d  %s  %d  %d  %s  %s  %s  %s" % (
            f["family"], f["open_rows"], f["charge_min"], _fmt_num(f["charge_median"]),
            f["charge_max"], f["charge_sum"], f["charge_over_bound_min"],
            f["charge_over_bound_max"],
            ", ".join("%s %d" % kv for kv in f["oracle"].items()),
            "none" if det == 0 else str(det),
        ))
    lines += ["", "clause reachability on the open rows:"]
    for c in rec["clause_reachability"]:
        lines.append("  %s  (%s)  %s" % (
            c["clause"], c["specializer_residual"],
            ", ".join("%s %d" % kv for kv in c["on_open_rows"].items())))
    lines += ["", "open rows by reachability signature:"]
    for s in rec["reachability_signatures"]:
        lines.append("  open %d  families: %s" % (
            s["open_rows"], ", ".join("%s %d" % kv for kv in s["families"].items())))
        lines.append("  signature: %s" % ", ".join(
            "%s=%s" % kv for kv in s["signature"].items()))
        lines.append("  same on every row: %s" % ", ".join(
            "%s=%s" % kv for kv in s["fields_same_on_every_row"].items()))
        lines.append("  charge %d..%d  above bound on every row: %s  empty residual program on "
                     "every row: %s" % (
                         s["charge_min"], s["charge_max"], s["charge_above_bound_on_every_row"],
                         s["empty_residual_program_on_every_row"]))
    for p in rec["problems"]:
        lines.append("  PROBLEM " + p)
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Describe the structure of the open rows of the 136 ledger (read-only)."
    )
    parser.add_argument("--ledger", default=None, help="ledger CSV (default harness/136/ledger.csv)")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    args = parser.parse_args(list(argv) if argv is not None else None)
    ledger = Path(args.ledger) if args.ledger else rl.default_ledger_path()
    try:
        rec = build_report(ledger)
    except OpenRowError as exc:
        print("open_row_residual_structure: " + str(exc), file=sys.stderr)
        return 1
    if args.json:
        json.dump(rec, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_report(rec))
    return 0 if rec["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
