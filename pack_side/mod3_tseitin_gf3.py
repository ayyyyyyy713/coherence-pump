#!/usr/bin/env python3
"""GF(3) check of the stored mod3-tseitin CNFs of the 136 ledger (pack-side only).

Decode the four-clause vertex blocks of each stored CNF, sum the decoded
vertex charges on each side of the bipartite graph modulo 3, and flag open
rows whose side sums differ. The same record rechecks N09 in
pack_side/checked_negative_results.md.

This is a pack-side observation. Every open row stays open. No rule or bound
changes. Closed is never certified.

Scope
-----
* Pack-side utility. Python 3.10+. Standard library and pack-side readers.
  Reads files and writes nothing. No network. Does not import or rerun the
  harness generator, the kernel, or the stepper.
* Schema remains mbcad.receipt.v0.

Run
---
python3 mod3_tseitin_gf3.py [--root PATH] [--json] [--verify]
python3 mod3_tseitin_gf3.py [--root PATH] --n09 [--json] [--verify]
Exit 0 on success, 1 on a missing, malformed, or unexpected input or a failed
verification (no partial report), 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

import residual_dual_specialize as rds
import residual_ledger as rl

FORMAT = "pack-side.mod3-tseitin-gf3.v0"
FORMAT_NOTE = "format label only, not a schema; schema remains mbcad.receipt.v0"
HERE = Path(__file__).resolve().parent
BOUND = 100000
FAMILY = {"unbalanced": (1, 0), "balanced": (0, 0)}
SIZES = (6, 8, 10, 12)
DETECTORS = ("det_binary", "det_local", "det_pair", "det_affine", "det_resolution")
NAME_RE = re.compile(r"tseitin3-N(6|8|10|12)-s([0-2])-(balanced|unbalanced)")
EXPECTED_INSTANCES = tuple(sorted(
    "tseitin3-N%d-s%d-%s" % (n, s, mode)
    for n in SIZES for s in range(3) for mode in ("balanced", "unbalanced")
))
EXPECTED_OPEN = (
    "tseitin3-N10-s0-unbalanced",
    "tseitin3-N10-s2-unbalanced",
    "tseitin3-N12-s2-unbalanced",
    "tseitin3-N8-s2-unbalanced",
)
UPSTREAM = {
    "detector": "det_affine",
    "upstream_function": "Unrestricted.hasAffineConflict",
    "pinned_commit": "ca3791673e311a33091645383ea382ae830201b2",
    "calculus": "parity over GF(2) only",
    "note": (
        "at the pinned commit, upstream det_affine recognizes parity over GF(2) only; "
        "it extracts parity equations and combines them modulo 2. Its recorded silence "
        "on these 24 stored CNFs is expected by construction on this encoding. "
        "This statement concerns det_affine only; other upstream detectors may still "
        "refute some of the same CNFs."
    ),
}
N09_MARKER = (
    "N09 detector silence: 280/280 cells on 56 open rows; "
    "ledger rules reading det_pair or det_affine: 0/7"
)
UNCOVERED_STAGES = (
    {"stage": "upstream_execution",
     "why": "the upstream detector and solver are not rerun; the statement about det_affine describes the pinned upstream source, and the ledger values are read as recorded"},
    {"stage": "balanced_instances",
     "why": "equal side sums are necessary but not sufficient for satisfiability; a balanced instance may still be UNSAT"},
    {"stage": "other_encodings",
     "why": "only the stored 136 mod3-tseitin encoding in four-clause vertex blocks is decoded"},
    {"stage": "other_bounds",
     "why": "ledger states are computed only for the declared bound 100000"},
    {"stage": "report_rendering",
     "why": "the text and JSON rendering of this record is not compared by this script"},
)


class CheckError(ValueError):
    """Fail-closed error. No partial report."""


def fail(message: str) -> Any:
    raise CheckError(message + ". No partial report.")


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode("ascii")).hexdigest()


def parse_dimacs(data: bytes, name: str) -> tuple[int, list[list[int]]]:
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        fail(name + ": CNF is not ASCII")
    lines = text.splitlines()
    if not lines:
        fail(name + ": empty CNF")
    header = re.fullmatch(r"p cnf ([1-9][0-9]*) ([1-9][0-9]*)", lines[0])
    if header is None:
        fail(name + ": malformed DIMACS header")
    nv, nc = int(header.group(1)), int(header.group(2))
    clauses: list[list[int]] = []
    for line in lines[1:]:
        tokens = line.split()
        if len(tokens) < 2 or tokens[-1] != "0":
            fail(name + ": malformed or empty clause")
        clause: list[int] = []
        for token in tokens[:-1]:
            if re.fullmatch(r"-?[1-9][0-9]*", token) is None:
                fail(name + ": malformed literal")
            lit = int(token)
            if abs(lit) > nv:
                fail(name + ": literal outside declared variables")
            clause.append(lit)
        if len({abs(lit) for lit in clause}) != len(clause):
            fail(name + ": repeated variable in a clause")
        clauses.append(clause)
    if len(clauses) != nc:
        fail(name + ": clause count differs from DIMACS header")
    return nv, clauses


def decode_cnf(data: bytes, name: str) -> dict[str, Any]:
    m = NAME_RE.fullmatch(name)
    if m is None:
        fail("unexpected mod3-tseitin instance " + name)
    n = int(m.group(1))
    nv, clauses = parse_dimacs(data, name)
    if nv != 3 * n or len(clauses) != 8 * n:
        fail(name + ": CNF size is not that of the stored cubic mod3-tseitin encoding")
    vertices: list[dict[str, Any]] = []
    for index in range(2 * n):
        block = clauses[4 * index:4 * index + 4]
        vs = tuple(sorted({abs(lit) for clause in block for lit in clause}))
        if len(vs) != 3:
            fail("%s: vertex block %d does not have three variables" % (name, index))
        allowed = set()
        for bits in itertools.product((0, 1), repeat=3):
            assignment = dict(zip(vs, bits))
            if all(any(bool(assignment[abs(lit)]) == (lit > 0) for lit in clause)
                   for clause in block):
                allowed.add(bits)
        charges = [
            c for c in range(3)
            if allowed == {bits for bits in itertools.product((0, 1), repeat=3)
                           if sum(bits) % 3 == c}
        ]
        if len(charges) != 1:
            fail("%s: vertex block %d does not decode to one GF(3) charge" % (name, index))
        vertices.append({
            "side": "left" if index < n else "right",
            "index": index % n,
            "edges": list(vs),
            "charge": charges[0],
        })
    for side in ("left", "right"):
        incidence = Counter(v for vertex in vertices if vertex["side"] == side
                            for v in vertex["edges"])
        if incidence != Counter({v: 1 for v in range(1, nv + 1)}):
            fail(name + ": every edge must occur once on the " + side + " side")
    left = [v["charge"] for v in vertices[:n]]
    right = [v["charge"] for v in vertices[n:]]
    return {
        "variables": nv,
        "clauses": len(clauses),
        "vertices": vertices,
        "side_sums_mod3": [sum(left) % 3, sum(right) % 3],
    }


def load_classification(root: Path) -> tuple[Any, Any, dict[str, str], str]:
    path = root / "harness" / "136" / "ledger.csv"
    if rds.DEFAULT_CHARGE_BOUND != BOUND:
        fail("declared bound differs from 100000")
    try:
        rows = rl.load_ledger(path)
        rules = rds.ledger_136_rules(BOUND)
        run = rds.specialize_ledger(rows, rules)
    except (rl.LedgerError, rds.SpecializeError, OSError, UnicodeDecodeError, csv.Error) as exc:
        fail("ledger cannot be read or classified: " + str(exc).replace(str(path), path.name).rstrip("."))
    spec = run.specialized
    states: dict[str, str] = {}
    for entry in spec.residual:
        if entry.key in states:
            fail("duplicate specializer state for " + entry.key)
        states[entry.key] = entry.state
    for key in spec.closed_keys:
        if key in states:
            fail("duplicate specializer state for " + key)
        states[key] = "closed"
    if spec.n_rows != len(rows) or set(states) != {r.instance for r in rows}:
        fail("specializer states do not match ledger rows")
    if any(s not in ("open", "closed", "held") for s in states.values()):
        fail("specializer returned an unknown state")
    return rows, rules, states, run.specializer.rules_sha256


def detector_silence(root: Path, rows: Any, rules: Any, states: dict[str, str]) -> dict[str, Any]:
    opened = sorted((r for r in rows if states[r.instance] == "open"), key=lambda r: r.instance)
    per: dict[str, dict[str, int]] = {}
    for d in DETECTORS:
        values = [getattr(r, d) for r in opened]
        if any(v not in (0, 1) for v in values):
            fail("detector column %s has a value other than 0 or 1 on an open row" % d)
        per[d] = {"cells": len(values), "silent": sum(1 for v in values if v == 0)}
    rule_rows = [{"rule": rule.name, "fields": sorted(rule.fields)} for rule in rules]
    reading = [rule.name for rule in rules if set(rule.fields) & {"det_pair", "det_affine"}]
    cells = sum(p["cells"] for p in per.values())
    silent = sum(p["silent"] for p in per.values())
    return {
        "id": "N09",
        "open_rows": len(opened),
        "detectors": per,
        "cells": cells,
        "silent_cells": silent,
        "ledger_rules": rule_rows,
        "ledger_rule_count": len(rules),
        "rules_reading_det_pair_or_det_affine": reading,
    }


def n09_line(n09: dict[str, Any]) -> str:
    return ("N09 detector silence: %d/%d cells on %d open rows; "
            "ledger rules reading det_pair or det_affine: %d/%d") % (
        n09["silent_cells"], n09["cells"], n09["open_rows"],
        len(n09["rules_reading_det_pair_or_det_affine"]), n09["ledger_rule_count"])


def n09_problems(root: Path, n09: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if (n09["open_rows"], n09["cells"], n09["silent_cells"]) != (56, 280, 280):
        problems.append("N09: detector cells differ from 280/280 silent cells on 56 open rows")
    if n09["ledger_rule_count"] != 7 or n09["rules_reading_det_pair_or_det_affine"]:
        problems.append("N09: ledger rules differ from 0/7 reading det_pair or det_affine")
    path = root / "pack_side" / "checked_negative_results.md"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return problems + ["N09: checked negative results cannot be read"]
    entries = [line for line in text.splitlines() if line.startswith("| N09 |")]
    if len(entries) != 1:
        return problems + ["N09: checked negative results must contain exactly one N09 row"]
    cells = [c.strip() for c in entries[0].strip().strip("|").split(" | ")]
    if len(cells) != 7:
        return problems + ["N09: the recorded row does not have seven columns"]
    if cells[2] != "did not hold":
        problems.append("N09: recorded outcome differs")
    if cells[3] != chr(96) + "python3 mod3_tseitin_gf3.py --n09 --verify" + chr(96):
        problems.append("N09: recorded recheck command differs")
    if chr(96) + n09_line(n09) + chr(96) not in cells[4]:
        problems.append("N09: recorded observed result differs from the recomputed result")
    if cells[6] != "no":
        problems.append("N09: recorded human-reviewed value differs")
    return problems


def build_report(root: Path | None = None) -> dict[str, Any]:
    root = root if root is not None else HERE.parent
    rows, rules, states, rules_sha = load_classification(root)
    selected = {r.instance: r for r in rows
                if r.family.startswith("mod3-tseitin/") or r.instance.startswith("tseitin3-")}
    directory = root / "harness" / "136" / "instances"
    try:
        if not directory.is_dir():
            fail("CNF directory is missing")
        stored = {p.name for p in directory.glob("tseitin3-*")}
    except OSError:
        fail("CNF directory cannot be read")
    if set(selected) != set(EXPECTED_INSTANCES):
        fail("ledger mod3-tseitin rows differ from the 24 expected instances")
    if stored != {name + ".cnf" for name in EXPECTED_INSTANCES}:
        fail("stored mod3-tseitin CNF files differ from the 24 ledger rows")

    instances: list[dict[str, Any]] = []
    for name in EXPECTED_INSTANCES:
        row = selected[name]
        try:
            data = (directory / (name + ".cnf")).read_bytes()
        except OSError:
            fail(name + ": CNF cannot be read")
        decoded = decode_cnf(data, name)
        if decoded["variables"] != row.vars or decoded["clauses"] != row.clauses:
            fail(name + ": CNF dimensions differ from the ledger")
        sums = tuple(decoded["side_sums_mod3"])
        mode = name.rsplit("-", 1)[1]
        if row.family != "mod3-tseitin/" + mode:
            fail(name + ": ledger family differs from the instance name")
        if sums != FAMILY[mode]:
            fail("%s: decoded side sums %s differ from the recorded family %s" % (
                name, str(sums), row.family))
        imbalance = sums[0] != sums[1]
        if imbalance and row.oracle != "UNSAT":
            fail(name + ": GF(3) imbalance contradicts the recorded oracle verdict")
        state = states[name]
        instances.append({
            "instance": name,
            "family": row.family,
            "cnf_sha256": hashlib.sha256(data).hexdigest(),
            "variables": decoded["variables"],
            "clauses": decoded["clauses"],
            "left_vertex_charges": [v["charge"] for v in decoded["vertices"] if v["side"] == "left"],
            "right_vertex_charges": [v["charge"] for v in decoded["vertices"] if v["side"] == "right"],
            "side_sums_mod3": list(sums),
            "gf3_imbalance_obstruction": imbalance,
            "state": state,
            "oracle": row.oracle,
            "det_affine": row.det_affine,
            "flag": ("immediate GF(3) imbalance obstruction" if imbalance and state == "open"
                     else "none"),
        })

    counts = {
        "rows": len(rows),
        "closed": sum(1 for s in states.values() if s == "closed"),
        "held": sum(1 for s in states.values() if s == "held"),
        "open": sum(1 for s in states.values() if s == "open"),
        "decoded": len(instances),
        "unbalanced": sum(1 for i in instances if i["side_sums_mod3"] == [1, 0]),
        "balanced": sum(1 for i in instances if i["side_sums_mod3"] == [0, 0]),
        "balanced_unsat": sum(1 for i in instances
                              if not i["gf3_imbalance_obstruction"] and i["oracle"] == "UNSAT"),
        "det_affine_silent": sum(1 for i in instances if i["det_affine"] == 0),
    }
    flagged = [i["instance"] for i in instances if i["flag"] != "none"]
    rec: dict[str, Any] = {
        "format": FORMAT,
        "format_note": FORMAT_NOTE,
        "declared_bound": BOUND,
        "rules_sha256": rules_sha,
        "counts": counts,
        "instances": instances,
        "open_rows_flagged": flagged,
        "upstream": dict(UPSTREAM),
        "n09": detector_silence(root, rows, rules, states),
        "verdict": (
            "stored mod3-tseitin CNFs decoded over GF(3); every open row stays open; "
            "the rule set and the declared bound 100000 are unchanged; closed is never certified"
        ),
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
    }
    rec["record_sha256"] = digest(rec)
    return rec


def verification_problems(rec: dict[str, Any], root: Path) -> list[str]:
    problems: list[str] = []
    expected = {
        "rows": 97, "closed": 41, "held": 0, "open": 56, "decoded": 24,
        "unbalanced": 12, "balanced": 12, "balanced_unsat": 6, "det_affine_silent": 24,
    }
    for key, value in expected.items():
        if rec.get("counts", {}).get(key) != value:
            problems.append("%s: got %r, expected %r" % (key, rec.get("counts", {}).get(key), value))
    if rec.get("declared_bound") != BOUND:
        problems.append("declared bound is not 100000")
    if rec.get("open_rows_flagged") != list(EXPECTED_OPEN):
        problems.append("flagged open rows differ from the four expected open unbalanced rows")
    if not rec.get("uncovered_stages"):
        problems.append("uncovered stages are empty")
    problems.extend(n09_problems(root, rec["n09"]))
    return problems


def format_report(rec: dict[str, Any]) -> str:
    c = rec["counts"]
    lines = [
        "mod3_tseitin_gf3 (%s)" % FORMAT,
        "rows: %d  closed: %d  held: %d  open: %d" % (c["rows"], c["closed"], c["held"], c["open"]),
        "declared bound: %d" % rec["declared_bound"],
        "decoded mod3-tseitin CNFs: %d" % c["decoded"],
        "unbalanced: %d  side sums mod 3: (1,0)" % c["unbalanced"],
        "balanced: %d  side sums mod 3: (0,0)" % c["balanced"],
        "balanced and recorded UNSAT: %d" % c["balanced_unsat"],
        "open rows with immediate GF(3) imbalance obstruction: %d  %s" % (
            len(rec["open_rows_flagged"]), ", ".join(rec["open_rows_flagged"])),
        "upstream det_affine (pinned ca37916): parity over GF(2) only; det_affine silent: %d/%d" % (
            c["det_affine_silent"], c["decoded"]),
        n09_line(rec["n09"]),
        "record sha256: " + rec["record_sha256"],
        "verdict: " + rec["verdict"],
        "uncovered stages (%d):" % len(rec["uncovered_stages"]),
    ]
    for s in rec["uncovered_stages"]:
        lines.append("  %s: %s" % (s["stage"], s["why"]))
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Decode the stored mod3-tseitin CNFs over GF(3) (read-only).")
    parser.add_argument("--root", default=None, help="repository root (default: the parent of pack_side)")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    parser.add_argument("--n09", action="store_true", help="recheck only N09")
    parser.add_argument("--verify", action="store_true",
                        help="exit 1 unless the recomputed record matches the expected record")
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = Path(args.root) if args.root else HERE.parent
    try:
        if args.n09:
            rows, rules, states, _ = load_classification(root)
            n09 = detector_silence(root, rows, rules, states)
            problems = n09_problems(root, n09) if args.verify else []
            output = json.dumps(n09, indent=2, sort_keys=True) + "\n" if args.json else n09_line(n09) + "\n"
        else:
            rec = build_report(root)
            problems = verification_problems(rec, root) if args.verify else []
            output = json.dumps(rec, indent=2, sort_keys=True) + "\n" if args.json else format_report(rec)
        if problems:
            fail("verification failed: " + "; ".join(problems))
    except CheckError as exc:
        print("mod3_tseitin_gf3: " + str(exc), file=sys.stderr)
        return 1
    sys.stdout.write(output)
    if args.verify and not args.json:
        print("verify: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
