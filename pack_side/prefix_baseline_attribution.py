#!/usr/bin/env python3
"""Prefix-baseline attribution of the open suffix rows on the 136 ledger (pack-side only).

Read-only report. Of the 56 rows that the declared ledger rule set
"ledger_136_rules(100000)" of residual_dual_specialize.py leaves open on
harness/136/ledger.csv, 30 are perturbed-suffix rows (families
suffix/flip-literal, suffix/drop-clause, suffix/rename-to-fresh). This report
sets each of the 36 perturbed-suffix rows beside the recorded fallback charge
of its prefix alone (the six prefix-only baseline runs recorded on
2026-12-08 at zizorobotics/pvsnp commit 070b971, embedded below) and splits
the 30 open suffix rows by where their open charge comes from:

* prefix_attributed: open, and the row charge equals the prefix-only charge;
* prefix_plus_suffix_excess: open, and the row charge is above the
  prefix-only charge;
* closed: the declared rule set closes the row.

For every perturbed-suffix row it reports prefix_baseline_charge, row_charge,
diff = row_charge - prefix_baseline_charge, ratio = row_charge /
prefix_baseline_charge (as a reduced fraction), open_or_closed, and the
attribution bucket.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files and
  writes nothing. No network. Does not import the kernel or the stepper.
* The baseline numbers are taken as recorded; no solver was rerun. The rule
  set and the bound are declared parameters, not findings. "open" means the
  declared rule set does not settle the row. Closed is never certified.
  The report closes no row and changes neither the rule set nor the bound.
  Schema remains mbcad.receipt.v0.

Run
---
python3 prefix_baseline_attribution.py [--ledger PATH] [--json]
Exit 0 when the report is produced, 1 on a malformed or unexpected ledger,
baseline, or rule-set result (fail closed, no partial report), 2 on bad
arguments.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Sequence

import residual_dual_specialize as rds
import residual_ledger as rl

FORMAT = "pack-side.prefix-baseline-attribution.v0"
HERE = Path(__file__).resolve().parent
BOUND = rds.DEFAULT_CHARGE_BOUND

# Recorded prefix-only baseline runs, 2026-12-08, zizorobotics/pvsnp @ 070b971.
# Fields as recorded: name, clauses, oracle, solver, fallback_charge.
PREFIX_ONLY_RECORDED: tuple[tuple[str, int, str, str, int], ...] = (
    ("prefix-only-n20-ov0", 85, "UNSAT", "UNSAT", 167659),
    ("prefix-only-n20-ov4", 85, "UNSAT", "UNSAT", 54033),
    ("prefix-only-n30-ov0", 128, "SAT", "SAT", 156292),
    ("prefix-only-n30-ov4", 128, "UNSAT", "UNSAT", 669141),
    ("prefix-only-n40-ov0", 170, "SAT", "SAT", 441800),
    ("prefix-only-n40-ov4", 170, "UNSAT", "UNSAT", 2771003),
)
BASELINE_PROVENANCE = {
    "recorded": "2026-12-08",
    "solver_source": "zizorobotics/pvsnp @ 070b971",
    "record": "prefix-only-2026-12-08-070b971.txt",
    "taken_as": "taken as recorded; no solver was rerun",
}

PERTURBED_FAMILIES = ("suffix/flip-literal", "suffix/drop-clause", "suffix/rename-to-fresh")
INSTANCE_RE = re.compile(r"^suffix-(flip|drop|rename)-(n\d+-ov\d)-(\d+)$")
BUCKETS = ("prefix_attributed", "prefix_plus_suffix_excess", "closed")


class AttributionError(ValueError):
    """Fail-closed input or consistency error. No partial report."""


def _ratio(num: int, den: int) -> str:
    if den <= 0:
        raise AttributionError("prefix baseline charge is not positive. No partial report.")
    frac = Fraction(num, den)
    return "%d/%d" % (frac.numerator, frac.denominator)


def baselines() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, clauses, oracle, solver, charge in PREFIX_ONLY_RECORDED:
        group = name.replace("prefix-only-", "", 1)
        if group in out:
            raise AttributionError("duplicate baseline %s. No partial report." % group)
        out[group] = {"name": name, "group": group, "clauses": clauses, "oracle": oracle,
                      "solver": solver, "fallback_charge": charge}
    if len(out) != 6:
        raise AttributionError("expected six prefix-only baselines. No partial report.")
    return out


def build_report(ledger: Path) -> dict[str, Any]:
    try:
        rows = rl.load_ledger(ledger)
    except (rl.LedgerError, OSError, UnicodeDecodeError) as exc:
        msg = str(exc).rstrip(".")
        if "No partial" not in msg:
            msg += ". No partial report."
        raise AttributionError("ledger cannot be read: " + msg)
    if not rows:
        raise AttributionError("ledger has no rows. No partial report.")
    rules = rds.ledger_136_rules(BOUND)
    try:
        run = rds.specialize_ledger(rows, rules)
    except rds.SpecializeError as exc:
        raise AttributionError("specialization failed: %s. No partial report." % exc)
    spec = run.specialized
    if spec.n_rows != len(rows):
        raise AttributionError("specializer row count differs from ledger. No partial report.")
    state = {e.key: e.state for e in spec.residual}
    for key in spec.closed_keys:
        state[key] = "closed"
    base = baselines()

    suffix_rows: list[dict[str, Any]] = []
    for row in rows:
        if row.family not in PERTURBED_FAMILIES:
            continue
        m = INSTANCE_RE.match(row.instance)
        if not m:
            raise AttributionError("unexpected suffix instance name %s. No partial report."
                                   % row.instance)
        group = m.group(2)
        if group not in base:
            raise AttributionError("no prefix-only baseline for %s. No partial report." % group)
        if row.instance not in state:
            raise AttributionError("row %s has no specializer state. No partial report."
                                   % row.instance)
        b = base[group]["fallback_charge"]
        c = row.fallback_charge
        diff = c - b
        is_open = state[row.instance] == "open"
        if not is_open:
            bucket = "closed"
        elif diff == 0:
            bucket = "prefix_attributed"
        elif diff > 0:
            bucket = "prefix_plus_suffix_excess"
        else:
            raise AttributionError("open row %s is below its prefix baseline. No partial report."
                                   % row.instance)
        suffix_rows.append({
            "instance": row.instance,
            "family": row.family,
            "group": group,
            "perturbation": m.group(1),
            "prefix_baseline_charge": b,
            "row_charge": c,
            "diff": diff,
            "ratio": _ratio(c, b),
            "open_or_closed": "open" if is_open else "closed",
            "attribution": bucket,
        })

    open_suffix = [r for r in suffix_rows if r["open_or_closed"] == "open"]
    open_all = sorted(k for k, s in state.items() if s == "open")
    counts = {b: sum(1 for r in suffix_rows if r["attribution"] == b) for b in BUCKETS}

    groups: list[dict[str, Any]] = []
    for group in base:
        members = [r for r in suffix_rows if r["group"] == group]
        excess = [r for r in members if r["attribution"] == "prefix_plus_suffix_excess"]
        ratios = sorted({Fraction(r["row_charge"], r["prefix_baseline_charge"]) for r in members})
        groups.append({
            "group": group,
            "prefix_baseline_charge": base[group]["fallback_charge"],
            "rows": len(members),
            "open": sum(1 for r in members if r["open_or_closed"] == "open"),
            "closed": sum(1 for r in members if r["open_or_closed"] == "closed"),
            "prefix_attributed": sum(1 for r in members if r["attribution"] == "prefix_attributed"),
            "prefix_plus_suffix_excess": len(excess),
            "diff_min": min((r["diff"] for r in members), default=None),
            "diff_max": max((r["diff"] for r in members), default=None),
            "ratio_min": _ratio(ratios[0].numerator, ratios[0].denominator) if ratios else None,
            "ratio_max": _ratio(ratios[-1].numerator, ratios[-1].denominator) if ratios else None,
            "row_charges_identical_across_perturbations": len({r["row_charge"] for r in members}) == 1,
        })

    excess_rows = [r for r in suffix_rows if r["attribution"] == "prefix_plus_suffix_excess"]
    excess_sorted = sorted(excess_rows, key=lambda r: Fraction(r["row_charge"],
                                                                r["prefix_baseline_charge"]))

    problems: list[str] = []
    if sum(counts.values()) != len(suffix_rows):
        problems.append("bucket counts do not add up to the perturbed-suffix rows")
    if counts["prefix_attributed"] + counts["prefix_plus_suffix_excess"] != len(open_suffix):
        problems.append("open buckets do not add up to the open suffix rows")
    if not set(r["instance"] for r in open_suffix) <= set(open_all):
        problems.append("open suffix rows are not among the open rows")
    if spec.n_closed + spec.n_held + spec.n_open != spec.n_rows:
        problems.append("closed, held and open do not add up to the rows")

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
        "baseline_provenance": dict(BASELINE_PROVENANCE),
        "prefix_baselines": [base[g] for g in base],
        "perturbed_suffix_rows": len(suffix_rows),
        "open_suffix_rows": len(open_suffix),
        "closed_suffix_rows": len(suffix_rows) - len(open_suffix),
        "attribution_counts": counts,
        "open_suffix_instances_match_open_rows": sorted(
            r["instance"] for r in open_suffix) == sorted(
            k for k in open_all if k.startswith("suffix-") and INSTANCE_RE.match(k)),
        "suffix_row_charge_sum": sum(r["row_charge"] for r in suffix_rows),
        "suffix_baseline_charge_sum": sum(r["prefix_baseline_charge"] for r in suffix_rows),
        "excess_sum": sum(r["diff"] for r in excess_rows),
        "excess_ratio_min": excess_sorted[0]["ratio"] if excess_sorted else None,
        "excess_ratio_max": excess_sorted[-1]["ratio"] if excess_sorted else None,
        "groups": groups,
        "suffix_rows": suffix_rows,
    }


def format_report(rec: dict[str, Any]) -> str:
    lines = [
        "prefix_baseline_attribution (%s; format label only, not a schema; schema remains "
        "mbcad.receipt.v0; closed is never certified)" % rec["format"],
        "ok: %s" % rec["ok"],
        "source: %s" % rec["source"],
        "declared bound: %d" % rec["declared_bound"],
        "rows: %d  closed: %d  held: %d  open: %d" % (
            rec["rows"], rec["closed"], rec["held"], rec["open"]),
        "baseline: %s, %s; %s" % (rec["baseline_provenance"]["recorded"],
                                  rec["baseline_provenance"]["solver_source"],
                                  rec["baseline_provenance"]["taken_as"]),
        "",
        "prefix-only baselines:",
        "  name  clauses  oracle  solver  fallback_charge",
    ]
    for b in rec["prefix_baselines"]:
        lines.append("  %s  %d  %s  %s  %d" % (b["name"], b["clauses"], b["oracle"], b["solver"],
                                              b["fallback_charge"]))
    c = rec["attribution_counts"]
    lines += [
        "",
        "perturbed suffix rows: %d  open: %d  closed: %d" % (
            rec["perturbed_suffix_rows"], rec["open_suffix_rows"], rec["closed_suffix_rows"]),
        "attribution: prefix_attributed %d  prefix_plus_suffix_excess %d  closed %d" % (
            c["prefix_attributed"], c["prefix_plus_suffix_excess"], c["closed"]),
        "excess ratio range: %s .. %s" % (rec["excess_ratio_min"], rec["excess_ratio_max"]),
        "",
        "by prefix group:",
        "  group  baseline  rows  open  closed  prefix_attributed  prefix_plus_suffix_excess  "
        "diff_min  diff_max  identical_across_perturbations",
    ]
    for g in rec["groups"]:
        lines.append("  %s  %d  %d  %d  %d  %d  %d  %s  %s  %s" % (
            g["group"], g["prefix_baseline_charge"], g["rows"], g["open"], g["closed"],
            g["prefix_attributed"], g["prefix_plus_suffix_excess"], g["diff_min"], g["diff_max"],
            g["row_charges_identical_across_perturbations"]))
    lines += [
        "",
        "perturbed suffix rows:",
        "  instance  group  prefix_baseline_charge  row_charge  diff  ratio  open_or_closed  "
        "attribution",
    ]
    for r in rec["suffix_rows"]:
        lines.append("  %s  %s  %d  %d  %d  %s  %s  %s" % (
            r["instance"], r["group"], r["prefix_baseline_charge"], r["row_charge"], r["diff"],
            r["ratio"], r["open_or_closed"], r["attribution"]))
    for p in rec["problems"]:
        lines.append("  PROBLEM " + p)
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Attribute the open suffix rows of the 136 ledger to the recorded "
                    "prefix-only baselines (read-only)."
    )
    parser.add_argument("--ledger", default=None, help="ledger CSV (default harness/136/ledger.csv)")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    args = parser.parse_args(list(argv) if argv is not None else None)
    ledger = Path(args.ledger) if args.ledger else rl.default_ledger_path()
    try:
        rec = build_report(ledger)
    except AttributionError as exc:
        print("prefix_baseline_attribution: " + str(exc), file=sys.stderr)
        return 1
    if args.json:
        json.dump(rec, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_report(rec))
    return 0 if rec["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
