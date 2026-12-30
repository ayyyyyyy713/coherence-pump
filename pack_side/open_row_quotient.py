#!/usr/bin/env python3
"""Open-row quotient by prefix-only baseline charge on the 136 ledger (pack-side only).

Partition the rows left open by ledger_136_rules(100000). Open perturbed-suffix
rows whose fallback charge equals their recorded prefix-only charge are grouped
by that prefix baseline. Every other open row is a singleton named residual.

This is grouping by prefix-only baseline charge, not formula equivalence. Every row in the
partition stays open. Closed is never certified.

Scope
-----
* Pack-side utility. Python 3.10+. Standard library and pack-side readers.
  Reads files and writes nothing. No network.
* Does not import the kernel or the stepper. Does not change the ledger,
  receipts, the rule set, or the declared bound 100000.
* Schema remains mbcad.receipt.v0.

Run
---
python3 open_row_quotient.py [--ledger PATH] [--json] [--verify]
Exit 0 on success, 1 on a missing, malformed, or unexpected input or a failed
verification (no partial report when the input fails), 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

import prefix_baseline_attribution as pba
import residual_dual_specialize as rds
import residual_ledger as rl

FORMAT = "pack-side.open-row-quotient.v0"
HERE = Path(__file__).resolve().parent
BOUND = 100000

PREFIX_BASELINES = ("n20-ov0", "n30-ov0", "n40-ov0")
EXCESS_GROUPS = ("n30-ov4", "n40-ov4")
FAMILY_PERTURBATION = {
    "suffix/flip-literal": "flip",
    "suffix/drop-clause": "drop",
    "suffix/rename-to-fresh": "rename",
}
SUFFIX_RE = re.compile(r"^suffix-(flip|drop|rename)-(n\d+-ov\d)-(\d+)$")
RESIDUAL_NAMES = {
    "ov4_excess_charge_suffix": "ov4 excess-charge suffix rows",
    "random3sat/4.26": "random3sat/4.26",
    "mod3-tseitin/unbalanced": "mod3-tseitin/unbalanced",
}
LABEL = "grouping by prefix-only baseline charge, not formula equivalence"

EXPECTED = {
    "rows": 97,
    "closed": 41,
    "held": 0,
    "open": 56,
    "prefix_classes": 3,
    "prefix_class_rows": 18,
    "singleton_groups": 38,
    "groups": 41,
}

UNCOVERED_STAGES = (
    {"stage": "formula_equivalence",
     "why": "equal recorded charges do not show that two formulas are equivalent"},
    {"stage": "prefix_baseline_measurement",
     "why": "the prefix-only baseline charges are taken as recorded; no solver is rerun"},
    {"stage": "residual_structure",
     "why": "the remaining 38 open rows are named residual singletons and are not further grouped"},
    {"stage": "other_bounds",
     "why": "the partition is computed only for the declared bound 100000"},
    {"stage": "report_rendering",
     "why": "the text and JSON rendering of this record is not compared by this script"},
)


class QuotientError(ValueError):
    """Fail-closed error. No partial report."""


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode("ascii")).hexdigest()


def fail(message: str) -> Any:
    raise QuotientError(message + ". No partial report.")


def build_report(ledger: Path | None = None) -> dict[str, Any]:
    path = ledger if ledger is not None else rl.default_ledger_path()
    if rds.DEFAULT_CHARGE_BOUND != BOUND:
        fail("declared bound differs from 100000")
    try:
        rows = rl.load_ledger(path)
        rules = rds.ledger_136_rules(BOUND)
        run = rds.specialize_ledger(rows, rules)
        base = pba.baselines()
    except (rl.LedgerError, rds.SpecializeError, pba.AttributionError,
            OSError, UnicodeDecodeError, csv.Error) as exc:
        detail = str(exc).replace(str(path), path.name)
        fail("input cannot be read or classified: " + detail.rstrip("."))

    if not rows:
        fail("ledger has no rows")
    spec = run.specialized
    if spec.n_rows != len(rows):
        fail("specializer row count differs from ledger")

    states: dict[str, str] = {}
    for entry in spec.residual:
        if entry.key in states:
            fail("duplicate specializer state for " + entry.key)
        states[entry.key] = entry.state
    for key in spec.closed_keys:
        if key in states:
            fail("duplicate specializer state for " + key)
        states[key] = "closed"
    if set(states) != {r.instance for r in rows}:
        fail("specializer states do not match ledger rows")
    if any(s not in ("open", "closed", "held") for s in states.values()):
        fail("specializer returned an unknown state")

    collapsed: dict[str, list[Any]] = {g: [] for g in PREFIX_BASELINES}
    singletons: list[dict[str, Any]] = []
    open_rows = sorted((r for r in rows if states[r.instance] == "open"),
                       key=lambda r: r.instance)

    for row in open_rows:
        category = ""
        extra: dict[str, Any] = {}
        if row.family in FAMILY_PERTURBATION:
            m = SUFFIX_RE.fullmatch(row.instance)
            if m is None or m.group(1) != FAMILY_PERTURBATION[row.family]:
                fail("unexpected suffix instance " + row.instance)
            group = m.group(2)
            if group not in base:
                fail("no prefix-only baseline for " + row.instance)
            b = base[group]["fallback_charge"]
            diff = row.fallback_charge - b
            if diff == 0:
                if group not in collapsed:
                    fail("unexpected prefix-attributed row " + row.instance)
                collapsed[group].append(row)
                continue
            if diff < 0:
                fail("open row %s is below its prefix baseline" % row.instance)
            if group not in EXCESS_GROUPS:
                fail("unexpected excess-charge suffix row " + row.instance)
            category = "ov4_excess_charge_suffix"
            extra = {"prefix_group": group, "prefix_baseline_charge": b, "excess_charge": diff}
        elif row.family in ("random3sat/4.26", "mod3-tseitin/unbalanced"):
            category = row.family
        else:
            fail("open row %s has no named partition group" % row.instance)
        if row.oracle not in ("SAT", "UNSAT"):
            fail("open row %s has an unknown oracle verdict" % row.instance)
        singletons.append({
            "group_id": "singleton:" + row.instance,
            "kind": "singleton",
            "category": category,
            "recorded_charge": row.fallback_charge,
            "members": [row.instance],
            "family": row.family,
            "oracle": row.oracle,
            "state": "open",
            **extra,
        })

    classes: list[dict[str, Any]] = []
    for group in PREFIX_BASELINES:
        members = collapsed[group]
        if not members:
            fail("prefix baseline class %s has no open rows" % group)
        classes.append({
            "group_id": "prefix-only-" + group,
            "kind": "prefix_charge_class",
            "recorded_charge": base[group]["fallback_charge"],
            "members": [r.instance for r in members],
            "charge_sum": sum(r.fallback_charge for r in members),
            "oracle": dict(sorted(Counter(r.oracle for r in members).items())),
            "state": "open",
        })
    groups = classes + singletons

    assigned = [m for g in groups for m in g["members"]]
    open_ids = [r.instance for r in open_rows]
    if len(assigned) != len(set(assigned)) or sorted(assigned) != open_ids:
        fail("groups are not a partition of the open rows")

    residual: list[dict[str, Any]] = []
    for category, name in RESIDUAL_NAMES.items():
        members = [g for g in singletons if g["category"] == category]
        verdicts = Counter(g["oracle"] for g in members)
        residual.append({
            "category": category,
            "name": name,
            "rows": len(members),
            "oracle": {"SAT": verdicts.get("SAT", 0), "UNSAT": verdicts.get("UNSAT", 0)},
            "charge_sum": sum(g["recorded_charge"] for g in members),
            "members": [g["members"][0] for g in members],
        })

    charges = {r.instance: r.fallback_charge for r in open_rows}
    open_sum = sum(charges.values())
    grouped_sum = sum(charges[m] for g in groups for m in g["members"])
    if open_sum != grouped_sum:
        fail("grouped charge sum differs from open charge sum")
    if len(open_rows) != spec.n_open:
        fail("open-row list differs from the specializer open count")

    residual_input = [
        {k: getattr(r, k) for k in rl.RESIDUAL_COLUMNS}
        for r in sorted(rows, key=lambda r: r.instance)
    ]
    counts = {
        "rows": spec.n_rows,
        "closed": spec.n_closed,
        "held": spec.n_held,
        "open": spec.n_open,
        "prefix_classes": len(classes),
        "prefix_class_rows": sum(len(c["members"]) for c in classes),
        "singleton_groups": len(singletons),
        "groups": len(groups),
    }
    rec: dict[str, Any] = {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "label": LABEL,
        "formula_equivalence_claimed": False,
        "declared_bound": BOUND,
        "rules_sha256": run.specializer.rules_sha256,
        "residual_input_sha256": digest(residual_input),
        "counts": counts,
        "open_charge_sum": open_sum,
        "groups": groups,
        "named_residual": {
            "rows": len(singletons),
            "parts": residual,
        },
        "all_partition_rows_open": all(g["state"] == "open" for g in groups),
        "verdict": (
            "open rows partitioned by prefix-only baseline charge; this is " + LABEL
            + "; every row in the partition stays open; closed is never certified"
        ),
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
    }
    rec["partition_sha256"] = digest({
        "groups": groups,
        "named_residual": rec["named_residual"],
        "counts": counts,
    })
    return rec


EXPECTED_RESIDUAL = {
    "ov4_excess_charge_suffix": 12,
    "random3sat/4.26": 22,
    "mod3-tseitin/unbalanced": 4,
}


def verification_problems(rec: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    counts = rec.get("counts", {})
    for key, value in EXPECTED.items():
        if counts.get(key) != value:
            problems.append("%s: got %r, expected %r" % (key, counts.get(key), value))
    if rec.get("declared_bound") != BOUND:
        problems.append("declared bound is not 100000")
    if rec.get("label") != LABEL or rec.get("formula_equivalence_claimed") is not False:
        problems.append("grouping label differs")
    groups = rec.get("groups", [])
    classes = [g for g in groups if g.get("kind") == "prefix_charge_class"]
    if [g.get("group_id") for g in classes] != ["prefix-only-" + g for g in PREFIX_BASELINES]:
        problems.append("prefix baseline classes differ")
    for c in classes:
        if len(c.get("members", [])) != 6:
            problems.append("%s: expected 6 rows" % c.get("group_id"))
    parts = rec.get("named_residual", {}).get("parts", [])
    got = {p.get("category"): p.get("rows") for p in parts}
    if got != EXPECTED_RESIDUAL:
        problems.append("named residual differs: %r" % (got,))
    random = next((p for p in parts if p.get("category") == "random3sat/4.26"), {})
    if random.get("oracle") != {"SAT": 10, "UNSAT": 12}:
        problems.append("random3sat/4.26 oracle verdicts differ")
    if not groups or any(g.get("state") != "open" for g in groups):
        problems.append("a partition group is not open")
    if not rec.get("uncovered_stages"):
        problems.append("uncovered_stages is empty")
    return problems


def format_report(rec: dict[str, Any]) -> str:
    c = rec["counts"]
    lines = [
        "open_row_quotient (%s)" % FORMAT,
        "rows: %d  closed: %d  held: %d  open: %d" % (
            c["rows"], c["closed"], c["held"], c["open"]),
        "declared bound: %d" % rec["declared_bound"],
        "prefix charge classes: %d  rows in prefix charge classes: %d  singleton groups: %d  groups: %d" % (
            c["prefix_classes"], c["prefix_class_rows"], c["singleton_groups"], c["groups"]),
        "label: " + rec["label"],
    ]
    for g in rec["groups"]:
        if g["kind"] == "prefix_charge_class":
            lines.append("  %s  recorded charge: %d  open rows: %d" % (
                g["group_id"], g["recorded_charge"], len(g["members"])))
    lines.append("named residual rows: %d" % rec["named_residual"]["rows"])
    for p in rec["named_residual"]["parts"]:
        lines.append("  %s: %d  SAT: %d  UNSAT: %d" % (
            p["name"], p["rows"], p["oracle"]["SAT"], p["oracle"]["UNSAT"]))
    lines += [
        "open charge sum: %d" % rec["open_charge_sum"],
        "partition sha256: " + rec["partition_sha256"],
        "verdict: " + rec["verdict"],
        "uncovered stages (%d):" % len(rec["uncovered_stages"]),
    ]
    for s in rec["uncovered_stages"]:
        lines.append("  %s: %s" % (s["stage"], s["why"]))
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Partition the open rows of the 136 ledger by prefix-only baseline charge (read-only).")
    parser.add_argument("--ledger", default=None, help="ledger CSV (default harness/136/ledger.csv)")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    parser.add_argument("--verify", action="store_true",
                        help="exit 1 unless the recorded partition matches the expected partition")
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        rec = build_report(Path(args.ledger) if args.ledger else None)
        problems = verification_problems(rec) if args.verify else []
        if problems:
            fail("verification failed: " + "; ".join(problems))
    except QuotientError as exc:
        print("open_row_quotient: " + str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rec, indent=2, sort_keys=True))
    else:
        sys.stdout.write(format_report(rec))
        if args.verify:
            print("verify: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
