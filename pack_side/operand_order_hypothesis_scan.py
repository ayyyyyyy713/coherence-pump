#!/usr/bin/env python3
"""Operand-order / unstated-hypothesis scan of pack-side residual records (pack-side only).

Read-only scan. Each pack-side residual record is listed with the declared
parameters it depends on: the fallback-charge bound, the dynamic columns,
the rule order, the recorded prefix baselines, and the step limit. For the
parameters that can be varied, the scan recomputes the record under probe
values and reports whether the partition changes, so a hidden dependency is
visible next to the record.

Rule order is the operand-order analogue here: the clauses are tried in a
declared order, and first match decides. The scan tries every permutation of
each rule set and separates two questions: whether the set of closed rows
changes, and whether the clause credited with closing a row changes.

Beside the verdict, uncovered_stages names every stage this scan does not
cover.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files and
  writes nothing. No network. Does not import the kernel or the stepper.
* The probe values are scan inputs, not new declared parameters. The
  declared bound stays 100000. The scan closes no open row, changes neither
  the rule set nor the bound, modifies no receipt, and reruns no solver.
  Closed is never certified. Schema remains mbcad.receipt.v0.

Run
---
python3 operand_order_hypothesis_scan.py [--ledger PATH] [--receipts PATH] [--json] [--verify]
Exit 0 when the record is produced (and, with --verify, when every check
passes), 1 on a malformed input or a failed --verify check (fail closed, no
partial record), 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

FORMAT = "pack-side.operand-order-hypothesis-scan.v0"
HERE = Path(__file__).resolve().parent
DEFAULT_LEDGER = HERE.parent / "harness" / "136" / "ledger.csv"
DEFAULT_RECEIPTS = HERE / "receipts_v0_recorded.jsonl"
DECLARED_BOUND = 100000
BOUND_PROBES = (50000, 100000, 200000, 1000000)
SOFT_LOAD = 0.15

LEDGER_HEADER = (
    "instance", "family", "vars", "clauses", "oracle", "solver", "agree", "path",
    "fallback_charge", "det_binary", "det_local", "det_pair", "det_affine",
    "det_resolution", "solver_ms", "status",
)
LEDGER_INTS = ("vars", "clauses", "agree", "fallback_charge", "det_binary", "det_local",
               "det_pair", "det_affine", "det_resolution", "solver_ms")
LEDGER_DYNAMIC_PROBES = ("agree", "status", "path", "fallback_charge", "det_resolution",
                         "det_binary", "det_local", "family")
RECEIPT_DYNAMIC_PROBES = ("thesis", "SINK", "success", "pump_live", "load_final", "R_event_gate")

SCHEMA_KEYS = frozenset({
    "schema", "file", "thesis", "y_shape", "FACE_BUNDLE", "PAIR", "SINK",
    "R_event", "R_event_gate", "ness", "seed", "holonomy_mean", "holonomy_rms",
    "coupling", "theta_dot", "load_final", "load_floor", "contain_E_end",
    "final_global_E", "final_ema", "gate_frac_on", "y0_mean", "nfev", "success",
    "pump_live", "Qstar", "center",
})
REQUIRED_KEYS = frozenset({"thesis", "y_shape", "SINK", "R_event"})

BASELINES = {
    "n20-ov0": 167659,
    "n20-ov4": 54033,
    "n30-ov0": 156292,
    "n30-ov4": 669141,
    "n40-ov0": 441800,
    "n40-ov4": 2771003,
}

UNCOVERED_STAGES: tuple[dict[str, str], ...] = (
    {"stage": "ledger_csv_reading",
     "why": "the ledger CSV is read before any record is recomputed"},
    {"stage": "receipt_file_reading",
     "why": "the recorded receipts are read as JSON lines before any record is recomputed"},
    {"stage": "rule_table_parsing",
     "why": "both rule sets are restated here as declared tables"},
    {"stage": "probe_selection",
     "why": "only the listed bound, dynamic-column, and rule-order probes are tried"},
    {"stage": "orbit_step_limit_record",
     "why": "the step-limit parameter of residual_dual_order.py is listed but not probed here"},
    {"stage": "python_runtime_and_stdlib",
     "why": "the evaluation runs on the Python interpreter and standard library"},
    {"stage": "report_rendering",
     "why": "the text and JSON rendering of this record is not compared"},
    {"stage": "upstream_solver_execution",
     "why": "the solver that produced the ledger rows is not rerun or checked here"},
)


class ScanError(ValueError):
    """Fail-closed input error. No partial record."""


def ledger_rules(bound: int) -> tuple[tuple[str, tuple[tuple[str, str, Any], ...], str], ...]:
    return (
        ("hold-oracle-disagreement", (("agree", "!=", 1),), "hold"),
        ("hold-status-not-ok", (("status", "!=", "ok"),), "hold"),
        ("close-pre-branch-exit",
         (("path", "==", "polynomial/pre-branch"), ("fallback_charge", "==", 0)), "close"),
        ("close-resolution-detector", (("det_resolution", ">=", 1),), "close"),
        ("close-binary-detector", (("det_binary", ">=", 1),), "close"),
        ("close-local-detector", (("det_local", ">=", 1),), "close"),
        ("close-charge-within-bound",
         (("path", "==", "exponential-fallback"), ("fallback_charge", "<=", bound)), "close"),
    )


RECEIPT_RULES: tuple[tuple[str, tuple[tuple[str, str, Any], ...], str], ...] = (
    ("hold-run-not-successful", (("success", "==", False),), "hold"),
    ("close-deferred-holonomy-withheld",
     (("thesis", "==", "DEFERRED"), ("SINK", "==", ["holonomy"])), "close"),
    ("close-live-empty-sink", (("thesis", "==", "LIVE"), ("SINK", "==", [])), "close"),
    ("close-native-event-record", (("R_event_gate", "==", "NATIVE"),), "close"),
    ("close-pump-live", (("pump_live", "==", True),), "close"),
    ("hold-load-above-soft-threshold", (("load_final", ">", SOFT_LOAD),), "hold"),
)


def read_ledger(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ScanError("ledger not found: %s. No partial record." % path.name)
    except UnicodeDecodeError:
        raise ScanError("ledger is not UTF-8. No partial record.")
    rows = list(csv.reader(text.splitlines()))
    if not rows or tuple(rows[0]) != LEDGER_HEADER:
        raise ScanError("ledger header is not the expected 136-ledger header. No partial record.")
    out = []
    seen = set()
    for n, raw in enumerate(rows[1:], start=2):
        if len(raw) != len(LEDGER_HEADER):
            raise ScanError("ledger line %d has %d fields. No partial record." % (n, len(raw)))
        row: dict[str, Any] = dict(zip(LEDGER_HEADER, raw))
        for col in LEDGER_INTS:
            try:
                row[col] = int(row[col])
            except ValueError:
                raise ScanError("ledger line %d: %s is not an integer. No partial record." % (n, col))
        if row["instance"] in seen:
            raise ScanError("duplicate instance %r. No partial record." % row["instance"])
        seen.add(row["instance"])
        out.append(row)
    if not out:
        raise ScanError("ledger has no rows. No partial record.")
    return out


def read_receipts(path: Path) -> list[tuple[str, dict[str, Any]]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ScanError("receipt file not found: %s. No partial record." % path.name)
    except UnicodeDecodeError:
        raise ScanError("receipt file is not UTF-8. No partial record.")
    out = []
    seen: set[str] = set()
    for n, line in enumerate((l for l in text.splitlines() if l.strip()), start=1):
        try:
            item = json.loads(line)
        except ValueError:
            raise ScanError("receipt line %d is not valid JSON. No partial record." % n)
        if not isinstance(item, dict) or set(item) != {"key", "receipt"}:
            raise ScanError("receipt line %d must be a {key, receipt} wrapper. No partial record." % n)
        key, rec = item["key"], item["receipt"]
        if not isinstance(key, str) or not isinstance(rec, dict):
            raise ScanError("receipt line %d: bad key or receipt. No partial record." % n)
        if key in seen:
            raise ScanError("duplicate receipt key %r. No partial record." % key)
        if set(rec) - SCHEMA_KEYS or REQUIRED_KEYS - set(rec) or rec.get("R_event") != "DIRTY":
            raise ScanError("receipt %r is not a recorded mbcad.receipt.v0 receipt. No partial record." % key)
        seen.add(key)
        out.append((key, rec))
    if not out:
        raise ScanError("receipt file holds no receipts. No partial record.")
    return out


def _atom(field: str, op: str, want: Any, rec: Mapping[str, Any], dynamic: frozenset) -> Any:
    if field in dynamic or field not in rec:
        return None
    have = rec[field]
    if op == "==":
        return have == want
    if op == "!=":
        return have != want
    if op == ">=":
        return have >= want
    if op == "<=":
        return have <= want
    if op == ">":
        return have > want
    raise ScanError("unknown operator %r. No partial record." % op)


def _clause(atoms: Sequence[tuple[str, str, Any]], rec: Mapping[str, Any], dynamic: frozenset) -> Any:
    unknown = False
    for f, op, v in atoms:
        r = _atom(f, op, v, rec, dynamic)
        if r is False:
            return False
        if r is None:
            unknown = True
    return None if unknown else True


def decide(rules: Sequence[tuple[str, tuple, str]], rec: Mapping[str, Any],
           dynamic: frozenset = frozenset()) -> tuple[str, str | None]:
    pending = False
    for name, atoms, verdict in rules:
        v = _clause(atoms, rec, dynamic)
        if v is False:
            continue
        if v is None:
            pending = True
            continue
        if pending:
            return "open", None
        return ("closed" if verdict == "close" else "held"), name
    return "open", None


def partition(records: Sequence[tuple[str, Mapping[str, Any]]], rules: Sequence[tuple],
              dynamic: frozenset = frozenset()) -> dict[str, Any]:
    closed: dict[str, str] = {}
    held = 0
    opened = 0
    for key, rec in records:
        outcome, by = decide(rules, rec, dynamic)
        if outcome == "closed":
            closed[key] = by or ""
        elif outcome == "held":
            held += 1
        else:
            opened += 1
    by_counts: dict[str, int] = {}
    for by in closed.values():
        by_counts[by] = by_counts.get(by, 0) + 1
    return {"closed": len(closed), "held": held, "open": opened,
            "closed_keys": frozenset(closed), "closed_by": dict(sorted(by_counts.items())),
            "decided_by": closed}


def shadowed_unused(records: Sequence[tuple[str, Mapping[str, Any]]], rules: Sequence[tuple],
                    dynamic: frozenset = frozenset()) -> dict[str, list[str]]:
    fired = {name: 0 for name, _, _ in rules}
    for _, rec in records:
        _, by = decide(rules, rec, dynamic)
        if by is not None:
            fired[by] += 1
    shadowed, unmatched = [], []
    for name, atoms, _ in rules:
        if fired[name]:
            continue
        alone = any(_clause(atoms, rec, dynamic) is True for _, rec in records)
        (shadowed if alone else unmatched).append(name)
    return {"shadowed": shadowed, "unmatched": unmatched}


def bound_probe(ledger: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records = [(r["instance"], r) for r in ledger]
    out = []
    for b in BOUND_PROBES:
        p = partition(records, ledger_rules(b))
        fam: dict[str, int] = {}
        for r in ledger:
            if r["instance"] not in p["closed_keys"]:
                fam[r["family"]] = fam.get(r["family"], 0) + 1
        out.append({"bound": b, "closed": p["closed"], "held": p["held"], "open": p["open"],
                    "closed_by": p["closed_by"], "open_by_family": dict(sorted(fam.items()))})
    return out


def dynamic_probe(records: Sequence[tuple[str, Mapping[str, Any]]], rules: Sequence[tuple],
                  probes: Sequence[str]) -> list[dict[str, Any]]:
    out = []
    for col in (None,) + tuple(probes):
        dyn = frozenset() if col is None else frozenset({col})
        p = partition(records, rules, dyn)
        out.append({"dynamic": "(none)" if col is None else col,
                    "closed": p["closed"], "held": p["held"], "open": p["open"]})
    return out


def order_probe(records: Sequence[tuple[str, Mapping[str, Any]]], rules: Sequence[tuple]) -> dict[str, Any]:
    declared = partition(records, rules)
    sets = set()
    attributions: dict[str, int] = {}
    credited_changes = 0
    perms = 0
    for perm in itertools.permutations(rules):
        perms += 1
        p = partition(records, perm)
        sets.add(p["closed_keys"])
        k = json.dumps(p["closed_by"], sort_keys=True)
        attributions[k] = attributions.get(k, 0) + 1
        if p["decided_by"] != declared["decided_by"]:
            credited_changes += 1
    return {
        "permutations": perms,
        "distinct_closed_sets": len(sets),
        "closed_set_same_as_declared_in_every_order": sets == {declared["closed_keys"]},
        "distinct_closed_by_attributions": len(attributions),
        "orders_where_credited_clause_differs": credited_changes,
        "closed_by_attributions": [
            {"closed_by": json.loads(k), "orders": v}
            for k, v in sorted(attributions.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
    }


def suffix_group(instance: str) -> str | None:
    if not instance.startswith("suffix-"):
        return None
    parts = instance.split("-")
    # suffix-<perturbation>-nNN-ovM-<k>
    if len(parts) < 5 or parts[1] not in ("flip", "drop", "rename"):
        return None
    return parts[2] + "-" + parts[3]


def prefix_baseline_probe(ledger: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for b in BOUND_PROBES:
        p = partition([(r["instance"], r) for r in ledger], ledger_rules(b))
        counts = {"prefix_attributed": 0, "prefix_plus_suffix_excess": 0, "closed": 0}
        suffix = 0
        for r in ledger:
            g = suffix_group(r["instance"])
            if g is None:
                continue
            suffix += 1
            if r["instance"] in p["closed_keys"]:
                counts["closed"] += 1
            elif r["fallback_charge"] == BASELINES[g]:
                counts["prefix_attributed"] += 1
            elif r["fallback_charge"] > BASELINES[g]:
                counts["prefix_plus_suffix_excess"] += 1
            else:
                raise ScanError("suffix row %s below its prefix baseline. No partial record." % r["instance"])
        out.append({"bound": b, "perturbed_suffix_rows": suffix, "attribution_counts": counts})
    return out


def build_report(ledger_path: Path, receipts_path: Path) -> dict[str, Any]:
    ledger = read_ledger(ledger_path)
    receipts = read_receipts(receipts_path)
    lrec = [(r["instance"], r) for r in ledger]
    lrules = ledger_rules(DECLARED_BOUND)
    base_l = partition(lrec, lrules)
    base_r = partition(receipts, RECEIPT_RULES)
    bounds = bound_probe(ledger)
    dyn_l = dynamic_probe(lrec, lrules, LEDGER_DYNAMIC_PROBES)
    dyn_r = dynamic_probe(receipts, RECEIPT_RULES, RECEIPT_DYNAMIC_PROBES)
    ord_l = order_probe(lrec, lrules)
    ord_r = order_probe(receipts, RECEIPT_RULES)
    pba = prefix_baseline_probe(ledger)
    declared_usage_l = shadowed_unused(lrec, lrules)
    declared_usage_r = shadowed_unused(receipts, RECEIPT_RULES)

    bound_changes = len({(b["closed"], b["open"]) for b in bounds}) > 1
    records = [
        {"record": "residual_ledger.py",
         "declared_parameters": [],
         "note": "counts ledger columns; no bound, dynamic column, or rule order is declared"},
        {"record": "residual_dual_order.py",
         "declared_parameters": ["step limit"],
         "note": "the step-limit independence record lists the smallest step limit per worked example; not probed here"},
        {"record": "residual_dual_specialize.py (ledger)",
         "declared_parameters": ["bound", "dynamic columns", "rule order"],
         "note": "bound and dynamic columns change the closed/open partition; rule order changes the credited clause but not the closed set"},
        {"record": "residual_dual_specialize.py (receipts)",
         "declared_parameters": ["dynamic columns", "rule order"],
         "note": "no bound applies; dynamic columns can change the partition; rule order changes the credited clause but not the closed set"},
        {"record": "open_row_residual_structure.py",
         "declared_parameters": ["bound", "rule order"],
         "note": "the open-row family partition changes with the bound"},
        {"record": "prefix_baseline_attribution.py",
         "declared_parameters": ["bound", "rule order", "recorded prefix baselines"],
         "note": "which suffix rows are open depends on the bound; the attribution compares charges with the recorded baselines"},
        {"record": "second_pass_specialization.py",
         "declared_parameters": ["bound", "rule order"],
         "note": "inherits the ledger bound and both rule orders"},
        {"record": "recorded_receipt_residual.py",
         "declared_parameters": ["rule order", "soft threshold 0.15"],
         "note": "the soft threshold is the schema's own value for pump_live"},
    ]
    problems: list[str] = []
    if (base_l["closed"], base_l["open"]) != (41, 56):
        problems.append("declared ledger partition differs from 41 closed, 56 open")
    if base_r["closed"] != 6:
        problems.append("declared receipt partition differs from 6 closed")
    if not bound_changes:
        problems.append("bound probes do not change the ledger partition")
    if not UNCOVERED_STAGES:
        problems.append("uncovered_stages is empty")
    return {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": not problems,
        "problems": problems,
        "sources": {
            "ledger": "harness/136/ledger.csv" if ledger_path.resolve() == DEFAULT_LEDGER.resolve() else ledger_path.name,
            "receipts": "pack_side/receipts_v0_recorded.jsonl"
            if receipts_path.resolve() == DEFAULT_RECEIPTS.resolve() else receipts_path.name,
            "ledger_sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest(),
            "receipts_sha256": hashlib.sha256(receipts_path.read_bytes()).hexdigest(),
        },
        "declared_bound": DECLARED_BOUND,
        "records": records,
        "declared_partition": {
            "ledger": {"rows": len(ledger), "closed": base_l["closed"], "held": base_l["held"],
                       "open": base_l["open"], "closed_by": base_l["closed_by"], **declared_usage_l},
            "receipts": {"rows": len(receipts), "closed": base_r["closed"], "held": base_r["held"],
                         "open": base_r["open"], "closed_by": base_r["closed_by"], **declared_usage_r},
        },
        "bound_probes": bounds,
        "bound_changes_ledger_partition": bound_changes,
        "dynamic_probes": {"ledger": dyn_l, "receipts": dyn_r},
        "rule_order_probes": {"ledger": ord_l, "receipts": ord_r},
        "prefix_baseline_probes": pba,
        "verdict": (
            "the open-row partition depends on the declared bound and on dynamic columns; "
            "rule order leaves the closed set unchanged on both rule sets but can change "
            "which clause is credited with closing a row"
        ),
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
        "uncovered_stages_note": "this scan covers only the listed probes on the recorded inputs; "
                                 "the stages listed here are not covered",
    }


def _by(d: Mapping[str, int]) -> str:
    return ", ".join("%s=%d" % kv for kv in d.items()) or "(none)"


def format_report(rec: dict[str, Any]) -> str:
    lines = [
        "operand_order_hypothesis_scan (%s; format label only, not a schema; schema remains "
        "mbcad.receipt.v0; closed is never certified)" % rec["format"],
        "ok: %s" % rec["ok"],
        "ledger: %s  receipts: %s" % (rec["sources"]["ledger"], rec["sources"]["receipts"]),
        "declared bound: %d" % rec["declared_bound"],
        "",
        "declared parameters by record:",
    ]
    for r in rec["records"]:
        lines.append("  %s: %s" % (r["record"], ", ".join(r["declared_parameters"]) or "(none)"))
    d = rec["declared_partition"]
    lines += [
        "",
        "declared ledger partition: closed %d  held %d  open %d  closed by: %s" % (
            d["ledger"]["closed"], d["ledger"]["held"], d["ledger"]["open"], _by(d["ledger"]["closed_by"])),
        "declared receipt partition: closed %d  held %d  open %d  closed by: %s" % (
            d["receipts"]["closed"], d["receipts"]["held"], d["receipts"]["open"], _by(d["receipts"]["closed_by"])),
        "",
        "bound probes (ledger):",
    ]
    for b in rec["bound_probes"]:
        lines.append("  bound %d: closed %d  held %d  open %d  open by family: %s" % (
            b["bound"], b["closed"], b["held"], b["open"],
            ", ".join("%s=%d" % kv for kv in b["open_by_family"].items())))
    lines.append("bound changes ledger partition: %s" % rec["bound_changes_ledger_partition"])
    for kind in ("ledger", "receipts"):
        lines.append("dynamic-column probes (%s):" % kind)
        for p in rec["dynamic_probes"][kind]:
            lines.append("  dynamic %s: closed %d  held %d  open %d" % (
                p["dynamic"], p["closed"], p["held"], p["open"]))
    for kind in ("ledger", "receipts"):
        o = rec["rule_order_probes"][kind]
        lines.append(
            "rule-order probes (%s): permutations %d  distinct closed sets %d  closed set unchanged: %s  "
            "distinct closed-by attributions %d  orders with a different credited clause %d" % (
                kind, o["permutations"], o["distinct_closed_sets"],
                o["closed_set_same_as_declared_in_every_order"],
                o["distinct_closed_by_attributions"], o["orders_where_credited_clause_differs"]))
    lines.append("prefix-baseline probes:")
    for p in rec["prefix_baseline_probes"]:
        c = p["attribution_counts"]
        lines.append("  bound %d: suffix rows %d  prefix_attributed %d  prefix_plus_suffix_excess %d  closed %d" % (
            p["bound"], p["perturbed_suffix_rows"], c["prefix_attributed"],
            c["prefix_plus_suffix_excess"], c["closed"]))
    lines += ["", "verdict: %s" % rec["verdict"], "uncovered stages (%d):" % len(rec["uncovered_stages"])]
    for st in rec["uncovered_stages"]:
        lines.append("  %s: %s" % (st["stage"], st["why"]))
    for p in rec["problems"]:
        lines.append("  PROBLEM " + p)
    return "\n".join(lines) + "\n"


def verify_report(rec: dict[str, Any]) -> list[str]:
    problems = list(rec["problems"])
    if not rec["bound_changes_ledger_partition"]:
        problems.append("bound dependence not observed")
    for kind in ("ledger", "receipts"):
        if not rec["rule_order_probes"][kind]["closed_set_same_as_declared_in_every_order"]:
            problems.append(kind + ": rule order changes the closed set")
    if not rec["uncovered_stages"]:
        problems.append("uncovered_stages is empty")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Operand-order / unstated-hypothesis scan: declared parameters of each "
                    "pack-side residual record, with bound, dynamic-column, and rule-order "
                    "probes (read-only)."
    )
    parser.add_argument("--ledger", default=None, help="ledger CSV (default harness/136/ledger.csv)")
    parser.add_argument("--receipts", default=None,
                        help="recorded receipts (default pack_side/receipts_v0_recorded.jsonl)")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    parser.add_argument("--verify", action="store_true", help="also check the scan findings")
    args = parser.parse_args(list(argv) if argv is not None else None)
    ledger = Path(args.ledger) if args.ledger else DEFAULT_LEDGER
    receipts = Path(args.receipts) if args.receipts else DEFAULT_RECEIPTS
    try:
        rec = build_report(ledger, receipts)
    except ScanError as exc:
        print("operand_order_hypothesis_scan: " + str(exc), file=sys.stderr)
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
