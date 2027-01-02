"""Second separate verifier for the remaining single-evaluator pack_side scripts
(pack-side only).

Independently recompute, with the Python standard library only, the results of
three pack_side/ scripts and compare them with what those scripts print and
with the anchors the claim-to-recheck audit states:

* (a) orbit closure of residual_dual_order.py: the five worked examples and
  the fail-closed demo, recomputed with Floyd's tortoise-and-hare cycle
  detection and step functions written separately here; and the step-limit
  independence record printed by residual_dual_order.py
  --step-limit-independence --json, recomputed with the same separate Floyd
  cycle detection, and each predicted closing bound is recomputed before
  the orbit from the verifier's own copy of the declared rules;
* (b) the 97-row summary of residual_ledger.py, recounted from
  harness/136/ledger.csv with stdlib csv;
* (d) the open-row residual structure of open_row_residual_structure.py: the
  open rows of the 136 ledger under the ledger spec, partitioned by family
  and by clause reachability, recomputed from the CSV;
* (e) the prefix-baseline attribution of prefix_baseline_attribution.py: the 36
  perturbed-suffix rows of the 136 ledger set beside the six recorded
  prefix-only baseline charges, recomputed from the CSV and the ledger spec;
* (f) the second-pass specialization of second_pass_specialization.py: each
  rule set specialized on its own clause usage, the pass-2 fixpoint, the
  row-by-row equivalence of the original and specialized residual rule sets
  on the 136 ledger and the recorded receipts, and the uncovered stages,
  recomputed from the CSV, the receipts, and the rule-set specs;
* (g) the recorded-receipt residual of recorded_receipt_residual.py: for each
  of the six recorded receipts, the fields needed by the three unmatched
  receipt clauses, whether each needed field is present, and whether any
  non-match is a schema gap or a recording gap, recomputed from the receipts;
* (i) the pre-registered expectations of the executable audit rows;
* (j) the negative-control record: one broken input per executable audit row,
  replayed in a temporary copy, with every control rejected;
* (k) the open-row quotient: the 56 open rows partitioned by prefix-only baseline charge,
*   with a changed-charge input run on a temporary copy and rejected;
* (c) the non-split specialization outputs of residual_dual_specialize.py on
  the 136 ledger and on the six recorded receipts, with and without a dynamic
  field, and the split-record digests, re-evaluated from the hashed rule-set
  specs and the recorded inputs.

* (l) the mod3-Tseitin GF(3) check: the 24 stored mod3-tseitin CNFs decoded
  into vertex-side sums modulo 3, with N09 detector silence on the open rows.

* (m) the dual-checker agreement record: both verdicts of each audit row,
  single-checker rows, and whether the two checkers share code or inputs.
* (n) the kernel switch liveness record: the measured floors, the class of
  every switch cell, and the structural zeros, recomputed from the stored
  deltas and a separate text reading of coherence_pump.py (never imported).
* (o) the gate timing record: where the kernel keeps its gate state, the
  floors, gaps, flags and summary, recomputed from the stored values, the
  stored kernel liveness record and a separate text reading of
  coherence_pump.py (never imported).

Isolation
---------
This module imports nothing from residual_dual_order.py, residual_ledger.py,
residual_dual_specialize.py, verify_split_record.py, or coherence_pump.py, and
shares no code with them. The target scripts are only run as separate
processes, and their stdout is parsed as text.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files, runs
  the target scripts as subprocesses, writes nothing. No network.
* Agreement between two evaluators on the same inputs is internal
  consistency. Both evaluators run on the same Python standard library and
  host runtime. Schema remains mbcad.receipt.v0.

Run
---
python3 verify_pack_computations.py [--order | --ledger | --specialize | --all] [--json]
Default is --all. Exit 0 when every selected check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import itertools
import json
import re
import shutil
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

FORMAT = "pack-side.verify-pack-computations.v0"
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LEDGER = REPO / "harness" / "136" / "ledger.csv"
RECEIPTS = HERE / "receipts_v0_recorded.jsonl"

ORDER_TARGETS = {"C01": ("order",)}
LEDGER_TARGETS = {"C02": ("ledger",)}
SPECIALIZE_TARGETS = {
    "C03": ("ledger", ()),
    "C04": ("ledger", ("fallback_charge",)),
    "C05": ("receipts", ()),
    "C06": ("receipts", ("thesis",)),
    "C07": ("receipts", ()),
    "C08": ("receipts", ("thesis",)),
    "C09": ("ledger", ()),
    "C10": ("ledger", ("fallback_charge",)),
}


class PackVerifyError(ValueError):
    """Fail-closed input error. No partial result."""


# ---------------------------------------------------------------------------
# Canonical JSON and digests
# ---------------------------------------------------------------------------


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha_obj(obj: Any) -> str:
    return hashlib.sha256(canon(obj).encode("ascii")).hexdigest()


# ---------------------------------------------------------------------------
# Running a target script as a separate process
# ---------------------------------------------------------------------------


def run_target(args: Sequence[str], pack_side: Path = HERE) -> tuple[int | None, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(
            [sys.executable, *args],
            cwd=pack_side,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return proc.returncode, proc.stdout


class Checks:
    """Collect named comparisons for one section."""

    def __init__(self, section: str) -> None:
        self.section = section
        self.items: list[dict[str, Any]] = []
        self.unavailable: list[dict[str, Any]] = []

    def expect(self, claim: str, name: str, got: Any, want: Any) -> None:
        self.items.append(
            {
                "claim": claim,
                "check": name,
                "ok": got == want,
                "got": got,
                "expected": want,
            }
        )

    def mark_unavailable(self, claim: str, name: str, out: str) -> None:
        """Record a check that could not run for a missing module; not a pass."""
        m = re.search(r"No module named '([A-Za-z0-9_]+)", out)
        self.unavailable.append({"claim": claim, "check": name, "module": m.group(1) if m else "unknown"})

    def fail(self, claim: str, name: str, reason: str) -> None:
        self.items.append(
            {"claim": claim, "check": name, "ok": False, "got": reason, "expected": None}
        )


# ---------------------------------------------------------------------------
# (a) Orbit closure, by Floyd's tortoise and hare
# ---------------------------------------------------------------------------


def step_bulgarian(piles: tuple) -> tuple:
    """Take one card from each pile, add a pile of that size, drop empties,
    order piles from largest to smallest."""
    taken = len(piles)
    kept = [n - 1 for n in piles if n >= 2]
    return tuple(sorted([*kept, taken], reverse=True))


def step_double_mod_243(x: int) -> int:
    return (x * 2) % 243


def step_rotate_five(arm: int) -> int:
    return (arm + 1) % 5


def step_ducci(t: tuple) -> tuple:
    size = len(t)
    return tuple(abs(t[i] - t[(i + 1) % size]) for i in range(size))


def floyd_orbit(start: Any, step: Callable[[Any], Any], max_steps: int) -> dict[str, Any]:
    """Preperiod and minimal period by Floyd's tortoise-and-hare method.

    The tortoise moves one step at a time and the hare two. After they meet,
    the tortoise restarts at the start state and both move one step at a
    time; the number of moves until they meet again is the preperiod. The
    period is the length of the loop from the meeting point. The orbit is
    closed within max_steps only if a repeated state occurs after at most
    max_steps applications, that is, when preperiod + period <= max_steps.
    Step applications are counted.
    """
    applications = 0

    def f(x: Any) -> Any:
        nonlocal applications
        applications += 1
        return step(x)

    tortoise = f(start)
    hare = f(f(start))
    while tortoise != hare:
        tortoise = f(tortoise)
        hare = f(f(hare))
    preperiod = 0
    tortoise = start
    while tortoise != hare:
        tortoise = f(tortoise)
        hare = f(hare)
        preperiod += 1
    period = 1
    hare = f(tortoise)
    while tortoise != hare:
        hare = f(hare)
        period += 1
    closed = preperiod + period <= max_steps
    if not closed:
        return {"closed": False, "preperiod": None, "period": None, "applications": applications}
    return {"closed": True, "preperiod": preperiod, "period": period, "applications": applications}


ORDER_EXAMPLES: tuple[tuple[str, Any, Callable[[Any], Any], int, int], ...] = (
    ("Bulgarian solitaire n=6 from (6,)", (6,), step_bulgarian, 3, 1),
    ("Bulgarian solitaire n=7 from (7,)", (7,), step_bulgarian, 3, 4),
    ("Order of 2 mod 243 from x=1", 1, step_double_mod_243, 0, 162),
    ("Five-arm rotation by 72 degrees from arm 0", 0, step_rotate_five, 0, 5),
    ("Ducci on (1, 2, 3, 4)", (1, 2, 3, 4), step_ducci, 5, 1),
)
DEFAULT_MAX_STEPS = 1_000_000


def parse_order_output(text: str) -> dict[str, dict[str, Any]]:
    """Map each printed example name to its closed/preperiod/period line."""
    out: dict[str, dict[str, Any]] = {}
    name = None
    for line in text.splitlines():
        if line.startswith("- "):
            name = line[2:].strip()
            if name.startswith("fail-closed demo"):
                name = "fail-closed demo"
        if name is not None and "closed=" in line and name not in out:
            fields = dict(tok.split("=", 1) for tok in line.split() if "=" in tok)

            def conv(v: str | None) -> Any:
                if v is None or v == "None":
                    return None
                if v in ("True", "False"):
                    return v == "True"
                try:
                    return int(v)
                except ValueError:
                    return v

            out[name] = {k: conv(fields.get(k)) for k in ("closed", "preperiod", "period")}
    return out


def check_order(pack_side: Path = HERE, orbit: Callable[..., dict[str, Any]] = floyd_orbit) -> Checks:
    ch = Checks("order")
    code, out = run_target(("residual_dual_order.py",), pack_side)
    ch.expect("C01", "residual_dual_order.py exit code", code, 0)
    printed = parse_order_output(out)
    for name, start, step, mu, lam in ORDER_EXAMPLES:
        got = orbit(start, step, DEFAULT_MAX_STEPS)
        ch.expect("C01", name + ": recomputed (closed, preperiod, period) equals claim",
                  (got["closed"], got["preperiod"], got["period"]), (True, mu, lam))
        shown = printed.get(name)
        ch.expect("C01", name + ": printed by residual_dual_order.py equals recomputed",
                  None if shown is None else (shown["closed"], shown["preperiod"], shown["period"]),
                  (got["closed"], got["preperiod"], got["period"]))
    demo = orbit((7,), step_bulgarian, 2)
    ch.expect("C01", "fail-closed demo max_steps=2: recomputed not closed",
              (demo["closed"], demo["period"]), (False, None))
    shown = printed.get("fail-closed demo")
    ch.expect("C01", "fail-closed demo: printed by residual_dual_order.py equals recomputed",
              None if shown is None else (shown["closed"], shown["period"]),
              (demo["closed"], demo["period"]))
    return ch


# ---------------------------------------------------------------------------
# (b) 97-row ledger summary, recounted from the CSV
# ---------------------------------------------------------------------------

LEDGER_HEADER = (
    "instance", "family", "vars", "clauses", "oracle", "solver", "agree", "path",
    "fallback_charge", "det_binary", "det_local", "det_pair", "det_affine",
    "det_resolution", "solver_ms", "status",
)
LEDGER_INTS = frozenset({
    "vars", "clauses", "agree", "fallback_charge", "det_binary", "det_local",
    "det_pair", "det_affine", "det_resolution", "solver_ms",
})
DETECTORS = ("det_binary", "det_local", "det_pair", "det_affine", "det_resolution")


def read_ledger(path: Path = LEDGER) -> list[dict[str, Any]]:
    if not path.is_file():
        raise PackVerifyError("ledger file not found: " + str(path))
    try:
        with path.open(newline="", encoding="utf-8") as fh:
            table = list(csv.reader(fh))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise PackVerifyError("ledger file cannot be read: %s" % exc)
    if not table or tuple(table[0]) != LEDGER_HEADER:
        raise PackVerifyError("ledger header differs from the declared columns")
    rows = []
    seen = set()
    for n, raw in enumerate(table[1:], start=2):
        if len(raw) != len(LEDGER_HEADER):
            raise PackVerifyError("ledger line %d: wrong number of fields" % n)
        row: dict[str, Any] = {}
        for col, val in zip(LEDGER_HEADER, raw):
            if col in LEDGER_INTS:
                try:
                    row[col] = int(val)
                except ValueError:
                    raise PackVerifyError("ledger line %d: %s is not an integer" % (n, col))
            else:
                row[col] = val
        if row["instance"] in seen:
            raise PackVerifyError("ledger line %d: duplicate instance" % n)
        seen.add(row["instance"])
        rows.append(row)
    return rows


def recount_ledger(rows: list[dict[str, Any]]) -> dict[str, Any]:
    charges = [r["fallback_charge"] for r in rows]
    disagreeing = [
        r["instance"] for r in rows
        if not (r["oracle"] == r["solver"] and r["agree"] == 1)
    ]
    paths: dict[str, int] = {}
    for r in rows:
        paths[r["path"]] = paths.get(r["path"], 0) + 1
    statuses: dict[str, int] = {}
    for r in rows:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    families: list[str] = []
    for r in rows:
        if r["family"] not in families:
            families.append(r["family"])
    fam_counts = {f: sum(1 for r in rows if r["family"] == f) for f in families}
    return {
        "rows": len(rows),
        "agree": len(rows) - len(disagreeing),
        "mismatches": disagreeing,
        "residual_state": "mismatch" if disagreeing else "executable-slice",
        "charge_positive": sum(1 for c in charges if c > 0),
        "charge_min": min(charges) if charges else None,
        "charge_max": max(charges) if charges else None,
        "charge_sum": sum(charges),
        "paths": paths,
        "detectors": {d: sum(r[d] for r in rows) for d in DETECTORS},
        "statuses": statuses,
        "families": fam_counts,
    }


def parse_kv_line(line: str) -> dict[str, str]:
    """Parse 'a: 1  b: 2/3' style fragments separated by two spaces."""
    out: dict[str, str] = {}
    for part in line.split("  "):
        part = part.strip()
        if ": " in part:
            k, v = part.split(": ", 1)
            out[k.strip()] = v.strip()
        elif ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def parse_pairs(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in text.split(", "):
        if "=" in part:
            k, v = part.rsplit("=", 1)
            out[k.strip()] = v.strip()
    return out


LEDGER_RECORDED: dict[str, Any] = {
    "rows": 97,
    "agree": 97,
    "mismatches": [],
    "residual_state": "executable-slice",
    "charge_positive": 72,
    "charge_min": 0,
    "charge_max": 102030113,
    "charge_sum": 241658968,
    "paths": {"polynomial/pre-branch": 25, "exponential-fallback": 72},
    "detectors": {"det_binary": 13, "det_local": 0, "det_pair": 0, "det_affine": 0,
                  "det_resolution": 12},
    "statuses": {"ok": 97},
}


def check_ledger(pack_side: Path = HERE, ledger: Path = LEDGER) -> Checks:
    ch = Checks("ledger")
    try:
        rows = read_ledger(ledger)
    except PackVerifyError as exc:
        ch.fail("C02", "read harness/136/ledger.csv", str(exc))
        return ch
    s = recount_ledger(rows)
    code, out = run_target(("residual_ledger.py",), pack_side)
    ch.expect("C02", "residual_ledger.py exit code", code, 0)
    lines = out.splitlines()
    top: dict[str, str] = {}
    fam_printed: dict[str, dict[str, str]] = {}
    current = None
    in_families = False
    for line in lines:
        if line.startswith("per family:"):
            in_families = True
            continue
        if in_families:
            if line.startswith("  ") and not line.startswith("    "):
                current = line.strip()
                fam_printed[current] = {}
            elif current is not None:
                parsed = parse_kv_line(line)
                for tok in line.split():
                    if tok.startswith("n="):
                        parsed["n"] = tok[2:]
                fam_printed[current].update(parsed)
            continue
        if line.startswith(("residual_state:", "rows:", "agreement:", "fallback_charge:",
                            "paths:", "detectors:", "status:")):
            top.update(parse_kv_line(line))
    ch.expect("C02", "row count", top.get("rows"), str(s["rows"]))
    ch.expect("C02", "claim row count 97", s["rows"], 97)
    ch.expect("C02", "residual_state", top.get("residual_state"), s["residual_state"])
    ch.expect("C02", "agreement", top.get("agreement"), "%d/%d" % (s["agree"], s["rows"]))
    ch.expect("C02", "mismatches", top.get("mismatches"),
              "%d (%s)" % (len(s["mismatches"]),
                           ", ".join(s["mismatches"]) if s["mismatches"] else "none"))
    charge_line = {}
    for line in lines:
        if line.startswith("fallback_charge:"):
            for tok in line.split(":", 1)[1].split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    charge_line[k] = v
            break
    ch.expect("C02", "fallback_charge", charge_line,
              {"n>0": str(s["charge_positive"]), "min": str(s["charge_min"]),
               "max": str(s["charge_max"]), "sum": str(s["charge_sum"])})
    ch.expect("C02", "paths", parse_pairs(top.get("paths", "")),
              {k: str(v) for k, v in s["paths"].items()})
    ch.expect("C02", "detectors", parse_pairs(top.get("detectors", "")),
              {k: str(v) for k, v in s["detectors"].items()})
    ch.expect("C02", "status", parse_pairs(top.get("status", "")),
              {k: str(v) for k, v in s["statuses"].items()})
    for key, want in LEDGER_RECORDED.items():
        ch.expect("C02", "recounted " + key + " equals the recorded ledger summary", s[key], want)
    ch.expect("C02", "per-family row counts",
              {f: v.get("n") for f, v in fam_printed.items()},
              {f: str(n) for f, n in s["families"].items()})
    return ch


# ---------------------------------------------------------------------------
# (c) Specialization, re-evaluated from the hashed rule-set specs
# ---------------------------------------------------------------------------

SPEC_FORMAT = "pack-side.residual-specialize-spec.v0"
UNKNOWN = "unknown"

LEDGER_SPEC: dict[str, Any] = {
    "format": SPEC_FORMAT,
    "clauses": [
        {"name": "hold-oracle-disagreement", "verdict": "hold",
         "atoms": [{"field": "agree", "op": "!=", "value": 1}]},
        {"name": "hold-status-not-ok", "verdict": "hold",
         "atoms": [{"field": "status", "op": "!=", "value": "ok"}]},
        {"name": "close-pre-branch-exit", "verdict": "close",
         "atoms": [{"field": "path", "op": "==", "value": "polynomial/pre-branch"},
                   {"field": "fallback_charge", "op": "==", "value": 0}]},
        {"name": "close-resolution-detector", "verdict": "close",
         "atoms": [{"field": "det_resolution", "op": ">=", "value": 1}]},
        {"name": "close-binary-detector", "verdict": "close",
         "atoms": [{"field": "det_binary", "op": ">=", "value": 1}]},
        {"name": "close-local-detector", "verdict": "close",
         "atoms": [{"field": "det_local", "op": ">=", "value": 1}]},
        {"name": "close-charge-within-bound", "verdict": "close",
         "atoms": [{"field": "path", "op": "==", "value": "exponential-fallback"},
                   {"field": "fallback_charge", "op": "<=", "value": 100000}]},
    ],
}
RECEIPT_SPEC: dict[str, Any] = {
    "format": SPEC_FORMAT,
    "clauses": [
        {"name": "hold-run-not-successful", "verdict": "hold",
         "atoms": [{"field": "success", "op": "==", "value": False}]},
        {"name": "close-deferred-holonomy-withheld", "verdict": "close",
         "atoms": [{"field": "thesis", "op": "==", "value": "DEFERRED"},
                   {"field": "SINK", "op": "==", "value": ["holonomy"]}]},
        {"name": "close-live-empty-sink", "verdict": "close",
         "atoms": [{"field": "thesis", "op": "==", "value": "LIVE"},
                   {"field": "SINK", "op": "==", "value": []}]},
        {"name": "close-native-event-record", "verdict": "close",
         "atoms": [{"field": "R_event_gate", "op": "==", "value": "NATIVE"}]},
        {"name": "close-pump-live", "verdict": "close",
         "atoms": [{"field": "pump_live", "op": "==", "value": True}]},
        {"name": "hold-load-above-soft-threshold", "verdict": "hold",
         "atoms": [{"field": "load_final", "op": ">", "value": 0.15}]},
    ],
}
SPEC_SHA256 = {
    "ledger": "0087f84d38591efc5d85e0304ebc731c3cffd0e5fc465c6d0cee17d41e98208c",
    "receipts": "8ba86b36b2bd9cc68ce2c5a74b02f4a222c8d2452065718f91a5b139f52b3139",
}
INPUT_SHA256 = {
    "ledger": "077ab07ebdf9c4dce9d202e10b19231355bd129f96901637b65adaa53ba46ffe",
    "receipts": "214f241b748b82413e2c51ac133b527491acf0a56bc0e426d0d5009d6bc54cfd",
}
LEDGER_RESIDUAL_COLUMNS = tuple(c for c in LEDGER_HEADER if c != "solver_ms")
RECEIPT_REQUIRED = frozenset({"thesis", "y_shape", "SINK", "R_event"})


def _type_name(v: Any) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "list"
    if v is None:
        return "null"
    return type(v).__name__


def atom_holds(atom: dict[str, Any], rec: dict[str, Any], dynamic: frozenset) -> Any:
    field = atom["field"]
    if field in dynamic or field not in rec:
        return UNKNOWN
    have, want, op = rec[field], atom["value"], atom["op"]
    if op == "in":
        return have in want
    if _type_name(have) != _type_name(want):
        raise PackVerifyError("type mismatch on %r" % field)
    if op == "==":
        return have == want
    if op == "!=":
        return have != want
    if op == "<":
        return have < want
    if op == "<=":
        return have <= want
    if op == ">":
        return have > want
    if op == ">=":
        return have >= want
    raise PackVerifyError("unknown operator %r" % op)


def clause_holds(clause: dict[str, Any], rec: dict[str, Any], dynamic: frozenset) -> Any:
    seen_unknown = False
    for atom in clause["atoms"]:
        v = atom_holds(atom, rec, dynamic)
        if v is False:
            return False
        if v == UNKNOWN:
            seen_unknown = True
    return UNKNOWN if seen_unknown else True


def evaluate(records: dict[str, dict[str, Any]], spec: dict[str, Any],
             dynamic: Sequence[str] = ()) -> dict[str, Any]:
    """Ordered first-match evaluation with three-valued clause results.

    For each key in sorted order, walk the clauses in declared order. A false
    clause is skipped; an unknown clause is pending; the first true clause
    decides only if no earlier clause is pending. A decided close closes the
    key, a decided hold holds it, anything else leaves it open.
    """
    dyn = frozenset(dynamic)
    clauses = spec["clauses"]
    fired = {c["name"]: 0 for c in clauses}
    pending_n = {c["name"]: 0 for c in clauses}
    true_n = {c["name"]: 0 for c in clauses}
    closed_keys: list[str] = []
    residual: list[dict[str, Any]] = []
    held = 0
    steps: list[dict[str, Any]] = []
    names = {True: "true", False: "false", UNKNOWN: "unknown"}
    for index, key in enumerate(sorted(records)):
        rec = records[key]
        values = {c["name"]: clause_holds(c, rec, dyn) for c in clauses}
        for c in clauses:
            if values[c["name"]] is True:
                true_n[c["name"]] += 1
        pending: list[str] = []
        decided = None
        for c in clauses:
            v = values[c["name"]]
            if v is False:
                continue
            if v == UNKNOWN:
                pending.append(c["name"])
                continue
            decided = c
            break
        for name in pending:
            pending_n[name] += 1
        if decided is not None and not pending:
            fired[decided["name"]] += 1
            if decided["verdict"] == "close":
                closed_keys.append(key)
                outcome, state = "closed", None
            else:
                held += 1
                residual.append({"key": key, "state": "held", "pending": [], "then": decided["name"]})
                outcome, state = "held", "held"
        else:
            residual.append({"key": key, "state": "open", "pending": list(pending),
                             "then": decided["name"] if decided else None})
            outcome, state = "open", "open"
        steps.append({
            "index": index,
            "key": key,
            "clauses": [{"name": c["name"], "value": names[values[c["name"]]]} for c in clauses],
            "pending": pending,
            "decided_by": decided["name"] if decided else None,
            "outcome": outcome,
            "residual": None if state is None else {
                "key": key,
                "state": state,
                "pending": [] if state == "held" else list(pending),
                "then": decided["name"] if decided else None,
            },
        })
    unused = [c["name"] for c in clauses if fired[c["name"]] == 0]
    input_payload = {k: {f: records[k][f] for f in sorted(records[k])} for k in sorted(records)}
    self_body = {
        "rules": clauses,
        "dynamic": sorted(dyn),
        "fired": {c["name"]: fired[c["name"]] for c in clauses},
        "pending": {c["name"]: pending_n[c["name"]] for c in clauses if pending_n[c["name"]]},
        "outside_schema": [],
    }
    return {
        "n_rows": len(records),
        "n_closed": len(closed_keys),
        "n_held": held,
        "n_open": len(residual) - held,
        "closed_by": [[c["name"], fired[c["name"]]] for c in clauses
                      if c["verdict"] == "close" and fired[c["name"]]],
        "held_by": [[c["name"], fired[c["name"]]] for c in clauses
                    if c["verdict"] == "hold" and fired[c["name"]]],
        "closed_keys": closed_keys,
        "residual": residual,
        "input_sha256": sha_obj(input_payload),
        "residual_sha256": sha_obj(residual),
        "rules_sha256": sha_obj(clauses),
        "fired": [[c["name"], fired[c["name"]]] for c in clauses],
        "unused": unused,
        "shadowed": [n for n in unused if true_n[n] > 0 and pending_n[n] == 0],
        "unmatched": [n for n in unused if true_n[n] == 0 and pending_n[n] == 0],
        "undecidable": [[c["name"], pending_n[c["name"]]] for c in clauses if pending_n[c["name"]]],
        "self_sha256": sha_obj(self_body),
        "steps": steps,
        "dynamic": sorted(dyn),
    }


def ledger_inputs(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["instance"]: {c: r[c] for c in LEDGER_RESIDUAL_COLUMNS} for r in rows}


def read_receipts(path: Path = RECEIPTS) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        raise PackVerifyError("receipt file not found: " + str(path))
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise PackVerifyError("receipt file is not UTF-8")
    out: dict[str, dict[str, Any]] = {}
    for n, line in enumerate((l for l in text.splitlines() if l.strip()), start=1):
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise PackVerifyError("receipt line %d is not valid JSON: %s" % (n, exc))
        if not isinstance(item, dict) or set(item) != {"key", "receipt"}:
            raise PackVerifyError("receipt line %d must be a {key, receipt} wrapper" % n)
        key, rec = item["key"], item["receipt"]
        if not isinstance(key, str) or not isinstance(rec, dict):
            raise PackVerifyError("receipt line %d: bad key or receipt" % n)
        if key in out:
            raise PackVerifyError("duplicate receipt key %r" % key)
        if not RECEIPT_REQUIRED <= set(rec) or rec.get("R_event") != "DIRTY":
            raise PackVerifyError("receipt %r: missing required keys or R_event not DIRTY" % key)
        out[key] = rec
    if not out:
        raise PackVerifyError("receipt file holds no receipts")
    return out


def specialization_closure(records: dict[str, dict[str, Any]], spec: dict[str, Any],
                           dynamic: Sequence[str]) -> dict[str, Any]:
    """Orbit of 'specialize the residual again', by Floyd's method."""

    def step(state: tuple) -> tuple:
        res = evaluate({k: records[k] for k in state}, spec, dynamic)
        return tuple(e["key"] for e in res["residual"])

    r = floyd_orbit(tuple(sorted(records)), step, 16)
    idem = bool(r["closed"] and r["period"] == 1 and r["preperiod"] is not None
                and r["preperiod"] <= 1)
    return {"closed": r["closed"], "preperiod": r["preperiod"], "period": r["period"],
            "idempotent": idem}


def derivation_digest(kind: str, records: dict[str, dict[str, Any]], spec: dict[str, Any],
                      dynamic: Sequence[str], res: dict[str, Any]) -> str:
    source = "harness/136/ledger.csv" if kind == "ledger" else "receipts_v0_recorded.jsonl"
    body = {
        "format": "pack-side.residual-specialize-derivation.v0",
        "input_kind": kind,
        "source": source,
        "dynamic": sorted(dynamic),
        "outside": [],
        "refused": ["solver_ms"] if kind == "ledger" else [],
        "spec_sha256": sha_obj(spec),
        "input_sha256": res["input_sha256"],
        "steps": res["steps"],
        "output": {
            "format": "pack-side.residual-specialize.v0",
            "specialized": {
                "source": source,
                "n_rows": res["n_rows"],
                "n_closed": res["n_closed"],
                "n_held": res["n_held"],
                "n_open": res["n_open"],
                "closed_by": res["closed_by"],
                "held_by": res["held_by"],
                "closed_keys": res["closed_keys"],
                "residual": res["residual"],
                "input_sha256": res["input_sha256"],
                "residual_sha256": res["residual_sha256"],
            },
            "specializer": {
                "rules_sha256": res["rules_sha256"],
                "n_clauses": len(spec["clauses"]),
                "fired": res["fired"],
                "unused": res["unused"],
                "shadowed": res["shadowed"],
                "unmatched": res["unmatched"],
                "undecidable": res["undecidable"],
                "outside_schema": [],
                "dynamic": res["dynamic"],
                "self_sha256": res["self_sha256"],
            },
        },
    }
    return sha_obj(body)


def parse_specialize_output(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {"lines": {}, "closure": None}
    for line in text.splitlines():
        s = line.strip()
        for prefix in ("rows:", "closed by:", "held by:", "input sha256:", "residual sha256:",
                       "rules sha256:", "dynamic:", "unused:", "shadowed:", "unmatched:",
                       "undecidable:", "self sha256:", "closed fraction", "charge closed",
                       "closure:"):
            if s.startswith(prefix) and prefix not in out["lines"]:
                out["lines"][prefix] = s
    return out


def _list_after(line: str | None) -> list[str] | None:
    if line is None or ":" not in line:
        return None
    rest = line.split(":", 1)[1].strip()
    if rest == "(none)":
        return []
    return [x.strip() for x in rest.split(",")]


def _pairs_counts(line: str | None) -> list[list[Any]] | None:
    items = _list_after(line)
    if items is None:
        return None
    out = []
    for it in items:
        k, v = it.rsplit("=", 1)
        out.append([k.strip(), int(v)])
    return out


def check_specialize(pack_side: Path = HERE, ledger: Path = LEDGER,
                     receipts: Path = RECEIPTS) -> Checks:
    ch = Checks("specialize")
    try:
        rows = read_ledger(ledger)
        lrecs = ledger_inputs(rows)
        rrecs = read_receipts(receipts)
    except PackVerifyError as exc:
        ch.fail("C03", "read inputs", str(exc))
        return ch
    specs = {"ledger": LEDGER_SPEC, "receipts": RECEIPT_SPEC}
    inputs = {"ledger": lrecs, "receipts": rrecs}
    for kind in ("ledger", "receipts"):
        ch.expect("C03" if kind == "ledger" else "C05",
                  kind + " rule-set spec sha256 equals recorded",
                  sha_obj(specs[kind]), SPEC_SHA256[kind])
        ch.expect("C03" if kind == "ledger" else "C05",
                  kind + " input sha256 equals recorded",
                  sha_obj({k: {f: inputs[kind][k][f] for f in sorted(inputs[kind][k])}
                           for k in sorted(inputs[kind])}),
                  INPUT_SHA256[kind])

    nonsplit = [
        ("C03", "ledger", (), ()),
        ("C04", "ledger", ("fallback_charge",), ("--dynamic", "fallback_charge")),
        ("C05", "receipts", (), ("--receipts",)),
        ("C06", "receipts", ("thesis",), ("--receipts", "--dynamic", "thesis")),
    ]
    for claim, kind, dyn, extra in nonsplit:
        res = evaluate(inputs[kind], specs[kind], dyn)
        clo = specialization_closure(inputs[kind], specs[kind], dyn)
        code, out = run_target(("residual_dual_specialize.py", *extra), pack_side)
        p = parse_specialize_output(out)["lines"]
        ch.expect(claim, "residual_dual_specialize.py exit code", code, 0)
        ch.expect(claim, "rows / closed / held / open", p.get("rows:"),
                  "rows: %d  closed: %d  held: %d  open: %d" % (
                      res["n_rows"], res["n_closed"], res["n_held"], res["n_open"]))
        ch.expect(claim, "closed by", _pairs_counts(p.get("closed by:")), res["closed_by"])
        ch.expect(claim, "held by", _pairs_counts(p.get("held by:")), res["held_by"])
        ch.expect(claim, "input sha256", (p.get("input sha256:") or "").split()[-1], res["input_sha256"])
        ch.expect(claim, "residual sha256", (p.get("residual sha256:") or "").split()[-1],
                  res["residual_sha256"])
        ch.expect(claim, "rules sha256", (p.get("rules sha256:") or "").split()[-1], res["rules_sha256"])
        ch.expect(claim, "dynamic", _list_after(p.get("dynamic:")), sorted(dyn))
        ch.expect(claim, "unused", _list_after(p.get("unused:")), res["unused"])
        ch.expect(claim, "shadowed", _list_after(p.get("shadowed:")), res["shadowed"])
        ch.expect(claim, "unmatched", _list_after(p.get("unmatched:")), res["unmatched"])
        ch.expect(claim, "undecidable", _pairs_counts(p.get("undecidable:")), res["undecidable"])
        ch.expect(claim, "self sha256", (p.get("self sha256:") or "").split()[-1], res["self_sha256"])
        ch.expect(claim, "closure (Floyd on repeated specialization)", p.get("closure:"),
                  "closure: closed=%s preperiod=%s period=%s idempotent=%s" % (
                      clo["closed"], clo["preperiod"], clo["period"], clo["idempotent"]))
        if kind == "ledger":
            closed = set(res["closed_keys"])
            cc = sum(r["fallback_charge"] for r in rows if r["instance"] in closed)
            rc = sum(r["fallback_charge"] for r in rows if r["instance"] not in closed)
            ch.expect(claim, "dual reading charge closed / residual", p.get("charge closed"),
                      "charge closed %d, residual %d, residual share %d/%d" % (cc, rc, rc, cc + rc))
            ch.expect(claim, "dual reading closed fraction",
                      (p.get("closed fraction") or "").split(",")[0],
                      "closed fraction %d/%d" % (res["n_closed"], res["n_rows"]))

    splits = [
        ("C07", "receipts", (), ("--receipts", "--emit-split")),
        ("C08", "receipts", ("thesis",), ("--receipts", "--emit-split", "--dynamic", "thesis")),
        ("C09", "ledger", (), ("--emit-split",)),
        ("C10", "ledger", ("fallback_charge",), ("--emit-split", "--dynamic", "fallback_charge")),
    ]
    for claim, kind, dyn, extra in splits:
        res = evaluate(inputs[kind], specs[kind], dyn)
        code, out = run_target(("residual_dual_specialize.py", *extra), pack_side)
        ch.expect(claim, "residual_dual_specialize.py --emit-split exit code", code, 0)
        try:
            split = json.loads(out)
        except ValueError:
            ch.fail(claim, "emitted split record is JSON", "not JSON")
            continue
        if not isinstance(split, dict) or set(split) != {"format", "spec", "inputs", "derivation"}:
            ch.fail(claim, "emitted split record shape", "unexpected shape")
            continue
        dv = split["derivation"]
        ch.expect(claim, "emitted spec equals the hashed rule-set spec", canon(split["spec"]),
                  canon(specs[kind]))
        ch.expect(claim, "emitted inputs equal the recorded inputs", canon(split["inputs"]),
                  canon({k: {f: inputs[kind][k][f] for f in sorted(inputs[kind][k])}
                         for k in sorted(inputs[kind])}))
        ch.expect(claim, "spec sha256 recomputed", sha_obj(split["spec"]), SPEC_SHA256[kind])
        ch.expect(claim, "input sha256 recomputed", sha_obj(split["inputs"]), INPUT_SHA256[kind])
        ch.expect(claim, "derivation steps recomputed", canon(dv.get("steps")), canon(res["steps"]))
        ch.expect(claim, "derivation dynamic", dv.get("dynamic"), sorted(dyn))
        ch.expect(claim, "derivation sha256 recomputed equals recorded",
                  sha_obj({k: v for k, v in dv.items() if k != "derivation_sha256"}),
                  dv.get("derivation_sha256"))
        ch.expect(claim, "derivation sha256 equals independent rebuild",
                  dv.get("derivation_sha256"), derivation_digest(kind, inputs[kind], specs[kind], dyn, res))
    return ch


# ---------------------------------------------------------------------------
# (a2) Step-limit independence, recomputed with Floyd's method
# ---------------------------------------------------------------------------

STEP_LIMIT_FORMAT = "pack-side.step-limit-independence.v0"
STEP_LIMIT_CEILING = 1000


def floyd_closure(start: Any, step: Callable[[Any], Any]) -> tuple[int, int]:
    """(preperiod, period) by Floyd's tortoise and hare, with no step limit.

    Written separately from floyd_orbit so the step-limit sweep does not
    depend on a budget parameter.
    """
    tortoise, hare = step(start), step(step(start))
    while tortoise != hare:
        tortoise = step(tortoise)
        hare = step(step(hare))
    preperiod = 0
    tortoise = start
    while tortoise != hare:
        tortoise = step(tortoise)
        hare = step(hare)
        preperiod += 1
    period = 1
    hare = step(tortoise)
    while tortoise != hare:
        hare = step(hare)
        period += 1
    return preperiod, period


def floyd_budget_run(start: Any, step: Callable[[Any], Any], max_steps: int) -> dict[str, Any]:
    """One budgeted run, judged by Floyd's method.

    The run closes within max_steps exactly when preperiod + period <=
    max_steps. Otherwise it stops at the limit without an observed repeat,
    which is reported as not_closed_within_budget, never as non-closure.
    """
    preperiod, period = floyd_closure(start, step)
    if preperiod + period <= max_steps:
        states: list[Any] = [start]
        x = start
        for _ in range(preperiod + period - 1):
            x = step(x)
            states.append(x)
        return {
            "max_steps": max_steps,
            "closed": True,
            "status": "closed",
            "budget_exhausted": False,
            "steps_taken": preperiod + period,
            "preperiod": preperiod,
            "period": period,
            "orbit_sha256": sha_obj(states),
        }
    return {
        "max_steps": max_steps,
        "closed": False,
        "status": "not_closed_within_budget",
        "budget_exhausted": True,
        "steps_taken": max_steps,
        "preperiod": None,
        "period": None,
        "orbit_sha256": None,
    }


def step_limits_above(minimum: int) -> list[int]:
    out: list[int] = []
    for value in (minimum, 2 * minimum, max(16, 4 * minimum), STEP_LIMIT_CEILING):
        if value >= minimum and value not in out:
            out.append(value)
    return out


# ---------------------------------------------------------------------------
# Predicted closing bounds, counted separately before the orbit is run.
# These are the verifier's own copies of the declared rules.
# ---------------------------------------------------------------------------

CLOSING_BOUND_RULES = {
    "Bulgarian solitaire n=6 from (6,)": ("bulgarian", None, None, None),
    "Bulgarian solitaire n=7 from (7,)": ("bulgarian", None, None, None),
    "Order of 2 mod 243 from x=1": ("modular-multiply", 243, 2, None),
    "Five-arm rotation by 72 degrees from arm 0": ("modular-add", 5, 1, None),
    "Ducci on (1, 2, 3, 4)": ("ducci", None, None, None),
}


def closing_bound_declaration(name: str) -> dict[str, Any]:
    kind, modulus, operand, tighter = CLOSING_BOUND_RULES[name]
    return {"kind": kind, "modulus": modulus, "operand": operand, "tighter": tighter}


def recompute_closing_bound(declared: Any, start: Any) -> dict[str, Any]:
    """Count a finite invariant set from a declared rule and start."""
    import math

    def integer(v: Any) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    if not isinstance(declared, dict) or set(declared) != {"kind", "modulus", "operand", "tighter"}:
        raise ValueError("malformed declared rule")
    kind = declared["kind"]
    modulus = declared["modulus"]
    operand = declared["operand"]
    tighter = declared["tighter"]
    if isinstance(start, list):
        start = tuple(start)
    permitted = {
        "bulgarian": (None,),
        "modular-multiply": (None, "gcd-class"),
        "modular-add": (None, "additive-subgroup"),
        "ducci": (None, "difference-range"),
    }
    if not isinstance(kind, str) or kind not in permitted or tighter not in permitted[kind]:
        raise ValueError("unknown declared rule or tighter bound")

    if kind in ("modular-multiply", "modular-add"):
        if not integer(modulus) or modulus < 1 or not integer(operand):
            raise ValueError("invalid modular parameters")
        if not integer(start) or start < 0 or start >= modulus:
            raise ValueError("invalid modular start")
        residues = range(modulus)
        number = len(residues)
        derivation = "%d residues modulo %d" % (number, modulus)
        if tighter == "gcd-class":
            if math.gcd(operand, modulus) != 1:
                raise ValueError("multiplier is not coprime to the modulus")
            common = math.gcd(start, modulus)
            number = len([x for x in residues if math.gcd(x, modulus) == common])
            derivation = "%d residues modulo %d with gcd %d" % (number, modulus, common)
        elif tighter == "additive-subgroup":
            divisor = math.gcd(operand, modulus)
            number, remainder = divmod(modulus, divisor)
            derivation = "%d / gcd(%d, %d) = %d residues in the additive subgroup coset" % (
                modulus, operand, modulus, number)
    else:
        if modulus is not None or operand is not None:
            raise ValueError("unexpected modular parameters")
        if (not isinstance(start, tuple) or len(start) == 0
                or any((not integer(v)) or v < 0 for v in start)):
            raise ValueError("invalid tuple start")
        if kind == "bulgarian":
            if 0 in start or tuple(sorted(start))[::-1] != start:
                raise ValueError("invalid Bulgarian start")
            n = sum(start)
            # Count partitions by their largest permitted part.
            previous = [1] + [0] * n
            for largest in range(1, n + 1):
                current = list(previous)
                for total in range(largest, n + 1):
                    current[total] += current[total - largest]
                previous = current
            number = previous[n]
            derivation = "p(%d) = %d integer partitions of %d" % (n, number, n)
        else:
            width = len(start)
            largest = max(start)

            def cube(top: int) -> int:
                value = 1
                for _ in range(width):
                    value *= top + 1
                return value

            number = cube(largest)
            derivation = "(%d + 1)^%d = %d tuples with entries in 0..%d" % (
                largest, width, number, largest)
            if tighter == "difference-range":
                span = largest - min(start)
                outside = int(not all(v <= span for v in start))
                candidate = cube(span) + outside
                if candidate < number:
                    number = candidate
                    derivation = "(%d + 1)^%d + %d = %d difference-range tuples and start" % (
                        span, width, outside, number)
    return {
        "declared_rule": dict(declared),
        "start": list(start) if isinstance(start, tuple) else start,
        "predicted_closing_bound": number,
        "bound_derivation": derivation,
    }


def recompute_prediction_status(minimum: Any, bound: Any) -> str:
    if type(minimum) is not int or type(bound) is not int:
        return "falsified"
    if bound < 1 or minimum < 1 or minimum > bound:
        return "falsified"
    return "not-yet-falsified"


def declared_order_step(declared: dict[str, Any], state: Any) -> Any:
    kind = declared["kind"]
    if kind == "bulgarian":
        return step_bulgarian(state)
    if kind == "modular-multiply":
        return (state * declared["operand"]) % declared["modulus"]
    if kind == "modular-add":
        return (state + declared["operand"]) % declared["modulus"]
    if kind == "ducci":
        return step_ducci(state)
    raise ValueError("unknown declared rule")


def recompute_step_limit_record() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    predicted = {
        name: recompute_closing_bound(closing_bound_declaration(name), start)
        for name, start, _step, _mu, _lam in ORDER_EXAMPLES
    }
    for name, start, step, mu, lam in ORDER_EXAMPLES:
        def declared_step(state: Any, _name: str = name) -> Any:
            return declared_order_step(closing_bound_declaration(_name), state)

        step = declared_step
        preperiod, period = floyd_closure(start, step)
        minimum = preperiod + period
        below = floyd_budget_run(start, step, minimum - 1)
        runs = [floyd_budget_run(start, step, limit) for limit in step_limits_above(minimum)]
        ref = (runs[0]["preperiod"], runs[0]["period"], runs[0]["orbit_sha256"])
        status = recompute_prediction_status(minimum, predicted[name]["predicted_closing_bound"])
        out[name] = {
            **predicted[name],
            "prediction_status": status,
            "claim_pair": (mu, lam),
            "preperiod": preperiod,
            "period": period,
            "min_closing_steps": minimum,
            "below_min": {k: below[k] for k in (
                "max_steps", "closed", "status", "budget_exhausted", "steps_taken",
                "preperiod", "period")},
            "at_min_closes": floyd_budget_run(start, step, minimum)["closed"],
            "runs": runs,
            "invariant": all(
                run["closed"] and (run["preperiod"], run["period"], run["orbit_sha256"]) == ref
                for run in runs
            ),
            "orbit_sha256": ref[2],
        }
        out[name]["ok"] = bool(
            (preperiod, period) == (mu, lam)
            and not below["closed"]
            and below["status"] == "not_closed_within_budget"
            and out[name]["at_min_closes"]
            and out[name]["invariant"]
            and status == "not-yet-falsified"
        )
    return out


def check_step_limit_independence(pack_side: Path = HERE) -> Checks:
    ch = Checks("order")
    code, out = run_target(("residual_dual_order.py", "--step-limit-independence", "--json"), pack_side)
    ch.expect("C01", "step-limit independence: residual_dual_order.py exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C01", "step-limit independence: printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict) or not isinstance(printed.get("examples"), list):
        ch.fail("C01", "step-limit independence: printed record shape", "unexpected shape")
        return ch
    ch.expect("C01", "step-limit independence: printed format label",
              printed.get("format"), STEP_LIMIT_FORMAT)
    ch.expect("C01", "step-limit independence: printed record ok", printed.get("ok"), True)
    rows = {}
    for row in printed["examples"]:
        if isinstance(row, dict) and isinstance(row.get("name"), str):
            rows[row["name"]] = row
    own = recompute_step_limit_record()
    ch.expect("C01", "step-limit independence: printed example names",
              sorted(rows), sorted(own))
    ch.expect("C01", "step-limit independence: printed row count",
              len(printed["examples"]), len(own))
    for name, mine in own.items():
        ch.expect("C01", name + ": step-limit independence recomputed record ok", mine["ok"], True)
        row = rows.get(name)
        if row is None:
            ch.fail("C01", name + ": step-limit independence row printed", "row missing")
            continue
        try:
            from_record = recompute_closing_bound(row.get("declared_rule"), row.get("start"))
        except (ValueError, TypeError) as exc:
            ch.fail("C01", name + ": predicted closing bound derived from printed declaration", str(exc))
        else:
            ch.expect("C01", name + ": predicted closing bound derived from printed declaration",
                      canon([row.get("predicted_closing_bound"), row.get("bound_derivation")]),
                      canon([from_record["predicted_closing_bound"], from_record["bound_derivation"]]))
        ch.expect("C01", name + ": min_closing_steps within recomputed predicted closing bound",
                  recompute_prediction_status(row.get("min_closing_steps"),
                                              mine["predicted_closing_bound"]),
                  "not-yet-falsified")
        for key in ("declared_rule", "start", "predicted_closing_bound", "bound_derivation",
                    "prediction_status"):
            present = key in row
            ch.expect("C01", name + ": step-limit independence printed " + key + " equals recomputed",
                      canon(row.get(key)) if present else None,
                      canon(mine[key]))
        for key in ("preperiod", "period", "min_closing_steps", "below_min", "at_min_closes",
                    "runs", "invariant", "orbit_sha256", "ok"):
            ch.expect("C01", name + ": step-limit independence printed " + key + " equals recomputed",
                      row.get(key), mine[key])
    return ch



# ---------------------------------------------------------------------------
# (d) Open-row residual structure, recomputed from the CSV and the ledger spec
# ---------------------------------------------------------------------------

OPEN_ROW_FORMAT = "pack-side.open-row-residual-structure.v0"
OPEN_ROW_BOUND = 100000
OPEN_ROW_DETECTORS = ("det_binary", "det_local", "det_pair", "det_affine", "det_resolution")


def _median_exact(values: list[int]) -> Any:
    ordered = sorted(values)
    n = len(ordered)
    if n % 2:
        return ordered[n // 2]
    total = ordered[n // 2 - 1] + ordered[n // 2]
    return total // 2 if total % 2 == 0 else total / 2


def _fraction_text(num: int, den: int) -> str:
    a, b = num, den
    while b:
        a, b = b, a % b
    return "%d/%d" % (num // a, den // a)


def _count_text(values: list[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[str(v)] = out.get(str(v), 0) + 1
    return {k: out[k] for k in sorted(out)}


def recompute_open_rows(ledger: Path = LEDGER) -> dict[str, Any]:
    """Open rows of the ledger under the ledger spec, partitioned independently."""
    rows = read_ledger(ledger)
    records = ledger_inputs(rows)
    res = evaluate(records, LEDGER_SPEC, ())
    open_keys = sorted(e["key"] for e in res["residual"] if e["state"] == "open")
    residual_by_key = {e["key"]: e for e in res["residual"]}
    by_key = {r["instance"]: r for r in rows}
    names = [c["name"] for c in LEDGER_SPEC["clauses"]]
    steps = {s["key"]: s for s in res["steps"]}
    open_rows = []
    for key in open_keys:
        r = by_key[key]
        values = {c["name"]: c["value"] for c in steps[key]["clauses"]}
        e = residual_by_key[key]
        open_rows.append({
            "instance": key,
            "family": r["family"],
            "path": r["path"],
            "fallback_charge": r["fallback_charge"],
            "charge_over_bound": _fraction_text(r["fallback_charge"], OPEN_ROW_BOUND),
            "oracle": r["oracle"],
            "agree": r["agree"],
            "status": r["status"],
            "detectors": {d: r[d] for d in OPEN_ROW_DETECTORS},
            "residual_program": {"pending": list(e["pending"]), "then": e["then"]},
            "clause_values": values,
            "reachability_signature": [values[n] for n in names],
        })
    families = []
    for fam in sorted({r["family"] for r in open_rows}):
        members = [r for r in open_rows if r["family"] == fam]
        charges = [r["fallback_charge"] for r in members]
        families.append({
            "family": fam,
            "open_rows": len(members),
            "charge_min": min(charges),
            "charge_median": _median_exact(charges),
            "charge_max": max(charges),
            "charge_sum": sum(charges),
            "charge_over_bound_min": _fraction_text(min(charges), OPEN_ROW_BOUND),
            "charge_over_bound_max": _fraction_text(max(charges), OPEN_ROW_BOUND),
            "path": _count_text([r["path"] for r in members]),
            "status": _count_text([r["status"] for r in members]),
            "oracle": _count_text([r["oracle"] for r in members]),
            "agree": _count_text([r["agree"] for r in members]),
            "detector_hits": {d: sum(r["detectors"][d] for r in members) for d in OPEN_ROW_DETECTORS},
            "instances": [r["instance"] for r in members],
        })
    reach = []
    for n in names:
        if n in res["shadowed"]:
            kind = "shadowed"
        elif n in res["unmatched"]:
            kind = "unmatched"
        else:
            kind = "decides-other-rows"
        reach.append({
            "clause": n,
            "specializer_residual": kind,
            "on_open_rows": _count_text([r["clause_values"][n] for r in open_rows]),
        })
    signatures = []
    for sig in sorted({tuple(r["reachability_signature"]) for r in open_rows}):
        members = [r for r in open_rows if tuple(r["reachability_signature"]) == sig]
        shared: dict[str, Any] = {}
        for field in ("path", "status", "agree"):
            vals = sorted({str(r[field]) for r in members})
            if len(vals) == 1:
                shared[field] = vals[0]
        if all(r["detectors"][d] == 0 for r in members for d in OPEN_ROW_DETECTORS):
            shared["detectors"] = "all zero"
        charges = [r["fallback_charge"] for r in members]
        signatures.append({
            "signature": dict(zip(names, sig)),
            "open_rows": len(members),
            "families": _count_text([r["family"] for r in members]),
            "fields_same_on_every_row": shared,
            "charge_min": min(charges),
            "charge_max": max(charges),
            "charge_above_bound_on_every_row": all(c > OPEN_ROW_BOUND for c in charges),
            "empty_residual_program_on_every_row": all(
                r["residual_program"] == {"pending": [], "then": None} for r in members),
        })
    return {
        "format": OPEN_ROW_FORMAT,
        "ok": True,
        "declared_bound": OPEN_ROW_BOUND,
        "rows": res["n_rows"],
        "closed": res["n_closed"],
        "held": res["n_held"],
        "open": res["n_open"],
        "open_charge_sum": sum(r["fallback_charge"] for r in open_rows),
        "specializer_residual": {"shadowed": list(res["shadowed"]), "unmatched": list(res["unmatched"])},
        "families": families,
        "clause_reachability": reach,
        "reachability_signatures": signatures,
        "open_rows": open_rows,
    }


OPEN_ROW_RECORDED_FAMILIES = {
    "mod3-tseitin/unbalanced": 4,
    "random3sat/4.26": 22,
    "suffix/drop-clause": 10,
    "suffix/flip-literal": 10,
    "suffix/rename-to-fresh": 10,
}


def check_open_rows(pack_side: Path = HERE, ledger: Path = LEDGER) -> Checks:
    ch = Checks("open-rows")
    try:
        mine = recompute_open_rows(ledger)
    except PackVerifyError as exc:
        ch.fail("C22", "ledger readable", str(exc))
        return ch
    ch.expect("C22", "recomputed open rows", mine["open"], 56)
    ch.expect("C22", "recomputed rows, closed, held", (mine["rows"], mine["closed"], mine["held"]),
              (97, 41, 0))
    ch.expect("C22", "recomputed open rows by family",
              {f["family"]: f["open_rows"] for f in mine["families"]}, OPEN_ROW_RECORDED_FAMILIES)
    ch.expect("C22", "recomputed open charge sum", mine["open_charge_sum"], 240898596)
    code, out = run_target(("open_row_residual_structure.py", "--json"), pack_side)
    ch.expect("C22", "open_row_residual_structure.py exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C22", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C22", "printed record shape", "unexpected shape")
        return ch
    for key in ("format", "ok", "declared_bound", "rows", "closed", "held", "open",
                "open_charge_sum", "specializer_residual", "families", "clause_reachability",
                "reachability_signatures", "open_rows"):
        ch.expect("C22", "printed " + key + " equals recomputed", printed.get(key), mine[key])
    code, text = run_target(("open_row_residual_structure.py",), pack_side)
    ch.expect("C22", "open_row_residual_structure.py text exit code", code, 0)
    ch.expect("C22", "text report states rows and open count",
              "rows: 97  closed: 41  held: 0  open: 56" in text, True)
    for fam, n in OPEN_ROW_RECORDED_FAMILIES.items():
        ch.expect("C22", "text report lists family " + fam,
                  any(line.strip().startswith(fam + "  %d  " % n) for line in text.splitlines()), True)
    return ch

# ---------------------------------------------------------------------------
# (e) Prefix-baseline attribution, recomputed from the CSV, the ledger spec,
#     and a separate copy of the six recorded prefix-only baselines
# ---------------------------------------------------------------------------

PREFIX_FORMAT = "pack-side.prefix-baseline-attribution.v0"
PREFIX_BASELINES_RECORDED = (
    ("prefix-only-n20-ov0", 85, "UNSAT", "UNSAT", 167659),
    ("prefix-only-n20-ov4", 85, "UNSAT", "UNSAT", 54033),
    ("prefix-only-n30-ov0", 128, "SAT", "SAT", 156292),
    ("prefix-only-n30-ov4", 128, "UNSAT", "UNSAT", 669141),
    ("prefix-only-n40-ov0", 170, "SAT", "SAT", 441800),
    ("prefix-only-n40-ov4", 170, "UNSAT", "UNSAT", 2771003),
)
PREFIX_PROVENANCE = {
    "recorded": "2026-12-08",
    "solver_source": "zizorobotics/pvsnp @ 070b971",
    "record": "prefix-only-2026-12-08-070b971.txt",
    "taken_as": "taken as recorded; no solver was rerun",
}
PREFIX_FAMILIES = ("suffix/flip-literal", "suffix/drop-clause", "suffix/rename-to-fresh")
PREFIX_INSTANCE = re.compile(r"^suffix-(flip|drop|rename)-(n\d+-ov\d)-(\d+)$")
PREFIX_BUCKETS = ("prefix_attributed", "prefix_plus_suffix_excess", "closed")


def recompute_prefix_baseline(ledger: Path = LEDGER) -> dict[str, Any]:
    rows = read_ledger(ledger)
    res = evaluate(ledger_inputs(rows), LEDGER_SPEC, ())
    outcome = {st["key"]: st["outcome"] for st in res["steps"]}
    base: dict[str, dict[str, Any]] = {}
    for name, clauses, oracle, solver, charge in PREFIX_BASELINES_RECORDED:
        group = name[len("prefix-only-"):]
        base[group] = {"name": name, "group": group, "clauses": clauses, "oracle": oracle,
                       "solver": solver, "fallback_charge": charge}
    suffix_rows = []
    for row in rows:
        if row["family"] not in PREFIX_FAMILIES:
            continue
        m = PREFIX_INSTANCE.match(row["instance"])
        if not m or m.group(2) not in base:
            raise PackVerifyError("unexpected suffix instance " + row["instance"])
        group = m.group(2)
        b = base[group]["fallback_charge"]
        c = row["fallback_charge"]
        diff = c - b
        is_open = outcome[row["instance"]] == "open"
        if not is_open:
            bucket = "closed"
        elif diff == 0:
            bucket = "prefix_attributed"
        elif diff > 0:
            bucket = "prefix_plus_suffix_excess"
        else:
            raise PackVerifyError("open suffix row below its baseline " + row["instance"])
        suffix_rows.append({
            "instance": row["instance"],
            "family": row["family"],
            "group": group,
            "perturbation": m.group(1),
            "prefix_baseline_charge": b,
            "row_charge": c,
            "diff": diff,
            "ratio": _fraction_text(c, b),
            "open_or_closed": "open" if is_open else "closed",
            "attribution": bucket,
        })
    open_suffix = [r for r in suffix_rows if r["open_or_closed"] == "open"]
    counts = {b: sum(1 for r in suffix_rows if r["attribution"] == b) for b in PREFIX_BUCKETS}
    groups = []
    for group in base:
        members = [r for r in suffix_rows if r["group"] == group]
        pairs = sorted({(r["row_charge"], r["prefix_baseline_charge"]) for r in members},
                       key=lambda p: p[0] / p[1])
        groups.append({
            "group": group,
            "prefix_baseline_charge": base[group]["fallback_charge"],
            "rows": len(members),
            "open": sum(1 for r in members if r["open_or_closed"] == "open"),
            "closed": sum(1 for r in members if r["open_or_closed"] == "closed"),
            "prefix_attributed": sum(1 for r in members if r["attribution"] == "prefix_attributed"),
            "prefix_plus_suffix_excess": sum(
                1 for r in members if r["attribution"] == "prefix_plus_suffix_excess"),
            "diff_min": min((r["diff"] for r in members), default=None),
            "diff_max": max((r["diff"] for r in members), default=None),
            "ratio_min": _fraction_text(*pairs[0]) if pairs else None,
            "ratio_max": _fraction_text(*pairs[-1]) if pairs else None,
            "row_charges_identical_across_perturbations": len({r["row_charge"] for r in members}) == 1,
        })
    excess = sorted((r for r in suffix_rows if r["attribution"] == "prefix_plus_suffix_excess"),
                    key=lambda r: r["row_charge"] / r["prefix_baseline_charge"])
    open_all = sorted(e["key"] for e in res["residual"] if e["state"] == "open")
    open_suffix_expected = sorted(k for k in open_all
                                  if k.startswith("suffix-") and PREFIX_INSTANCE.match(k))
    problems = []
    if sum(counts.values()) != len(suffix_rows):
        problems.append("bucket counts do not add up to the perturbed-suffix rows")
    if counts["prefix_attributed"] + counts["prefix_plus_suffix_excess"] != len(open_suffix):
        problems.append("open buckets do not add up to the open suffix rows")
    if res["n_closed"] + res["n_held"] + res["n_open"] != res["n_rows"]:
        problems.append("closed, held and open do not add up to the rows")
    return {
        "format": PREFIX_FORMAT,
        "ok": not problems,
        "declared_bound": 100000,
        "rows": res["n_rows"],
        "closed": res["n_closed"],
        "held": res["n_held"],
        "open": res["n_open"],
        "baseline_provenance": dict(PREFIX_PROVENANCE),
        "prefix_baselines": [base[g] for g in base],
        "perturbed_suffix_rows": len(suffix_rows),
        "open_suffix_rows": len(open_suffix),
        "closed_suffix_rows": len(suffix_rows) - len(open_suffix),
        "attribution_counts": counts,
        "open_suffix_instances_match_open_rows": sorted(
            r["instance"] for r in open_suffix) == open_suffix_expected,
        "suffix_row_charge_sum": sum(r["row_charge"] for r in suffix_rows),
        "suffix_baseline_charge_sum": sum(r["prefix_baseline_charge"] for r in suffix_rows),
        "excess_sum": sum(r["diff"] for r in excess),
        "excess_ratio_min": excess[0]["ratio"] if excess else None,
        "excess_ratio_max": excess[-1]["ratio"] if excess else None,
        "groups": groups,
        "suffix_rows": suffix_rows,
    }


PREFIX_RECORDED_COUNTS = {"prefix_attributed": 18, "prefix_plus_suffix_excess": 12, "closed": 6}


def check_prefix_baseline(pack_side: Path = HERE, ledger: Path = LEDGER) -> Checks:
    ch = Checks("prefix-baseline")
    try:
        mine = recompute_prefix_baseline(ledger)
    except PackVerifyError as exc:
        ch.fail("C23", "ledger readable", str(exc))
        return ch
    ch.expect("C23", "recomputed rows, closed, held, open",
              (mine["rows"], mine["closed"], mine["held"], mine["open"]), (97, 41, 0, 56))
    ch.expect("C23", "recomputed perturbed suffix rows, open, closed",
              (mine["perturbed_suffix_rows"], mine["open_suffix_rows"], mine["closed_suffix_rows"]),
              (36, 30, 6))
    ch.expect("C23", "recomputed attribution counts", mine["attribution_counts"],
              PREFIX_RECORDED_COUNTS)
    ch.expect("C23", "recomputed open suffix rows are open rows",
              mine["open_suffix_instances_match_open_rows"], True)
    ch.expect("C23", "recomputed excess ratio range",
              (mine["excess_ratio_min"], mine["excess_ratio_max"]),
              ("902423/669141", "90281/60831"))
    code, out = run_target(("prefix_baseline_attribution.py", "--json"), pack_side)
    ch.expect("C23", "prefix_baseline_attribution.py exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C23", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C23", "printed record shape", "unexpected shape")
        return ch
    for key in ("format", "ok", "declared_bound", "rows", "closed", "held", "open",
                "baseline_provenance", "prefix_baselines", "perturbed_suffix_rows",
                "open_suffix_rows", "closed_suffix_rows", "attribution_counts",
                "open_suffix_instances_match_open_rows", "suffix_row_charge_sum",
                "suffix_baseline_charge_sum", "excess_sum", "excess_ratio_min",
                "excess_ratio_max", "groups", "suffix_rows"):
        ch.expect("C23", "printed " + key + " equals recomputed", printed.get(key), mine[key])
    code, text = run_target(("prefix_baseline_attribution.py",), pack_side)
    ch.expect("C23", "prefix_baseline_attribution.py text exit code", code, 0)
    ch.expect("C23", "text report states suffix rows and open count",
              "perturbed suffix rows: 36  open: 30  closed: 6" in text, True)
    ch.expect("C23", "text report states attribution counts",
              "attribution: prefix_attributed 18  prefix_plus_suffix_excess 12  closed 6" in text,
              True)
    ch.expect("C23", "text report states excess ratio range",
              "excess ratio range: 902423/669141 .. 90281/60831" in text, True)
    return ch

# ---------------------------------------------------------------------------
# (f) Second-pass specialization, recomputed in lockstep from the CSV, the
#     receipts, and the rule-set specs
# ---------------------------------------------------------------------------

SECOND_PASS_FORMAT = "pack-side.second-pass-specialization.v0"
SECOND_PASS_UNCOVERED = (
    ("ledger_csv_reading",
     "the ledger CSV is read by residual_ledger.load_ledger before either rule set runs"),
    ("receipt_file_reading",
     "the recorded receipts are read by residual_dual_specialize.load_receipts"),
    ("rule_table_parsing",
     "both rule sets are built in Python by ledger_136_rules and receipt_v0_rules"),
    ("python_runtime_and_stdlib",
     "both evaluations run on the same Python interpreter and standard library"),
    ("report_rendering",
     "the text and JSON rendering of this record is not compared"),
    ("upstream_solver_execution",
     "the solver that produced the ledger rows is not rerun or checked here"),
)


def _sp_classify(records: dict[str, dict[str, Any]], clauses: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(records):
        rec = records[key]
        values = {c["name"]: clause_holds(c, rec, frozenset()) for c in clauses}
        pending: list[str] = []
        decided = None
        for c in clauses:
            v = values[c["name"]]
            if v is False:
                continue
            if v == UNKNOWN:
                pending.append(c["name"])
                continue
            decided = c
            break
        if decided is not None and not pending:
            outcome = "closed" if decided["verdict"] == "close" else "held"
            out[key] = {"outcome": outcome, "decided_by": decided["name"], "pending": [], "then": None}
        else:
            out[key] = {"outcome": "open", "decided_by": None, "pending": list(pending),
                        "then": decided["name"] if decided else None}
    return out


def _sp_usage(records: dict[str, dict[str, Any]], clauses: list[dict[str, Any]],
              dropped: list[str]) -> dict[str, Any]:
    res = evaluate(records, {"clauses": clauses}, ())
    fired = {n: k for n, k in res["fired"]}
    shadowed = list(res["shadowed"])
    unmatched = list(res["unmatched"])
    return {
        "n_clauses": len(clauses),
        "active": [c["name"] for c in clauses if fired[c["name"]] > 0],
        "shadowed": shadowed,
        "unmatched": unmatched,
        "undecidable": [n for n, _ in res["undecidable"]],
        "dropped": list(dropped),
        "fired": {c["name"]: fired[c["name"]] for c in clauses},
        "rules_sha256": sha_obj(clauses),
    }


def _sp_counts(cls: dict[str, dict[str, Any]]) -> dict[str, int]:
    return {k: sum(1 for v in cls.values() if v["outcome"] == k) for k in ("closed", "held", "open")}


def _sp_equivalence(records: dict[str, dict[str, Any]], original: list[dict[str, Any]],
                    specialized: list[dict[str, Any]]) -> dict[str, Any]:
    a = _sp_classify(records, original)
    b = _sp_classify(records, specialized)
    rows = []
    mismatches = 0
    for key in sorted(a):
        same_outcome = a[key]["outcome"] == b[key]["outcome"]
        same_clause = (a[key]["decided_by"], a[key]["pending"], a[key]["then"]) == (
            b[key]["decided_by"], b[key]["pending"], b[key]["then"])
        same_bytes = canon(a[key]) == canon(b[key])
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
    ca, cb = _sp_counts(a), _sp_counts(b)
    return {
        "rows": len(rows),
        "equivalent_rows": len(rows) - mismatches,
        "mismatches": mismatches,
        "counts_original": ca,
        "counts_specialized": cb,
        "counts_identical": ca == cb,
        "byte_identical_classification": canon(a) == canon(b),
        "equivalent": mismatches == 0 and ca == cb and canon(a) == canon(b),
        "per_row": rows,
    }


def _sp_rule_set(name: str, records: dict[str, dict[str, Any]],
                 clauses: list[dict[str, Any]]) -> dict[str, Any]:
    u1 = _sp_usage(records, clauses, [])
    drop1 = [c["name"] for c in clauses if c["name"] in set(u1["shadowed"]) | set(u1["unmatched"])]
    residual1 = [c for c in clauses if c["name"] not in drop1]
    u2 = _sp_usage(records, residual1, drop1)
    drop2 = [c["name"] for c in residual1 if c["name"] in set(u2["shadowed"]) | set(u2["unmatched"])]
    residual2 = [c for c in residual1 if c["name"] not in drop2]
    names1 = [c["name"] for c in residual1]
    names2 = [c["name"] for c in residual2]
    fixpoint = names1 == names2 and not drop2
    return {
        "rule_set": name,
        "original_clauses": [c["name"] for c in clauses],
        "original_clause_count": len(clauses),
        "pass_1": u1,
        "specialized_residual_rule_set": names1,
        "pass_1_clause_count": len(names1),
        "pass_2": u2,
        "pass_2_residual_rule_set": names2,
        "pass_2_clause_count": len(names2),
        "pass_2_dropped": drop2,
        "fixpoint": fixpoint,
        "pass_2_changes_residual": not fixpoint,
        "equivalence": _sp_equivalence(records, clauses, residual1),
    }


def recompute_second_pass(ledger: Path = LEDGER, receipts: Path = RECEIPTS) -> dict[str, Any]:
    rows = read_ledger(ledger)
    led = _sp_rule_set("ledger_136_rules(100000)", ledger_inputs(rows), LEDGER_SPEC["clauses"])
    rcp = _sp_rule_set("receipt_v0_rules()", read_receipts(receipts), RECEIPT_SPEC["clauses"])
    problems = []
    for part in (led, rcp):
        if not part["equivalence"]["equivalent"]:
            problems.append("%s: original and specialized rule sets are not equivalent"
                            % part["rule_set"])
        if not part["fixpoint"]:
            problems.append("%s: pass 2 changes the residual rule set" % part["rule_set"])
    uncovered = [{"stage": a, "why": b} for a, b in SECOND_PASS_UNCOVERED]
    if not uncovered:
        problems.append("uncovered_stages is empty")
    return {
        "format": SECOND_PASS_FORMAT,
        "ok": not problems,
        "problems": problems,
        "declared_bound": 100000,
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
        "uncovered_stages": uncovered,
        "uncovered_stages_note": "the equivalence records cover only the evaluation of the two "
                                 "rule sets on the recorded inputs; the stages listed here are "
                                 "not covered",
    }


def check_second_pass(pack_side: Path = HERE, ledger: Path = LEDGER,
                      receipts: Path = RECEIPTS) -> Checks:
    ch = Checks("second-pass")
    try:
        mine = recompute_second_pass(ledger, receipts)
    except PackVerifyError as exc:
        ch.fail("C24", "inputs readable", str(exc))
        return ch
    s = mine["equivalence_summary"]
    ch.expect("C24", "recomputed ledger equivalence",
              (s["ledger_equivalent_rows"], s["ledger_rows"], s["ledger_mismatches"]), (97, 97, 0))
    ch.expect("C24", "recomputed receipt equivalence",
              (s["receipts_equivalent"], s["receipts"], s["receipt_mismatches"]), (6, 6, 0))
    ch.expect("C24", "recomputed ledger clause counts original, pass 1, pass 2",
              (mine["ledger"]["original_clause_count"], mine["ledger"]["pass_1_clause_count"],
               mine["ledger"]["pass_2_clause_count"]), (7, 2, 2))
    ch.expect("C24", "recomputed receipt clause counts original, pass 1, pass 2",
              (mine["receipts"]["original_clause_count"], mine["receipts"]["pass_1_clause_count"],
               mine["receipts"]["pass_2_clause_count"]), (6, 2, 2))
    ch.expect("C24", "recomputed fixpoint on both rule sets", mine["fixpoint_both"], True)
    ch.expect("C24", "declared uncovered stages non-empty", len(mine["uncovered_stages"]) > 0, True)
    code, out = run_target(("second_pass_specialization.py", "--json"), pack_side)
    ch.expect("C24", "second_pass_specialization.py exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C24", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C24", "printed record shape", "unexpected shape")
        return ch
    ch.expect("C24", "printed format", printed.get("format"), SECOND_PASS_FORMAT)
    for key in ("ok", "problems", "declared_bound", "ledger", "receipts", "equivalence_summary",
                "fixpoint_both", "uncovered_stages", "uncovered_stages_note"):
        ch.expect("C24", "printed " + key + " equals recomputed", printed.get(key), mine[key])
    for key in ("ledger", "receipts"):
        p = printed.get(key) if isinstance(printed.get(key), dict) else {}
        m = mine[key]
        for field in ("pass_1", "pass_2", "specialized_residual_rule_set", "fixpoint",
                      "pass_2_dropped"):
            ch.expect("C24", "lockstep " + key + " " + field,
                      p.get(field), m[field])
        pe = p.get("equivalence") if isinstance(p.get("equivalence"), dict) else {}
        ch.expect("C24", "lockstep " + key + " per-row classification",
                  pe.get("per_row"), m["equivalence"]["per_row"])
    stages = printed.get("uncovered_stages")
    ch.expect("C24", "printed uncovered_stages non-empty",
              isinstance(stages, list) and len(stages) > 0, True)
    ch.expect("C24", "printed uncovered_stages match declared boundary",
              [x.get("stage") for x in stages] if isinstance(stages, list) else None,
              [a for a, _ in SECOND_PASS_UNCOVERED])
    code, text = run_target(("second_pass_specialization.py", "--verify"), pack_side)
    ch.expect("C24", "second_pass_specialization.py --verify exit code", code, 0)
    ch.expect("C24", "text report states equivalence summary",
              "equivalence summary: ledger 97/97 equivalent, mismatches 0; receipts 6/6 "
              "equivalent, mismatches 0" in text, True)
    ch.expect("C24", "text report states fixpoint", "fixpoint on both rule sets: True" in text, True)
    ch.expect("C24", "text report states verify ok", "verify: ok" in text, True)
    ch.expect("C24", "text report lists every uncovered stage",
              all(any(line.strip().startswith(a + ":") for line in text.splitlines())
                  for a, _ in SECOND_PASS_UNCOVERED), True)
    return ch

# ---------------------------------------------------------------------------
# (g) recorded-receipt residual
# ---------------------------------------------------------------------------

RR_FORMAT = "pack-side.recorded-receipt-residual.v0"
RR_SCHEMA_KEYS = frozenset({
    "schema", "file", "thesis", "y_shape", "FACE_BUNDLE", "PAIR", "SINK",
    "R_event", "R_event_gate", "ness", "seed", "holonomy_mean", "holonomy_rms",
    "coupling", "theta_dot", "load_final", "load_floor", "contain_E_end",
    "final_global_E", "final_ema", "gate_frac_on", "y0_mean", "nfev", "success",
    "pump_live", "Qstar", "center",
})
RR_TARGETS = ("hold-run-not-successful", "close-pump-live", "hold-load-above-soft-threshold")
RR_ABSENT_KEYS = ("Qstar", "center")
RR_UNCOVERED = (
    ("receipt_file_reading",
     "the recorded receipts are read as JSON lines before any clause is evaluated"),
    ("receipt_transcription",
     "each recorded receipt is a transcription of a printed kernel receipt, which is not rechecked"),
    ("rule_table_parsing",
     "the receipt rule set is restated here as a declared table"),
    ("schema_text_reading",
     "the schema key list is restated here from receipt.schema.md and the schema text is not parsed"),
    ("python_runtime_and_stdlib",
     "the evaluation runs on the Python interpreter and standard library"),
    ("report_rendering",
     "the text and JSON rendering of this record is not compared"),
    ("upstream_solver_execution",
     "the kernel runs that printed the receipts are not rerun or checked here"),
)
RR_VERDICT_FALSE = (
    "the three unmatched clauses are decidable on every recorded receipt and false "
    "because the recorded values do not satisfy them; no needed field is absent, so "
    "the non-match is neither a schema gap nor a recording gap"
)


def _rr_atom(field: str, op: str, want: Any, rec: dict[str, Any]) -> str:
    if field not in rec:
        return "unknown"
    have = rec[field]
    if op == "==":
        ok = have == want and _type_name(have) == _type_name(want)
    elif op == ">":
        ok = have > want
    else:
        raise PackVerifyError("unsupported operator %r" % op)
    return "true" if ok else "false"


def _rr_clause(clause: dict[str, Any], rec: dict[str, Any]) -> str:
    vals = [_rr_atom(a["field"], a["op"], a["value"], rec) for a in clause["atoms"]]
    if "false" in vals:
        return "false"
    if "unknown" in vals:
        return "unknown"
    return "true"


def _rr_decision(rec: dict[str, Any]) -> tuple[str, str | None]:
    pending = False
    for c in RECEIPT_SPEC["clauses"]:
        v = _rr_clause(c, rec)
        if v == "false":
            continue
        if v == "unknown":
            pending = True
            continue
        if pending:
            return "open", None
        return ("closed" if c["verdict"] == "close" else "held"), c["name"]
    return ("held" if pending else "open"), None


def recompute_recorded_receipt_residual(receipts: Path = RECEIPTS) -> dict[str, Any]:
    items = list(read_receipts(receipts).items())
    clauses = {c["name"]: c for c in RECEIPT_SPEC["clauses"]}
    usage = {c["name"]: {"true": 0, "false": 0, "unknown": 0} for c in RECEIPT_SPEC["clauses"]}
    per_receipt = []
    for key, rec in items:
        for c in RECEIPT_SPEC["clauses"]:
            usage[c["name"]][_rr_clause(c, rec)] += 1
        outcome, decided = _rr_decision(rec)
        rows = []
        for name in RR_TARGETS:
            c = clauses[name]
            fields = []
            for a in c["atoms"]:
                present = a["field"] in rec
                fields.append({
                    "field": a["field"],
                    "op": a["op"],
                    "expected": a["value"],
                    "in_schema": a["field"] in RR_SCHEMA_KEYS,
                    "present": present,
                    "recorded_value": rec[a["field"]] if present else None,
                    "atom_value": _rr_atom(a["field"], a["op"], a["value"], rec),
                })
            value = _rr_clause(c, rec)
            absent = [f for f in fields if not f["present"]]
            if not absent:
                gap = "none"
            elif any(not f["in_schema"] for f in absent):
                gap = "schema_gap"
            else:
                gap = "recording_gap"
            if value == "unknown":
                reason = gap
            elif value == "false":
                reason = "recorded_value_does_not_satisfy_clause"
            else:
                reason = "clause_matches"
            rows.append({
                "clause": name,
                "verdict": c["verdict"],
                "fields_needed": [f["field"] for f in fields],
                "fields": fields,
                "clause_value": value,
                "decidable": value != "unknown",
                "absence_gap": gap,
                "non_match_reason": reason,
            })
        per_receipt.append({
            "key": key,
            "keys_present": len(rec),
            "schema_keys_absent": sorted(RR_SCHEMA_KEYS - set(rec)),
            "outcome": outcome,
            "decided_by": decided,
            "clauses": rows,
        })
    n = len(items)
    unmatched = [c["name"] for c in RECEIPT_SPEC["clauses"]
                 if usage[c["name"]]["true"] == 0 and usage[c["name"]]["unknown"] == 0]
    pairs = [c for r in per_receipt for c in r["clauses"]]
    closed_by: dict[str, int] = {}
    for c in RECEIPT_SPEC["clauses"]:
        k = sum(1 for r in per_receipt if r["decided_by"] == c["name"])
        if c["verdict"] == "close" and k:
            closed_by[c["name"]] = k
    summary = {
        "receipts": n,
        "closed": sum(1 for r in per_receipt if r["outcome"] == "closed"),
        "held": sum(1 for r in per_receipt if r["outcome"] == "held"),
        "open": sum(1 for r in per_receipt if r["outcome"] == "open"),
        "closed_by": closed_by,
        "unmatched_clauses": unmatched,
        "target_clause_receipt_pairs": len(pairs),
        "pairs_decidable": sum(1 for c in pairs if c["decidable"]),
        "pairs_false": sum(1 for c in pairs if c["clause_value"] == "false"),
        "pairs_unknown": sum(1 for c in pairs if c["clause_value"] == "unknown"),
        "schema_gaps": sum(1 for c in pairs if c["absence_gap"] == "schema_gap"),
        "recording_gaps": sum(1 for c in pairs if c["absence_gap"] == "recording_gap"),
        "pairs_without_absence": sum(1 for c in pairs if c["absence_gap"] == "none"),
    }
    needed = sorted({a["field"] for name in RR_TARGETS for a in clauses[name]["atoms"]})
    uncovered = [{"stage": a, "why": b} for a, b in RR_UNCOVERED]
    problems = []
    if tuple(unmatched) != RR_TARGETS:
        problems.append("unmatched clauses differ from the three recorded clauses")
    if not uncovered:
        problems.append("uncovered_stages is empty")
    all_false = summary["pairs_unknown"] == 0 and summary["pairs_false"] == len(pairs)
    return {
        "format": RR_FORMAT,
        "ok": not problems,
        "problems": problems,
        "receipts_sha256": hashlib.sha256(receipts.read_bytes()).hexdigest(),
        "rule_order": [c["name"] for c in RECEIPT_SPEC["clauses"]],
        "target_clauses": [
            {"clause": name,
             "fields_needed": [a["field"] for a in clauses[name]["atoms"]],
             "atoms": [dict(a) for a in clauses[name]["atoms"]]}
            for name in RR_TARGETS
        ],
        "fields_needed_by_target_clauses": needed,
        "absent_schema_keys": {
            "keys": list(RR_ABSENT_KEYS),
            "absent_on_receipts": {k: sum(1 for _, rec in items if k not in rec) for k in RR_ABSENT_KEYS},
            "needed_by_target_clauses": [k for k in RR_ABSENT_KEYS if k in needed],
        },
        "clause_usage": usage,
        "per_receipt": per_receipt,
        "summary": summary,
        "verdict": RR_VERDICT_FALSE if all_false else
        "at least one target clause is not decided false on every recorded receipt",
        "uncovered_stages": uncovered,
        "uncovered_stages_note": "this record covers only the evaluation of the three clauses "
                                 "on the recorded receipts; the stages listed here are not covered",
    }


def check_recorded_receipt_residual(pack_side: Path = HERE, receipts: Path = RECEIPTS) -> Checks:
    ch = Checks("recorded-receipt-residual")
    try:
        mine = recompute_recorded_receipt_residual(receipts)
    except PackVerifyError as exc:
        ch.fail("C25", "inputs readable", str(exc))
        return ch
    s = mine["summary"]
    ch.expect("C25", "recomputed receipts closed, held, open",
              (s["receipts"], s["closed"], s["held"], s["open"]), (6, 6, 0, 0))
    ch.expect("C25", "recomputed unmatched clauses", tuple(s["unmatched_clauses"]), RR_TARGETS)
    ch.expect("C25", "recomputed target pairs, decidable, false",
              (s["target_clause_receipt_pairs"], s["pairs_decidable"], s["pairs_false"]), (18, 18, 18))
    ch.expect("C25", "recomputed schema gaps and recording gaps",
              (s["schema_gaps"], s["recording_gaps"], s["pairs_without_absence"]), (0, 0, 18))
    ch.expect("C25", "recomputed absent schema keys not needed by the three clauses",
              (mine["absent_schema_keys"]["absent_on_receipts"],
               mine["absent_schema_keys"]["needed_by_target_clauses"]),
              ({"Qstar": 6, "center": 6}, []))
    ch.expect("C25", "declared uncovered stages non-empty", len(mine["uncovered_stages"]) > 0, True)
    code, out = run_target(("recorded_receipt_residual.py", "--json"), pack_side)
    ch.expect("C25", "recorded_receipt_residual.py exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C25", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C25", "printed record shape", "unexpected shape")
        return ch
    ch.expect("C25", "printed format", printed.get("format"), RR_FORMAT)
    for key in ("ok", "problems", "receipts_sha256", "rule_order", "target_clauses",
                "fields_needed_by_target_clauses", "absent_schema_keys", "clause_usage",
                "per_receipt", "summary", "verdict", "uncovered_stages", "uncovered_stages_note"):
        ch.expect("C25", "printed " + key + " equals recomputed", printed.get(key), mine[key])
    stages = printed.get("uncovered_stages")
    ch.expect("C25", "printed uncovered_stages non-empty",
              isinstance(stages, list) and len(stages) > 0, True)
    ch.expect("C25", "printed uncovered_stages match declared boundary",
              [x.get("stage") for x in stages] if isinstance(stages, list) else None,
              [a for a, _ in RR_UNCOVERED])
    code, text = run_target(("recorded_receipt_residual.py", "--verify"), pack_side)
    ch.expect("C25", "recorded_receipt_residual.py --verify exit code", code, 0)
    ch.expect("C25", "text report states pair counts",
              "clause-receipt pairs: 18  decidable: 18  false: 18  unknown: 0" in text, True)
    ch.expect("C25", "text report states absence counts",
              "absence: schema gaps 0  recording gaps 0  no absence 18" in text, True)
    ch.expect("C25", "text report states verify ok", "verify: ok" in text, True)
    ch.expect("C25", "text report lists every uncovered stage",
              all(any(line.strip().startswith(a + ":") for line in text.splitlines())
                  for a, _ in RR_UNCOVERED), True)
    return ch


# ---------------------------------------------------------------------------
# (h) operand-order / unstated-hypothesis scan
# ---------------------------------------------------------------------------

OO_FORMAT = "pack-side.operand-order-hypothesis-scan.v0"
OO_BOUNDS = (50000, 100000, 200000, 1000000)
OO_LEDGER_DYNAMIC = ("agree", "status", "path", "fallback_charge", "det_resolution",
                     "det_binary", "det_local", "family")
OO_RECEIPT_DYNAMIC = ("thesis", "SINK", "success", "pump_live", "load_final", "R_event_gate")
OO_BASELINES = {
    "n20-ov0": 167659, "n20-ov4": 54033, "n30-ov0": 156292,
    "n30-ov4": 669141, "n40-ov0": 441800, "n40-ov4": 2771003,
}
OO_UNCOVERED = (
    ("ledger_csv_reading", "the ledger CSV is read before any record is recomputed"),
    ("receipt_file_reading",
     "the recorded receipts are read as JSON lines before any record is recomputed"),
    ("rule_table_parsing", "both rule sets are restated here as declared tables"),
    ("probe_selection",
     "only the listed bound, dynamic-column, and rule-order probes are tried"),
    ("orbit_step_limit_record",
     "the step-limit parameter of residual_dual_order.py is listed but not probed here"),
    ("python_runtime_and_stdlib",
     "the evaluation runs on the Python interpreter and standard library"),
    ("report_rendering", "the text and JSON rendering of this record is not compared"),
    ("upstream_solver_execution",
     "the solver that produced the ledger rows is not rerun or checked here"),
)
OO_RECORDS = [
    {"record": "residual_ledger.py", "declared_parameters": [],
     "note": "counts ledger columns; no bound, dynamic column, or rule order is declared"},
    {"record": "residual_dual_order.py", "declared_parameters": ["step limit"],
     "note": "the step-limit independence record lists the smallest step limit per worked example; not probed here"},
    {"record": "residual_dual_specialize.py (ledger)",
     "declared_parameters": ["bound", "dynamic columns", "rule order"],
     "note": "bound and dynamic columns change the closed/open partition; rule order changes the credited clause but not the closed set"},
    {"record": "residual_dual_specialize.py (receipts)",
     "declared_parameters": ["dynamic columns", "rule order"],
     "note": "no bound applies; dynamic columns can change the partition; rule order changes the credited clause but not the closed set"},
    {"record": "open_row_residual_structure.py", "declared_parameters": ["bound", "rule order"],
     "note": "the open-row family partition changes with the bound"},
    {"record": "prefix_baseline_attribution.py",
     "declared_parameters": ["bound", "rule order", "recorded prefix baselines"],
     "note": "which suffix rows are open depends on the bound; the attribution compares charges with the recorded baselines"},
    {"record": "second_pass_specialization.py", "declared_parameters": ["bound", "rule order"],
     "note": "inherits the ledger bound and both rule orders"},
    {"record": "recorded_receipt_residual.py",
     "declared_parameters": ["rule order", "soft threshold 0.15"],
     "note": "the soft threshold is the schema's own value for pump_live"},
]
OO_VERDICT = (
    "the open-row partition depends on the declared bound and on dynamic columns; "
    "rule order leaves the closed set unchanged on both rule sets but can change "
    "which clause is credited with closing a row"
)


def _oo_ledger_clauses(bound: int) -> list[dict[str, Any]]:
    out = []
    for c in LEDGER_SPEC["clauses"]:
        c2 = {"name": c["name"], "verdict": c["verdict"], "atoms": [dict(a) for a in c["atoms"]]}
        for a in c2["atoms"]:
            if c["name"] == "close-charge-within-bound" and a["field"] == "fallback_charge":
                a["value"] = bound
        out.append(c2)
    return out


def _oo_partition(records: list[tuple[str, dict[str, Any]]], clauses: list[dict[str, Any]],
                  dynamic: frozenset = frozenset()) -> dict[str, Any]:
    closed: dict[str, str] = {}
    held = opened = 0
    for key, rec in records:
        pending = False
        decided = None
        for c in clauses:
            v = clause_holds(c, rec, dynamic)
            if v is False:
                continue
            if v == UNKNOWN:
                pending = True
                continue
            decided = c
            break
        if decided is not None and not pending:
            if decided["verdict"] == "close":
                closed[key] = decided["name"]
            else:
                held += 1
        else:
            opened += 1
    by: dict[str, int] = {}
    for name in closed.values():
        by[name] = by.get(name, 0) + 1
    return {"closed": len(closed), "held": held, "open": opened,
            "closed_keys": frozenset(closed), "closed_by": dict(sorted(by.items())),
            "decided_by": closed}


def _oo_usage(records: list[tuple[str, dict[str, Any]]], clauses: list[dict[str, Any]]) -> dict[str, list[str]]:
    p = _oo_partition(records, clauses)
    fired = set(p["decided_by"].values())
    shadowed, unmatched = [], []
    for c in clauses:
        if c["name"] in fired:
            continue
        alone = any(clause_holds(c, rec, frozenset()) is True for _, rec in records)
        (shadowed if alone else unmatched).append(c["name"])
    return {"shadowed": shadowed, "unmatched": unmatched}


def _oo_order(records: list[tuple[str, dict[str, Any]]], clauses: list[dict[str, Any]]) -> dict[str, Any]:
    declared = _oo_partition(records, clauses)
    sets = set()
    attributions: dict[str, int] = {}
    changes = 0
    perms = 0
    for perm in itertools.permutations(clauses):
        perms += 1
        p = _oo_partition(records, list(perm))
        sets.add(p["closed_keys"])
        k = canon(p["closed_by"])
        attributions[k] = attributions.get(k, 0) + 1
        if p["decided_by"] != declared["decided_by"]:
            changes += 1
    return {
        "permutations": perms,
        "distinct_closed_sets": len(sets),
        "closed_set_same_as_declared_in_every_order": sets == {declared["closed_keys"]},
        "distinct_closed_by_attributions": len(attributions),
        "orders_where_credited_clause_differs": changes,
        "closed_by_attributions": [
            {"closed_by": json.loads(k), "orders": v}
            for k, v in sorted(attributions.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
    }


def _oo_group(instance: str) -> str | None:
    if not instance.startswith("suffix-"):
        return None
    parts = instance.split("-")
    if len(parts) < 5 or parts[1] not in ("flip", "drop", "rename"):
        return None
    return parts[2] + "-" + parts[3]


def recompute_operand_order(ledger: Path = LEDGER, receipts: Path = RECEIPTS) -> dict[str, Any]:
    rows = read_ledger(ledger)
    lrec = [(r["instance"], r) for r in rows]
    rrec = list(read_receipts(receipts).items())
    lrules = _oo_ledger_clauses(100000)
    rrules = RECEIPT_SPEC["clauses"]
    base_l = _oo_partition(lrec, lrules)
    base_r = _oo_partition(rrec, rrules)
    bounds = []
    pba = []
    for b in OO_BOUNDS:
        p = _oo_partition(lrec, _oo_ledger_clauses(b))
        fam: dict[str, int] = {}
        for r in rows:
            if r["instance"] not in p["closed_keys"]:
                fam[r["family"]] = fam.get(r["family"], 0) + 1
        bounds.append({"bound": b, "closed": p["closed"], "held": p["held"], "open": p["open"],
                       "closed_by": p["closed_by"], "open_by_family": dict(sorted(fam.items()))})
        counts = {"prefix_attributed": 0, "prefix_plus_suffix_excess": 0, "closed": 0}
        suffix = 0
        for r in rows:
            g = _oo_group(r["instance"])
            if g is None:
                continue
            suffix += 1
            if r["instance"] in p["closed_keys"]:
                counts["closed"] += 1
            elif r["fallback_charge"] == OO_BASELINES[g]:
                counts["prefix_attributed"] += 1
            elif r["fallback_charge"] > OO_BASELINES[g]:
                counts["prefix_plus_suffix_excess"] += 1
            else:
                raise PackVerifyError("suffix row below its prefix baseline")
        pba.append({"bound": b, "perturbed_suffix_rows": suffix, "attribution_counts": counts})
    dyn = {}
    for kind, records, rules, probes in (("ledger", lrec, lrules, OO_LEDGER_DYNAMIC),
                                         ("receipts", rrec, rrules, OO_RECEIPT_DYNAMIC)):
        lst = []
        for col in (None,) + probes:
            p = _oo_partition(records, rules, frozenset() if col is None else frozenset({col}))
            lst.append({"dynamic": "(none)" if col is None else col,
                        "closed": p["closed"], "held": p["held"], "open": p["open"]})
        dyn[kind] = lst
    bound_changes = len({(b["closed"], b["open"]) for b in bounds}) > 1
    uncovered = [{"stage": a, "why": b} for a, b in OO_UNCOVERED]
    problems = []
    if (base_l["closed"], base_l["open"]) != (41, 56):
        problems.append("declared ledger partition differs from 41 closed, 56 open")
    if base_r["closed"] != 6:
        problems.append("declared receipt partition differs from 6 closed")
    if not bound_changes:
        problems.append("bound probes do not change the ledger partition")
    if not uncovered:
        problems.append("uncovered_stages is empty")
    return {
        "format": OO_FORMAT,
        "ok": not problems,
        "problems": problems,
        "sources": {
            "ledger_sha256": hashlib.sha256(ledger.read_bytes()).hexdigest(),
            "receipts_sha256": hashlib.sha256(receipts.read_bytes()).hexdigest(),
        },
        "declared_bound": 100000,
        "records": [dict(r) for r in OO_RECORDS],
        "declared_partition": {
            "ledger": {"rows": len(rows), "closed": base_l["closed"], "held": base_l["held"],
                       "open": base_l["open"], "closed_by": base_l["closed_by"],
                       **_oo_usage(lrec, lrules)},
            "receipts": {"rows": len(rrec), "closed": base_r["closed"], "held": base_r["held"],
                         "open": base_r["open"], "closed_by": base_r["closed_by"],
                         **_oo_usage(rrec, rrules)},
        },
        "bound_probes": bounds,
        "bound_changes_ledger_partition": bound_changes,
        "dynamic_probes": dyn,
        "rule_order_probes": {"ledger": _oo_order(lrec, lrules), "receipts": _oo_order(rrec, rrules)},
        "prefix_baseline_probes": pba,
        "verdict": OO_VERDICT,
        "uncovered_stages": uncovered,
        "uncovered_stages_note": "this scan covers only the listed probes on the recorded inputs; "
                                 "the stages listed here are not covered",
    }


def check_operand_order(pack_side: Path = HERE, ledger: Path = LEDGER,
                        receipts: Path = RECEIPTS) -> Checks:
    ch = Checks("operand-order")
    try:
        mine = recompute_operand_order(ledger, receipts)
    except PackVerifyError as exc:
        ch.fail("C26", "inputs readable", str(exc))
        return ch
    ch.expect("C26", "recomputed declared ledger partition",
              (mine["declared_partition"]["ledger"]["closed"], mine["declared_partition"]["ledger"]["open"]),
              (41, 56))
    ch.expect("C26", "recomputed bound probes change the ledger partition",
              mine["bound_changes_ledger_partition"], True)
    ch.expect("C26", "recomputed bound probe closed/open pairs",
              [(b["bound"], b["closed"], b["open"]) for b in mine["bound_probes"]],
              [(50000, 34, 63), (100000, 41, 56), (200000, 60, 37), (1000000, 75, 22)])
    for kind, perms in (("ledger", 5040), ("receipts", 720)):
        o = mine["rule_order_probes"][kind]
        ch.expect("C26", "recomputed " + kind + " rule-order closed set unchanged",
                  (o["permutations"], o["distinct_closed_sets"],
                   o["closed_set_same_as_declared_in_every_order"]), (perms, 1, True))
    ch.expect("C26", "declared uncovered stages non-empty", len(mine["uncovered_stages"]) > 0, True)
    code, out = run_target(("operand_order_hypothesis_scan.py", "--json"), pack_side)
    ch.expect("C26", "operand_order_hypothesis_scan.py exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C26", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C26", "printed record shape", "unexpected shape")
        return ch
    ch.expect("C26", "printed format", printed.get("format"), OO_FORMAT)
    ps = printed.get("sources") if isinstance(printed.get("sources"), dict) else {}
    ch.expect("C26", "printed ledger sha256 equals recomputed",
              ps.get("ledger_sha256"), mine["sources"]["ledger_sha256"])
    ch.expect("C26", "printed receipts sha256 equals recomputed",
              ps.get("receipts_sha256"), mine["sources"]["receipts_sha256"])
    for key in ("ok", "problems", "declared_bound", "records", "declared_partition", "bound_probes",
                "bound_changes_ledger_partition", "dynamic_probes", "rule_order_probes",
                "prefix_baseline_probes", "verdict", "uncovered_stages", "uncovered_stages_note"):
        ch.expect("C26", "printed " + key + " equals recomputed", printed.get(key), mine[key])
    stages = printed.get("uncovered_stages")
    ch.expect("C26", "printed uncovered_stages non-empty",
              isinstance(stages, list) and len(stages) > 0, True)
    ch.expect("C26", "printed uncovered_stages match declared boundary",
              [x.get("stage") for x in stages] if isinstance(stages, list) else None,
              [a for a, _ in OO_UNCOVERED])
    code, text = run_target(("operand_order_hypothesis_scan.py", "--verify"), pack_side)
    ch.expect("C26", "operand_order_hypothesis_scan.py --verify exit code", code, 0)
    ch.expect("C26", "text report states bound dependence",
              "bound changes ledger partition: True" in text, True)
    ch.expect("C26", "text report states ledger rule-order result",
              "rule-order probes (ledger): permutations 5040  distinct closed sets 1" in text, True)
    ch.expect("C26", "text report states verify ok", "verify: ok" in text, True)
    ch.expect("C26", "text report lists every uncovered stage",
              all(any(line.strip().startswith(a + ":") for line in text.splitlines())
                  for a, _ in OO_UNCOVERED), True)
    return ch



# ---------------------------------------------------------------------------
# (i) pre-registered, generator-independent checks
# ---------------------------------------------------------------------------

PR_FORMAT = "pack-side.preregistered-checks.v0"
PR_UNCOVERED = (
    "claim_command_execution",
    "expectation_authorship",
    "spec_change_justification",
    "statement_fidelity",
    "git_history_ordering",
    "python_runtime_and_stdlib",
    "report_rendering",
)


def _pr_literal(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Tuple):
        return tuple(_pr_literal(e) for e in node.elts)
    if isinstance(node, ast.List):
        return [_pr_literal(e) for e in node.elts]
    if isinstance(node, ast.Name) and node.id in ("EXECUTABLE", "COMMENTARY"):
        return "executable-recheck" if node.id == "EXECUTABLE" else "commentary-only"
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_pr_literal(node.operand)
    raise ValueError("unsupported registry literal")


def _pr_call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id
    return None


def recompute_preregistered_expectations(audit_path: Path) -> list[dict[str, Any]]:
    tree = ast.parse(audit_path.read_text(encoding="utf-8"))
    claims_node = None
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Name) and t.id == "CLAIMS":
                    claims_node = stmt.value
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "CLAIMS":
            claims_node = stmt.value
    if not isinstance(claims_node, ast.Tuple):
        raise ValueError("CLAIMS tuple not found")
    rows: list[dict[str, Any]] = []
    for claim in claims_node.elts:
        if _pr_call_name(claim) != "Claim":
            raise ValueError("unexpected claim entry")
        args = claim.args
        cid = _pr_literal(args[0])
        kind = _pr_literal(args[3])
        if kind != "executable-recheck":
            continue
        steps_node = args[4] if len(args) > 4 else ast.Tuple(elts=[], ctx=ast.Load())
        file_checks_node = args[5] if len(args) > 5 else ast.Tuple(elts=[], ctx=ast.Load())
        for kw in claim.keywords:
            if kw.arg == "steps":
                steps_node = kw.value
            if kw.arg == "file_checks":
                file_checks_node = kw.value
        steps = []
        if not isinstance(steps_node, ast.Tuple):
            raise ValueError("steps are not a tuple")
        for step in steps_node.elts:
            if _pr_call_name(step) != "Step":
                raise ValueError("unexpected step")
            sargs = step.args
            cmd = list(_pr_literal(sargs[0]))
            exit_code = _pr_literal(sargs[1]) if len(sargs) > 1 else 0
            markers = list(_pr_literal(sargs[2])) if len(sargs) > 2 else []
            stdout_sha = _pr_literal(sargs[3]) if len(sargs) > 3 else None
            file_sha = _pr_literal(sargs[4]) if len(sargs) > 4 else None
            for kw in step.keywords:
                if kw.arg == "exit_code":
                    exit_code = _pr_literal(kw.value)
                elif kw.arg == "stdout_markers":
                    markers = list(_pr_literal(kw.value))
                elif kw.arg == "stdout_sha256":
                    stdout_sha = _pr_literal(kw.value)
                elif kw.arg == "file_sha256":
                    file_sha = _pr_literal(kw.value)
            steps.append({
                "args": cmd,
                "exit_code": exit_code,
                "stdout_markers": markers,
                "stdout_sha256": stdout_sha,
                "file_sha256": file_sha,
            })
        files = []
        for item in _pr_literal(file_checks_node):
            files.append({"path": item[0], "sha256": item[1]})
        rows.append({"claim_id": cid, "file_checks": files, "steps": steps})
    rows.sort(key=lambda r: r["claim_id"])
    return rows


def _pr_digest(expectation: Any) -> str:
    body = json.dumps(expectation, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(body.encode("ascii")).hexdigest()


def check_preregistered(pack_side: Path = HERE) -> Checks:
    ch = Checks("preregistered")
    stored_path = pack_side / "preregistered_checks.json"
    audit_path = pack_side / "claim_recheck_audit.py"
    try:
        stored = json.loads(stored_path.read_text(encoding="utf-8"))
        live = recompute_preregistered_expectations(audit_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        ch.fail("C27", "inputs readable", str(exc))
        return ch
    ch.expect("C27", "stored format", stored.get("format"), PR_FORMAT)
    ch.expect("C27", "recomputed executable rows", len(live), 24)
    rows = stored.get("rows") if isinstance(stored.get("rows"), list) else []
    ch.expect("C27", "stored rows", len(rows), 24)
    ch.expect("C27", "recorded spec changes", stored.get("spec_changes"), [{'claim_id': 'C27', 'new_expectation_sha256': 'c2518ed6fdaafc04a0de3350a9b70f2c3018772e3184bdc3023ea4a40254b0dd', 'note': 'C28 negative-control record added as the nineteenth executable audit row; the stored C27 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': '4d3739ce66dbbfb25d84eeeea554f53b12a0773f6de78175d7ef14ded79c4ed0'}, {'claim_id': 'C27', 'new_expectation_sha256': 'cf8b92e7210390ec6ec521345b275e7912a0ab1a31bdc82cea87d65e3f8bc4ac', 'note': 'C29 open-row quotient added as the twentieth executable audit row; the stored C27 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': 'c2518ed6fdaafc04a0de3350a9b70f2c3018772e3184bdc3023ea4a40254b0dd'}, {'claim_id': 'C28', 'new_expectation_sha256': 'e32885d76fc38e9db0095da178f1f1539bdb7fb9982857aa8eecbeae7eda0c11', 'note': 'C29 open-row quotient added as the twentieth executable audit row; the stored C28 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': '7bd2322298d8d65f6b2f3641370141302a70967e23e295bf623bf403e8bbfe58'}, {'claim_id': 'C27', 'new_expectation_sha256': 'a4ad55f41bd2bf6f3563cc7c03eefbc3bdd5cf90ab75f479cc628729e36ebf2d', 'note': 'C30 mod3-Tseitin GF(3) check added as the twenty-first executable audit row; the stored C27 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': 'cf8b92e7210390ec6ec521345b275e7912a0ab1a31bdc82cea87d65e3f8bc4ac'}, {'claim_id': 'C28', 'new_expectation_sha256': 'b3393bb3809a99bac365735c81370c094b00fc4300e3f8ee911e1f9f99ea2065', 'note': 'C30 mod3-Tseitin GF(3) check added as the twenty-first executable audit row; the stored C28 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': 'e32885d76fc38e9db0095da178f1f1539bdb7fb9982857aa8eecbeae7eda0c11'}, {'claim_id': 'C01', 'new_expectation_sha256': '50073c37f3fb05d0e6e1d3355ba56348cbc8782311ea4f58644e69d07a33d2e8', 'note': 'C01 extended with the step-limit independence record and its predicted closing bounds derived before the run from each declared rule and start; the original C01 command and markers are kept.', 'previous_expectation_sha256': 'f5a1b6e444ae0f5eaf16c46ee2ace6efe349181e1ed36ba0b7f64eb45e3d9287'}, {'claim_id': 'C27', 'new_expectation_sha256': 'c8ce80b6449109357d1654839f825f1c5105326df435f0e8ffd9e47c1f09fb09', 'note': 'C01 extended with predicted closing bounds; the stored C27 expectation is updated to the new count of recorded spec changes, including this one, and records this spec change.', 'previous_expectation_sha256': 'a4ad55f41bd2bf6f3563cc7c03eefbc3bdd5cf90ab75f479cc628729e36ebf2d'}, {'claim_id': 'C27', 'previous_expectation_sha256': 'c8ce80b6449109357d1654839f825f1c5105326df435f0e8ffd9e47c1f09fb09', 'new_expectation_sha256': '15335fe132fc296a20e9b5bc4363bc11d329b5d5dd6b50abc7044a9c83c48bd2', 'note': 'C31 dual-checker agreement record added as the twenty-second executable audit row; the stored C27 expectation is updated to the new counts and records this spec change.'}, {'claim_id': 'C28', 'previous_expectation_sha256': 'b3393bb3809a99bac365735c81370c094b00fc4300e3f8ee911e1f9f99ea2065', 'new_expectation_sha256': '6586a14cc9732f79d23f91a91c6129e0665a41098ee089fd056b747d73076f3d', 'note': 'C31 dual-checker agreement record added as the twenty-second executable audit row; the stored C28 expectation is updated to the new counts and records this spec change.'}, {'claim_id': 'C27', 'new_expectation_sha256': '0a58038b6aa57885654f3db9b0c4ac3f9ab6fdd6c6c1c733a212469d88c46bcf', 'note': 'C32 kernel switch liveness record added as the twenty-third executable audit row; the stored C27 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': '15335fe132fc296a20e9b5bc4363bc11d329b5d5dd6b50abc7044a9c83c48bd2'}, {'claim_id': 'C28', 'new_expectation_sha256': '1744fc11e3f721f22a1ddad72ddd45e91ec59773ed86a0fd05f6f0ceed13bb53', 'note': 'C32 kernel switch liveness record added as the twenty-third executable audit row; the stored C28 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': '6586a14cc9732f79d23f91a91c6129e0665a41098ee089fd056b747d73076f3d'}, {'claim_id': 'C31', 'new_expectation_sha256': 'a7d302a99f3f421bf90c7ec4ad7164f66360ae2b68d40766267c628b0a795d93', 'note': 'C32 kernel switch liveness record added as the twenty-third executable audit row; the stored C31 expectation is updated to the new agreement counts and records this spec change.', 'previous_expectation_sha256': '80e43e9276489c29d066bd2595b8e846038828a8747d1c6771722e6b5ae2d5eb'}, {'claim_id': 'C27', 'new_expectation_sha256': '2f7c4832c69d39c1b5a16588bdf99769660a54588fe1e5ce7e98b53bc4e39446', 'note': 'C33 gate timing record added as the twenty-fourth executable audit row; the stored C27 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': '0a58038b6aa57885654f3db9b0c4ac3f9ab6fdd6c6c1c733a212469d88c46bcf'}, {'claim_id': 'C28', 'new_expectation_sha256': 'a2b9699c0323c66f02fad63051d6037b46d776d37d6e3765bc6fae33d7142c9b', 'note': 'C33 gate timing record added as the twenty-fourth executable audit row; the stored C28 expectation is updated to the new counts and records this spec change.', 'previous_expectation_sha256': '1744fc11e3f721f22a1ddad72ddd45e91ec59773ed86a0fd05f6f0ceed13bb53'}, {'claim_id': 'C31', 'new_expectation_sha256': '7e91412e80e637644d4173541cfed5656e5b44e6126792da537c0d6c3edd6567', 'note': 'C33 gate timing record added as the twenty-fourth executable audit row; the stored C31 expectation is updated to the new agreement counts and records this spec change.', 'previous_expectation_sha256': 'a7d302a99f3f421bf90c7ec4ad7164f66360ae2b68d40766267c628b0a795d93'}])
    stored_by = {}
    digest_ok = True
    fixed_ok = True
    for row in rows:
        if not isinstance(row, dict):
            digest_ok = False
            continue
        cid = row.get("claim_id")
        stored_by[cid] = row
        if _pr_digest(row.get("expectation")) != row.get("expectation_sha256"):
            digest_ok = False
        if row.get("goal_fixed_before_run") is not True or row.get("generator_independent") is not True:
            fixed_ok = False
    ch.expect("C27", "stored expectation digests match stored expectations", digest_ok, True)
    ch.expect("C27", "every stored row records goal fixed before run", fixed_ok, True)
    live_match = True
    for exp in live:
        row = stored_by.get(exp["claim_id"])
        if row is None or row.get("expectation") != exp or row.get("expectation_sha256") != _pr_digest(exp):
            live_match = False
    ch.expect("C27", "live expectations match stored expectations", live_match, True)
    ch.expect("C27", "stored claim ids match executable claim ids",
              sorted(stored_by), [e["claim_id"] for e in live])

    code, out = run_target(["preregistered_checks.py", "--json"], pack_side)
    ch.expect("C27", "preregistered_checks.py --json exit code", code, 0)
    try:
        printed = json.loads(out)
    except json.JSONDecodeError:
        ch.fail("C27", "printed record is JSON", "not valid JSON")
        printed = {}
    ch.expect("C27", "printed format", printed.get("format"), PR_FORMAT)
    ch.expect("C27", "printed ok", printed.get("ok"), True)
    ch.expect("C27", "printed executable rows", printed.get("executable_rows"), 24)
    ch.expect("C27", "printed stored rows", printed.get("stored_rows"), 24)
    ch.expect("C27", "printed matched rows", printed.get("matched_rows"), 24)
    ch.expect("C27", "printed recorded spec changes", printed.get("recorded_spec_changes"), 15)
    ch.expect("C27", "printed goal fixed before run rows", printed.get("goal_fixed_before_run_rows"), 24)
    printed_rows = printed.get("rows") if isinstance(printed.get("rows"), list) else []
    printed_digests = {r.get("claim_id"): r.get("expectation_sha256") for r in printed_rows if isinstance(r, dict)}
    recomputed_digests = {e["claim_id"]: _pr_digest(e) for e in live}
    ch.expect("C27", "printed expectation digests equal recomputed", printed_digests, recomputed_digests)
    stages = printed.get("uncovered_stages") if isinstance(printed.get("uncovered_stages"), list) else []
    ch.expect("C27", "printed uncovered stages",
              [s.get("stage") for s in stages if isinstance(s, dict)], list(PR_UNCOVERED))

    code, text = run_target(["preregistered_checks.py", "--verify"], pack_side)
    ch.expect("C27", "preregistered_checks.py --verify exit code", code, 0)
    ch.expect("C27", "text report states matched rows",
              "executable rows: 24  stored rows: 24  matched rows: 24" in text, True)
    ch.expect("C27", "text report states goal fixed before run",
              "goal fixed before run: 24/24" in text, True)
    ch.expect("C27", "text report states verify ok", "verify: ok" in text, True)
    ch.expect("C27", "text report lists every uncovered stage",
              all(name in text for name in PR_UNCOVERED), True)
    return ch

# ---------------------------------------------------------------------------
# (j) negative-control record
# ---------------------------------------------------------------------------

NC_FORMAT = "pack-side.negative-control-record.v0"
NC_EXPECTED = {
    "C01": "orbit_start",
    "C02": "ledger_missing_column",
    "C03": "ledger_duplicate",
    "C04": "ledger_charge_noninteger",
    "C05": "receipt_removed",
    "C06": "receipt_unsuccessful",
    "C07": "split_derivation_digest",
    "C08": "split_input_digest",
    "C09": "split_spec_digest",
    "C10": "split_output_changed",
    "C20": "receipt_malformed",
    "C21": "split_input_digest",
    "C22": "ledger_disagree",
    "C23": "ledger_charge_changed",
    "C24": "ledger_duplicate",
    "C25": "receipt_removed",
    "C26": "ledger_charge_changed",
    "C27": "preregistered_digest",
    "C28": "control_removed",
    "C29": "ledger_charge_changed",
    "C30": "mod3_cnf_balanced",
    "C31": "dual_checker_independence_swapped",
    "C32": "kernel_liveness_relabeled",
    "C33": "gate_timing_gap_zeroed",
}
NC_UNCOVERED = [
    "control_representativeness",
    "mutation_coverage",
    "commentary_only_rows",
    "self_control_baseline",
    "temporary_copy_creation",
    "upstream_solver_execution",
    "theorem_truth",
    "python_runtime_and_stdlib",
    "report_rendering",
]


def _nc_target(mutation: str) -> str:
    if mutation == "gate_timing_gap_zeroed":
        return "pack_side/gate_timing_record.json"
    if mutation == "kernel_liveness_relabeled":
        return "pack_side/kernel_liveness_record.json"
    if mutation == "dual_checker_independence_swapped":
        return "pack_side/dual_checker_agreement.py"
    if mutation == "mod3_cnf_balanced":
        return "harness/136/instances/tseitin3-N8-s2-unbalanced.cnf"
    if mutation == "orbit_start":
        return "pack_side/residual_dual_order.py"
    if mutation.startswith("ledger_"):
        return "harness/136/ledger.csv"
    if mutation.startswith("receipt_"):
        return "pack_side/receipts_v0_recorded.jsonl"
    if mutation.startswith("split_"):
        return "{split}"
    if mutation == "preregistered_digest":
        return "pack_side/preregistered_checks.json"
    if mutation == "control_removed":
        return "pack_side/negative_control_record.json"
    raise ValueError("unknown negative control " + mutation)


def _nc_break(data: bytes, mutation: str) -> bytes:
    if mutation == "gate_timing_gap_zeroed":
        obj = json.loads(data.decode("utf-8"))
        block = obj["starts"]["colder"]
        if not isinstance(block["gap"], float) or block["gap"] == 0.0:
            raise ValueError("gate timing control gap is not a nonzero stored gap")
        block["gap"] = 0.0
        return (json.dumps(obj, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    if mutation == "kernel_liveness_relabeled":
        obj = json.loads(data.decode("utf-8"))
        cell = obj["starts"]["colder"]["switches"]["theta_mid_shift"]
        if cell["measured_class"]["node_E"] != "noise":
            raise ValueError("kernel liveness control cell is not a below-floor cell")
        cell["measured_class"]["node_E"] = "LIVE"
        cell["class"]["node_E"] = "LIVE"
        return (json.dumps(obj, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    if mutation == "dual_checker_independence_swapped":
        text = data.decode("utf-8")
        point = '    # The record is assembled from the rows above.\n'
        if text.count(point) != 1:
            raise ValueError("independence-label control input differs")
        insertion = '    _by_id = {r["claim_id"]: r for r in rows}\n    _c01 = _by_id["C01"]\n    _c02 = _by_id["C02"]\n    for _r in (_c01, _c02):\n        for _side in ("first", "second"):\n            _inputs = [x for x in _r["analysis"][_side]["inputs"] if x != "harness/136/ledger.csv"]\n            if _r is _c01:\n                _inputs.append("harness/136/ledger.csv")\n            _r["analysis"][_side]["inputs"] = sorted(_inputs)\n        _r["sharing"] = sharing(repo, _r["analysis"]["first"], _r["analysis"]["second"])\n        _r.update(pair_result("passed", "passed", _r["sharing"]))\n    counts = record_counts(rows)\n'
        return text.replace(point, insertion + point, 1).encode("utf-8")
    if mutation == "mod3_cnf_balanced":
        text = data.decode("utf-8")
        lines = text.splitlines(keepends=True)
        if len(lines) < 5:
            raise ValueError("mod3 CNF control input is truncated")
        a, b, d = [int(x) for x in lines[1].split()[:-1]]
        old = [l.strip() for l in lines[1:5]]
        if old != ["1 2 3 0", "-1 -2 0", "-1 -3 0", "-2 -3 0"]:
            raise ValueError("mod3 CNF control block differs")
        lines[1:5] = ["%d %d 0\n" % pair for pair in
                      ((-a, b), (-b, a), (-b, d), (-d, b))]
        return "".join(lines).encode("utf-8")
    import io
    text = data.decode("utf-8")
    if mutation.startswith("ledger_"):
        table = list(csv.reader(io.StringIO(text, newline="")))
        head = table[0]
        if mutation == "ledger_duplicate":
            table.append(list(table[1]))
        elif mutation == "ledger_missing_column":
            index = head.index("fallback_charge")
            table = [row[:index] + row[index + 1:] for row in table]
        elif mutation == "ledger_disagree":
            index = head.index("agree")
            table[1][index] = "1" if table[1][index] == "0" else "0"
        elif mutation in ("ledger_charge_noninteger", "ledger_charge_changed"):
            table[2][head.index("fallback_charge")] = (
                "many" if mutation == "ledger_charge_noninteger" else "1")
        else:
            raise ValueError("unknown ledger control")
        stream = io.StringIO(newline="")
        eol = "\r\n" if text.splitlines(keepends=True)[0].endswith("\r\n") else "\n"
        csv.writer(stream, lineterminator=eol).writerows(table)
        return stream.getvalue().encode("utf-8")
    if mutation == "orbit_start":
        old = "        config=(6,),\n"
        if text.count(old) != 1:
            raise ValueError("orbit start not found")
        return text.replace(old, "        config=(5,),\n").encode("utf-8")
    if mutation.startswith("receipt_"):
        lines = text.splitlines(keepends=True)
        if mutation == "receipt_malformed":
            lines[0] = "{not json\n"
        elif mutation == "receipt_removed":
            lines = lines[1:]
        elif mutation == "receipt_unsuccessful":
            receipt = json.loads(lines[0])
            receipt["receipt"]["success"] = not receipt["receipt"]["success"]
            lines[0] = json.dumps(receipt, separators=(",", ":")) + "\n"
        else:
            raise ValueError("unknown receipt control")
        return "".join(lines).encode("utf-8")

    obj = json.loads(text)

    def flip(value: str) -> str:
        return ("1" if value[:1] == "0" else "0") + value[1:]

    digest_keys = {
        "split_spec_digest": "spec_sha256",
        "split_input_digest": "input_sha256",
        "split_derivation_digest": "derivation_sha256",
    }
    if mutation in digest_keys:
        key = digest_keys[mutation]
        obj["derivation"][key] = flip(obj["derivation"][key])
    elif mutation == "split_output_changed":
        obj["derivation"]["output"]["specialized"]["n_closed"] += 1
    elif mutation == "preregistered_digest":
        obj["rows"][0]["expectation_sha256"] = flip(obj["rows"][0]["expectation_sha256"])
    elif mutation == "control_removed":
        obj["controls"] = [c for c in obj["controls"] if c["claim_id"] != "C01"]
    else:
        raise ValueError("unknown negative control " + mutation)
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _nc_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _nc_canonical(obj: Any) -> str:
    return _nc_sha(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=True).encode("ascii"))


def _nc_replay_group(copy: Path, split_dir: Path, ids: list[str],
                     expectations: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for cid in ids:
        exp = expectations[cid]
        mutation = NC_EXPECTED.get(cid)
        if mutation is None:
            raise ValueError("no negative control for " + cid)
        target = _nc_target(mutation)
        row: dict[str, Any] = {"claim_id": cid, "mutation": mutation, "target": target}
        for broken in (False, True):
            split = split_dir / ("split-%s-%s.json" % (cid, "broken" if broken else "base"))
            changed_path = None
            original = None
            codes: list[int] = []
            diffs = 0
            finished = True
            try:
                if broken and target != "{split}":
                    changed_path = copy / target
                    original = changed_path.read_bytes()
                    changed = _nc_break(original, mutation)
                    changed_path.write_bytes(changed)
                    row["baseline_sha256"] = _nc_sha(original)
                    row["broken_input_sha256"] = _nc_sha(changed)
                steps = exp["steps"]
                if cid == "C28":
                    steps = [{"args": ["negative_control_record.py", "--verify"] if broken else
                              ["negative_control_record.py", "--check-controls", "--verify"],
                              "exit_code": 0, "stdout_markers": [],
                              "stdout_sha256": None, "file_sha256": None}]
                if cid == "C31":
                    steps = [{"args": ["dual_checker_agreement.py", "--control-row", "--verify"],
                              "exit_code": 0,
                              "stdout_markers": ["control rows C01 and C02 only; not the full agreement record",
                                                 "C01  two-checkers  verdicts=passed,passed  agree=true",
                                                 "verify: ok"],
                              "stdout_sha256": None, "file_sha256": None}]
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
                if cid == "C28":
                    env["PACK_SIDE_NEGATIVE_CONTROL_SELF_CHECK"] = "1"
                for step in steps:
                    if broken and target == "{split}" and "{split}" in step["args"]:
                        before = split.read_bytes()
                        after = _nc_break(before, mutation)
                        split.write_bytes(after)
                        row["baseline_sha256"] = _nc_sha(before)
                        row["broken_input_sha256"] = _nc_sha(after)
                    args = [a.replace("{split}", str(split)) for a in step["args"]]
                    try:
                        proc = subprocess.run([sys.executable, *args], cwd=copy / "pack_side",
                                              env=env, capture_output=True, text=True,
                                              timeout=300, check=False)
                    except (OSError, subprocess.TimeoutExpired):
                        finished = False
                        break
                    codes.append(proc.returncode)
                    if "Traceback (most recent call last):" in proc.stderr:
                        finished = False
                    if cid == "C28" and proc.returncode == 3:
                        finished = False
                    diffs += int(proc.returncode != step["exit_code"])
                    diffs += sum(1 for m in step["stdout_markers"] if m not in proc.stdout)
                    if "--emit-split" in step["args"]:
                        split.write_text(proc.stdout, encoding="utf-8")
                    if step["stdout_sha256"] is not None:
                        normal = proc.stdout.replace(str(copy.resolve()), "<repo>")
                        normal = re.sub(r"^(solver_ms\b[^\n]*\):).*$", r"\1 <timing>",
                                        normal, flags=re.MULTILINE)
                        diffs += int(_nc_sha(normal.encode("utf-8")) != step["stdout_sha256"])
                    if step["file_sha256"] is not None:
                        got = _nc_sha(split.read_bytes()) if split.is_file() else None
                        diffs += int(got != step["file_sha256"])
                for fc in exp["file_checks"]:
                    fp = copy / fc["path"]
                    got = _nc_sha(fp.read_bytes()) if fp.is_file() else None
                    diffs += int(got != fc["sha256"])
            finally:
                if changed_path is not None and original is not None:
                    changed_path.write_bytes(original)
            if not broken:
                row["baseline_accepted"] = finished and diffs == 0
                row["baseline_exit_codes"] = codes
            else:
                row["control_exit_codes"] = codes
                if not row["baseline_accepted"]:
                    row["outcome"] = "baseline_failed"
                elif not finished:
                    row["outcome"] = "unfinished"
                else:
                    row["outcome"] = "rejected" if diffs else "accepted"
        out.append(row)
    return out


def recompute_negative_controls(pack_side: Path) -> list[dict[str, Any]]:
    import tempfile
    repo = pack_side.parent
    expectations = {e["claim_id"]: e for e in
                    recompute_preregistered_expectations(pack_side / "claim_recheck_audit.py")}
    out: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="verify-negative-control-") as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(pack_side, copy / "pack_side",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
        (copy / "harness" / "136").mkdir(parents=True)
        shutil.copy2(repo / "harness" / "136" / "ledger.csv", copy / "harness" / "136" / "ledger.csv")
        (copy / "harness" / "136" / "instances").mkdir()
        for p in sorted((repo / "harness" / "136" / "instances").glob("tseitin3-*.cnf")):
            shutil.copy2(p, copy / "harness" / "136" / "instances" / p.name)
        shutil.copy2(repo / "coherence_pump.py", copy / "coherence_pump.py")
        from concurrent.futures import ThreadPoolExecutor
        workers = min(4, max(1, os.cpu_count() or 1), max(1, len(expectations)))
        ids = sorted(expectations)
        copies = [copy]
        for i in range(1, workers):
            other = Path(tmp) / ("repo-%d" % i)
            shutil.copytree(copy, other)
            copies.append(other)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_nc_replay_group, copies[i], Path(tmp), ids[i::workers], expectations)
                       for i in range(workers)]
            for future in futures:
                out.extend(future.result())
    out.sort(key=lambda r: r["claim_id"])
    return out


def _nc_source_snapshot(pack_side: Path) -> dict[str, str]:
    repo = pack_side.parent
    paths = [repo / "harness" / "136" / "ledger.csv"]
    paths.extend(sorted((repo / "harness" / "136" / "instances").glob("tseitin3-*.cnf")))
    for p in pack_side.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
            paths.append(p)
    return {p.relative_to(repo).as_posix(): _nc_sha(p.read_bytes()) for p in sorted(paths)}


def check_negative_control(pack_side: Path = HERE) -> Checks:
    ch = Checks("negative-control")
    try:
        before = _nc_source_snapshot(pack_side)
        manifest = json.loads((pack_side / "negative_control_record.json").read_text(encoding="utf-8"))
        stored = json.loads((pack_side / "preregistered_checks.json").read_text(encoding="utf-8"))
        live = recompute_preregistered_expectations(pack_side / "claim_recheck_audit.py")
        mine = recompute_negative_controls(pack_side)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        ch.fail("C28", "inputs readable and negative controls replayable", str(exc))
        return ch

    controls = manifest.get("controls", []) if isinstance(manifest, dict) else []
    ids = sorted(e["claim_id"] for e in live)
    ch.expect("C28", "manifest format", manifest.get("format"), NC_FORMAT)
    ch.expect("C28", "executable audit rows", ids, sorted(NC_EXPECTED))
    ch.expect("C28", "one negative control per executable audit row",
              sorted(c.get("claim_id") for c in controls), ids)
    ch.expect("C28", "declared negative controls",
              {c.get("claim_id"): c.get("mutation") for c in controls}, NC_EXPECTED)
    ch.expect("C28", "negative-control targets",
              all(c.get("mutation") in NC_EXPECTED.values()
                  and c.get("target") == _nc_target(c["mutation"]) for c in controls), True)
    ch.expect("C28", "negative-control digests",
              all(c.get("control_sha256") == _nc_canonical(
                  {k: v for k, v in c.items() if k != "control_sha256"}) for c in controls), True)
    stored_digests = {r.get("claim_id"): r.get("expectation_sha256") for r in stored.get("rows", [])}
    live_digests = {e["claim_id"]: _nc_canonical(e) for e in live}
    ch.expect("C28", "pre-registered expectations match live audit rows", stored_digests, live_digests)
    ch.expect("C28", "independent unchanged baselines accepted",
              [r["claim_id"] for r in mine if r["baseline_accepted"]], ids)
    ch.expect("C28", "independent negative controls rejected",
              [r["claim_id"] for r in mine if r["outcome"] == "rejected"], ids)
    ch.expect("C28", "broken inputs differ from unchanged inputs",
              all(r.get("baseline_sha256") and r.get("broken_input_sha256")
                  and r["baseline_sha256"] != r["broken_input_sha256"] for r in mine), True)

    code, out = run_target(["negative_control_record.py", "--json"], pack_side)
    ch.expect("C28", "negative_control_record.py --json exit code", code, 0)
    try:
        printed = json.loads(out)
    except json.JSONDecodeError:
        ch.fail("C28", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C28", "printed record shape", "unexpected shape")
        return ch
    ch.expect("C28", "printed format", printed.get("format"), NC_FORMAT)
    ch.expect("C28", "printed ok", printed.get("ok"), True)
    ch.expect("C28", "printed counts",
              [printed.get(k) for k in ("executable_rows", "control_rows", "baseline_accepted_rows",
                                        "rejected_controls", "accepted_controls",
                                        "unfinished_or_baseline_failed", "commentary_only_rows")],
              [24, 24, 24, 24, 0, 0, 9])
    projected = []
    for r in printed.get("rows", []):
        c = r.get("negative_control", {})
        projected.append({
            "claim_id": r.get("claim_id"),
            "mutation": c.get("mutation"),
            "target": c.get("target"),
            "baseline_sha256": c.get("baseline_sha256"),
            "broken_input_sha256": c.get("broken_input_sha256"),
            "baseline_accepted": r.get("baseline_accepted"),
            "baseline_exit_codes": r.get("baseline_exit_codes"),
            "control_exit_codes": r.get("control_exit_codes"),
            "outcome": r.get("outcome"),
        })
    ch.expect("C28", "printed negative controls equal independent replay", projected, mine)
    ch.expect("C28", "printed rows record rejection",
              all(r.get("rejected") is True and bool(r.get("rejection_reasons"))
                  for r in printed.get("rows", [])) and len(printed.get("rows", [])) == 24, True)
    ch.expect("C28", "printed expectation digests",
              {r.get("claim_id"): r.get("expectation_sha256") for r in printed.get("rows", [])},
              live_digests)
    ch.expect("C28", "printed control digests",
              {r.get("claim_id"): r.get("negative_control", {}).get("control_sha256")
               for r in printed.get("rows", [])},
              {c.get("claim_id"): c.get("control_sha256") for c in controls})
    ch.expect("C28", "printed input digests", printed.get("input_sha256"), {
        "harness/136/ledger.csv": before["harness/136/ledger.csv"],
        "pack_side/receipts_v0_recorded.jsonl": before["pack_side/receipts_v0_recorded.jsonl"],
    })
    ch.expect("C28", "printed verdict states audit integrity is not theorem truth",
              "audit integrity is not theorem truth" in str(printed.get("verdict", "")), True)
    ch.expect("C28", "printed uncovered stages",
              [s.get("stage") for s in printed.get("uncovered_stages", [])], NC_UNCOVERED)
    ch.expect("C28", "printed source files unchanged", printed.get("source_files_unchanged"), True)

    code, text = run_target(["negative_control_record.py", "--verify"], pack_side)
    ch.expect("C28", "negative_control_record.py --verify exit code", code, 0)
    ch.expect("C28", "text report states rejected controls",
              "executable rows: 24  negative controls: 24  rejected: 24  accepted: 0" in text, True)
    ch.expect("C28", "text report states audit integrity is not theorem truth",
              "audit integrity is not theorem truth" in text, True)
    ch.expect("C28", "text report states verify ok", "verify: ok" in text, True)
    ch.expect("C28", "text report lists every uncovered stage",
              all(name in text for name in NC_UNCOVERED), True)
    ch.expect("C28", "source files unchanged after negative controls",
              _nc_source_snapshot(pack_side), before)
    return ch


# ---------------------------------------------------------------------------
# (k) Open-row quotient by prefix-only baseline charge
# ---------------------------------------------------------------------------


def recompute_open_row_quotient(ledger: Path = LEDGER) -> dict[str, Any]:
    rows = read_ledger(ledger)
    res = evaluate(ledger_inputs(rows), LEDGER_SPEC, ())
    by_id = {r["instance"]: r for r in rows}
    opened = sorted(e["key"] for e in res["residual"] if e["state"] == "open")
    base = {name[len("prefix-only-"):]: charge
            for name, _clauses, _oracle, _solver, charge in PREFIX_BASELINES_RECORDED}
    class_names = ("n20-ov0", "n30-ov0", "n40-ov0")
    classes: dict[str, list[dict[str, Any]]] = {g: [] for g in class_names}
    singles: list[dict[str, Any]] = []
    kinds = {
        "suffix/flip-literal": "flip",
        "suffix/drop-clause": "drop",
        "suffix/rename-to-fresh": "rename",
    }
    for key in opened:
        r = by_id[key]
        family = r["family"]
        category = family
        extra: dict[str, Any] = {}
        if family in kinds:
            m = re.fullmatch(r"suffix-(flip|drop|rename)-(n\d+-ov\d)-(\d+)", key)
            if m is None or m.group(1) != kinds[family] or m.group(2) not in base:
                raise PackVerifyError("unexpected suffix instance " + key)
            g = m.group(2)
            delta = r["fallback_charge"] - base[g]
            if delta == 0 and g in classes:
                classes[g].append(r)
                continue
            if delta <= 0 or g not in ("n30-ov4", "n40-ov4"):
                raise PackVerifyError("unexpected open suffix row " + key)
            category = "ov4_excess_charge_suffix"
            extra = {"prefix_group": g, "prefix_baseline_charge": base[g],
                     "excess_charge": delta}
        elif family not in ("random3sat/4.26", "mod3-tseitin/unbalanced"):
            raise PackVerifyError("unexpected open row " + key)
        singles.append({
            "group_id": "singleton:" + key,
            "kind": "singleton",
            "category": category,
            "recorded_charge": r["fallback_charge"],
            "members": [key],
            "family": family,
            "oracle": r["oracle"],
            "state": "open",
            **extra,
        })

    groups: list[dict[str, Any]] = []
    for g in class_names:
        members = classes[g]
        oracle: dict[str, int] = {}
        for r in members:
            oracle[r["oracle"]] = oracle.get(r["oracle"], 0) + 1
        groups.append({
            "group_id": "prefix-only-" + g,
            "kind": "prefix_charge_class",
            "recorded_charge": base[g],
            "members": [r["instance"] for r in members],
            "charge_sum": sum(r["fallback_charge"] for r in members),
            "oracle": dict(sorted(oracle.items())),
            "state": "open",
        })
    groups.extend(singles)
    parts = []
    for category, name in (
        ("ov4_excess_charge_suffix", "ov4 excess-charge suffix rows"),
        ("random3sat/4.26", "random3sat/4.26"),
        ("mod3-tseitin/unbalanced", "mod3-tseitin/unbalanced"),
    ):
        sel = [by_id[s["members"][0]] for s in singles if s["category"] == category]
        parts.append({
            "category": category,
            "name": name,
            "rows": len(sel),
            "oracle": {v: sum(1 for r in sel if r["oracle"] == v) for v in ("SAT", "UNSAT")},
            "charge_sum": sum(r["fallback_charge"] for r in sel),
            "members": [r["instance"] for r in sel],
        })
    counts = {
        "rows": len(rows),
        "closed": res["n_closed"],
        "held": res["n_held"],
        "open": res["n_open"],
        "prefix_classes": len(class_names),
        "prefix_class_rows": sum(len(v) for v in classes.values()),
        "singleton_groups": len(singles),
        "groups": len(groups),
    }
    named = {"rows": len(singles), "parts": parts}
    return {
        "format": "pack-side.open-row-quotient.v0",
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "label": "grouping by prefix-only baseline charge, not formula equivalence",
        "formula_equivalence_claimed": False,
        "declared_bound": 100000,
        "rules_sha256": res["rules_sha256"],
        "residual_input_sha256": sha_obj([
            {k: r[k] for k in LEDGER_HEADER if k != "solver_ms"}
            for r in sorted(rows, key=lambda r: r["instance"])
        ]),
        "counts": counts,
        "open_charge_sum": sum(by_id[k]["fallback_charge"] for k in opened),
        "groups": groups,
        "named_residual": named,
        "all_partition_rows_open": True,
        "verdict": (
            "open rows partitioned by prefix-only baseline charge; this is grouping by prefix-only baseline charge, "
            "not formula equivalence; every row in the partition stays open; closed is never certified"
        ),
        "uncovered_stages": [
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
        ],
        "partition_sha256": sha_obj({"groups": groups, "named_residual": named, "counts": counts}),
    }


def check_open_row_quotient(pack_side: Path = HERE, ledger: Path = LEDGER) -> Checks:
    import io
    import tempfile

    ch = Checks("open-row-quotient")
    try:
        mine = recompute_open_row_quotient(ledger)
        before = ledger.read_bytes()
    except (PackVerifyError, OSError, ValueError, KeyError) as exc:
        ch.fail("C29", "ledger readable and quotient recomputable", str(exc))
        return ch

    ch.expect("C29", "recomputed counts", mine["counts"], {
        "rows": 97, "closed": 41, "held": 0, "open": 56, "prefix_classes": 3,
        "prefix_class_rows": 18, "singleton_groups": 38, "groups": 41})
    assigned = [m for g in mine["groups"] for m in g["members"]]
    ch.expect("C29", "every open row in exactly one group",
              (len(assigned), len(set(assigned))), (56, 56))

    extra = [] if ledger == pack_side.parent / "harness" / "136" / "ledger.csv" else [
        "--ledger", str(ledger)]
    code, out = run_target(["open_row_quotient.py", *extra, "--json", "--verify"], pack_side)
    ch.expect("C29", "open_row_quotient.py --json --verify exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C29", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C29", "printed record shape", "unexpected shape")
        return ch
    ch.expect("C29", "printed record fields", sorted(printed), sorted(mine))
    for key in mine:
        ch.expect("C29", "printed " + key + " equals recomputed", printed.get(key), mine[key])

    code, text = run_target(["open_row_quotient.py", *extra, "--verify"], pack_side)
    ch.expect("C29", "open_row_quotient.py --verify exit code", code, 0)
    for marker in (
        "rows: 97  closed: 41  held: 0  open: 56",
        "prefix charge classes: 3  rows in prefix charge classes: 18  singleton groups: 38  groups: 41",
        "label: grouping by prefix-only baseline charge, not formula equivalence",
        "named residual rows: 38",
        "  ov4 excess-charge suffix rows: 12  SAT: 0  UNSAT: 12",
        "  random3sat/4.26: 22  SAT: 10  UNSAT: 12",
        "  mod3-tseitin/unbalanced: 4  SAT: 0  UNSAT: 4",
        "uncovered stages (5):",
        "verify: ok",
    ):
        ch.expect("C29", "text report states " + marker.strip(), marker in text, True)

    # A changed charge in a temporary copy must be rejected.
    rows = read_ledger(ledger)
    changed = False
    for r in rows:
        if r["instance"] == "suffix-flip-n20-ov0-0":
            r["fallback_charge"] = r["fallback_charge"] + 1
            changed = True
    ch.expect("C29", "negative-control input changed", changed, True)
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(LEDGER_HEADER), lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    with tempfile.TemporaryDirectory(prefix="verify-open-row-quotient-") as tmp:
        broken = Path(tmp) / "ledger.csv"
        broken.write_text(stream.getvalue(), encoding="utf-8", newline="")
        code, rejected_out = run_target(
            ["open_row_quotient.py", "--ledger", str(broken), "--json", "--verify"], pack_side)
    ch.expect("C29", "negative control rejected", (code, rejected_out), (1, ""))
    ch.expect("C29", "ledger unchanged", ledger.read_bytes() == before, True)
    return ch


# ---------------------------------------------------------------------------
# (l) Mod3-Tseitin GF(3) check and N09
# ---------------------------------------------------------------------------


def _gf3_template(vs: list[int], charge: int) -> list[list[int]]:
    a, b, d = vs
    if charge == 0:
        return [[-a, b], [-b, a], [-b, d], [-d, b]]
    if charge == 1:
        return [[a, b, d], [-a, -b], [-a, -d], [-b, -d]]
    return [[-a, -b, -d], [a, b], [a, d], [b, d]]


def _gf3_saturates(block: list[list[int]], vs: list[int], charge: int) -> bool:
    # Compare truth sets: the block must equal the canonical constraint on every assignment.
    canonical_block = _gf3_template(vs, charge)
    for mask in range(8):
        value = {vs[j]: bool(mask & (1 << j)) for j in range(3)}
        actual = all(any(value[abs(l)] == (l > 0) for l in c) for c in block)
        wanted = all(any(value[abs(l)] == (l > 0) for l in c) for c in canonical_block)
        if actual != wanted:
            return False
    return True


def recompute_mod3_tseitin_gf3(root: Path = REPO) -> dict[str, Any]:
    ledger = root / "harness" / "136" / "ledger.csv"
    rows = read_ledger(ledger)
    res = evaluate(ledger_inputs(rows), LEDGER_SPEC, ())
    states = {e["key"]: e["state"] for e in res["residual"]}
    opened = sorted(e["key"] for e in res["residual"] if e["state"] == "open")
    names = sorted("tseitin3-N%d-s%d-%s" % (n, s, m)
                   for n in (6, 8, 10, 12) for s in range(3)
                   for m in ("balanced", "unbalanced"))
    selected = {r["instance"]: r for r in rows
                if r["family"].startswith("mod3-tseitin/") or r["instance"].startswith("tseitin3-")}
    directory = root / "harness" / "136" / "instances"
    if sorted(selected) != names or sorted(p.name for p in directory.glob("tseitin3-*")) != [
            n + ".cnf" for n in names]:
        raise PackVerifyError("mod3-tseitin input set differs")
    instances = []
    for name in names:
        r = selected[name]
        n = int(name.split("-")[1][1:])
        data = (directory / (name + ".cnf")).read_bytes()
        lines = data.decode("ascii").splitlines()
        if not lines or lines[0] != "p cnf %d %d" % (3 * n, 8 * n) or len(lines) != 1 + 8 * n:
            raise PackVerifyError(name + ": CNF dimensions differ")
        clauses = []
        for line in lines[1:]:
            vals = [int(t) for t in line.split()]
            if len(vals) < 2 or vals[-1] != 0 or any(v == 0 or abs(v) > 3 * n for v in vals[:-1]):
                raise PackVerifyError(name + ": malformed clause")
            clauses.append(vals[:-1])
        sides: list[list[list[int]]] = [[], []]
        charges: list[list[int]] = [[], []]
        for j in range(2 * n):
            block = clauses[j * 4:(j + 1) * 4]
            vs = sorted(set(abs(l) for c in block for l in c))
            if len(vs) != 3:
                raise PackVerifyError(name + ": vertex block does not have three variables")
            found = [c for c in (0, 1, 2) if _gf3_saturates(block, vs, c)]
            if len(found) != 1:
                raise PackVerifyError(name + ": vertex block is not a GF(3) constraint")
            side = int(j >= n)
            sides[side].append(vs)
            charges[side].append(found[0])
        for side in sides:
            if sorted(v for vs in side for v in vs) != list(range(1, 3 * n + 1)):
                raise PackVerifyError(name + ": edge incidence differs")
        sums = [sum(charges[0]) % 3, sum(charges[1]) % 3]
        mode = name.rsplit("-", 1)[1]
        if (r["family"] != "mod3-tseitin/" + mode or r["vars"] != 3 * n
                or r["clauses"] != 8 * n or sums != ([1, 0] if mode == "unbalanced" else [0, 0])):
            raise PackVerifyError(name + ": decoded CNF differs from ledger")
        imbalance = sums[0] != sums[1]
        if imbalance and r["oracle"] != "UNSAT":
            raise PackVerifyError(name + ": imbalance contradicts oracle")
        state = states.get(name, "closed")
        instances.append({
            "instance": name,
            "family": r["family"],
            "cnf_sha256": hashlib.sha256(data).hexdigest(),
            "variables": 3 * n,
            "clauses": 8 * n,
            "left_vertex_charges": charges[0],
            "right_vertex_charges": charges[1],
            "side_sums_mod3": sums,
            "gf3_imbalance_obstruction": imbalance,
            "state": state,
            "oracle": r["oracle"],
            "det_affine": r["det_affine"],
            "flag": "immediate GF(3) imbalance obstruction" if imbalance and state == "open" else "none",
        })

    by_id = {r["instance"]: r for r in rows}
    detectors = {}
    for d in ("det_binary", "det_local", "det_pair", "det_affine", "det_resolution"):
        vals = [by_id[k][d] for k in opened]
        if any(v not in (0, 1) for v in vals):
            raise PackVerifyError("invalid detector value")
        detectors[d] = {"cells": len(vals), "silent": vals.count(0)}
    rules = [{"rule": c["name"], "fields": sorted(set(a["field"] for a in c["atoms"]))}
             for c in LEDGER_SPEC["clauses"]]
    n09 = {
        "id": "N09",
        "open_rows": len(opened),
        "detectors": detectors,
        "cells": sum(d["cells"] for d in detectors.values()),
        "silent_cells": sum(d["silent"] for d in detectors.values()),
        "ledger_rules": rules,
        "ledger_rule_count": len(rules),
        "rules_reading_det_pair_or_det_affine": [
            r["rule"] for r in rules if "det_pair" in r["fields"] or "det_affine" in r["fields"]],
    }
    rec: dict[str, Any] = {
        "format": "pack-side.mod3-tseitin-gf3.v0",
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "declared_bound": 100000,
        "rules_sha256": res["rules_sha256"],
        "counts": {
            "rows": len(rows),
            "closed": res["n_closed"],
            "held": sum(1 for s in states.values() if s == "held"),
            "open": res["n_open"],
            "decoded": len(instances),
            "unbalanced": sum(1 for i in instances if i["side_sums_mod3"] == [1, 0]),
            "balanced": sum(1 for i in instances if i["side_sums_mod3"] == [0, 0]),
            "balanced_unsat": sum(1 for i in instances
                                  if not i["gf3_imbalance_obstruction"] and i["oracle"] == "UNSAT"),
            "det_affine_silent": sum(1 for i in instances if i["det_affine"] == 0),
        },
        "instances": instances,
        "open_rows_flagged": [i["instance"] for i in instances if i["flag"] != "none"],
        "upstream": {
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
        },
        "n09": n09,
        "verdict": (
            "stored mod3-tseitin CNFs decoded over GF(3); every open row stays open; "
            "the rule set and the declared bound 100000 are unchanged; closed is never certified"
        ),
        "uncovered_stages": [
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
        ],
    }
    rec["record_sha256"] = sha_obj(rec)
    return rec


def check_mod3_tseitin_gf3(pack_side: Path = HERE, ledger: Path = LEDGER) -> Checks:
    import tempfile

    ch = Checks("mod3-tseitin-gf3")
    root = pack_side.parent
    try:
        mine = recompute_mod3_tseitin_gf3(root)
    except (PackVerifyError, OSError, ValueError, KeyError, IndexError) as exc:
        ch.fail("C30", "stored CNFs and ledger readable and GF(3) record recomputable", str(exc))
        return ch
    ch.expect("C30", "recomputed counts", mine["counts"], {
        "rows": 97, "closed": 41, "held": 0, "open": 56, "decoded": 24,
        "unbalanced": 12, "balanced": 12, "balanced_unsat": 6, "det_affine_silent": 24})
    ch.expect("C30", "flagged open rows", mine["open_rows_flagged"], [
        "tseitin3-N10-s0-unbalanced", "tseitin3-N10-s2-unbalanced",
        "tseitin3-N12-s2-unbalanced", "tseitin3-N8-s2-unbalanced"])
    n09 = mine["n09"]
    ch.expect("C30", "N09 detector silence and ledger rules",
              (n09["open_rows"], n09["cells"], n09["silent_cells"],
               n09["ledger_rule_count"], n09["rules_reading_det_pair_or_det_affine"]),
              (56, 280, 280, 7, []))

    code, out = run_target(["mod3_tseitin_gf3.py", "--json", "--verify"], pack_side)
    ch.expect("C30", "mod3_tseitin_gf3.py --json --verify exit code", code, 0)
    try:
        printed = json.loads(out)
    except ValueError:
        ch.fail("C30", "printed record is JSON", "not valid JSON")
        return ch
    if not isinstance(printed, dict):
        ch.fail("C30", "printed record shape", "unexpected shape")
        return ch
    ch.expect("C30", "printed record fields", sorted(printed), sorted(mine))
    for key in mine:
        ch.expect("C30", "printed " + key + " equals recomputed", printed.get(key), mine[key])

    marker = ("N09 detector silence: 280/280 cells on 56 open rows; "
              "ledger rules reading det_pair or det_affine: 0/7")
    code, text = run_target(["mod3_tseitin_gf3.py", "--verify"], pack_side)
    ch.expect("C30", "mod3_tseitin_gf3.py --verify exit code", code, 0)
    for m in (
        "decoded mod3-tseitin CNFs: 24",
        "unbalanced: 12  side sums mod 3: (1,0)",
        "balanced: 12  side sums mod 3: (0,0)",
        "open rows with immediate GF(3) imbalance obstruction: 4",
        "upstream det_affine (pinned ca37916): parity over GF(2) only",
        marker,
        "verify: ok",
    ):
        ch.expect("C30", "text report states " + m, m in text, True)
    code, out = run_target(["mod3_tseitin_gf3.py", "--n09", "--verify"], pack_side)
    ch.expect("C30", "N09 recheck", (code, out), (0, marker + "\nverify: ok\n"))
    try:
        recorded = [l for l in (pack_side / "checked_negative_results.md").read_text(
            encoding="utf-8").splitlines() if l.startswith("| N09 |")]
        cells = [c.strip() for c in recorded[0].strip().strip("|").split(" | ")] if len(recorded) == 1 else []
    except OSError:
        cells = []
    ch.expect("C30", "N09 recorded row", (len(cells), len(cells) == 7 and
              (chr(96) + marker + chr(96)) in cells[4]), (7, True))

    target = Path("harness/136/instances/tseitin3-N8-s2-unbalanced.cnf")
    original = (root / target).read_bytes()
    with tempfile.TemporaryDirectory(prefix="verify-mod3-tseitin-gf3-") as tmp:
        copy = Path(tmp)
        (copy / target).parent.mkdir(parents=True)
        (copy / "pack_side").mkdir()
        shutil.copy2(root / "harness/136/ledger.csv", copy / "harness/136/ledger.csv")
        shutil.copy2(pack_side / "checked_negative_results.md", copy / "pack_side/checked_negative_results.md")
        for p in (root / "harness/136/instances").glob("tseitin3-*.cnf"):
            shutil.copy2(p, copy / "harness/136/instances" / p.name)
        (copy / target).write_bytes(_nc_break(original, "mod3_cnf_balanced"))
        ch.expect("C30", "negative-control input changed", (copy / target).read_bytes() != original, True)
        code, rejected = run_target(
            ["mod3_tseitin_gf3.py", "--root", str(copy), "--json", "--verify"], pack_side)
        ch.expect("C30", "negative control rejected", (code, rejected), (1, ""))
    ch.expect("C30", "stored CNF unchanged", (root / target).read_bytes() == original, True)
    return ch


# ---------------------------------------------------------------------------
# (m) Dual-checker agreement record
# ---------------------------------------------------------------------------

_DC_IMPORT_CACHE: dict[tuple[str, str, str], set[str]] = {}


def _dc_imports(root: Path, entries: list[str]) -> set[str]:
    result: set[str] = set()
    pending = list(entries)
    while pending:
        module = pending.pop()
        if module in result:
            continue
        result.add(module)
        key = (str(root), module, hashlib.sha256((root / module).read_bytes()).hexdigest())
        if key not in _DC_IMPORT_CACHE:
            if len(_DC_IMPORT_CACHE) >= 256:
                _DC_IMPORT_CACHE.clear()
            _DC_IMPORT_CACHE[key] = _dc_direct(root, module)[0]
        pending.extend(_DC_IMPORT_CACHE[key] - result)
    return result


def _dc_bodies(root: Path, module: str) -> list[tuple[str, str]]:
    out = []
    if not module.endswith(".py"):
        return out
    for fn in ast.walk(ast.parse((root / module).read_text(encoding="utf-8"))):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        statements = fn.body
        if statements and isinstance(statements[0], ast.Expr) \
                and isinstance(statements[0].value, ast.Constant) \
                and isinstance(statements[0].value.value, str):
            statements = statements[1:]
        block = ast.Module(body=statements, type_ignores=[])
        if len(list(ast.walk(block))) >= 40:
            key = hashlib.sha256(ast.dump(block).encode("utf-8")).hexdigest()
            out.append((key, module + ":" + fn.name))
    return out


_DC_TRACE = r'''
import atexit as _ax, json as _js, os as _os, sys as _sy
_root = _os.environ.get("PACK_SIDE_SEPARATE_TRACE")
if _root:
    _file = _os.path.join(_root, str(_os.getpid()) + ".trace")
    _active = False
    _known = set()

    def _emit(values):
        global _active
        _active = True
        try:
            handle = _os.open(_file, _os.O_WRONLY | _os.O_APPEND | _os.O_CREAT, 0o600)
            try:
                data = (_js.dumps(values) + "\n").encode("utf-8")
                while data:
                    data = data[_os.write(handle, data):]
            finally:
                _os.close(handle)
        except BaseException:
            _os._exit(71)
        finally:
            _active = False

    def _observe(kind, values):
        if _active or (kind != "open" and kind != "exec"):
            return
        try:
            if kind == "exec":
                code = values[0]
                if code.co_name != "<module>" or not code.co_filename:
                    return
                value = ("code", _os.getpid(), _os.path.abspath(code.co_filename))
            else:
                target = values[0]
                if target is None or isinstance(target, int):
                    return
                path = _os.path.abspath(_os.fsdecode(target))
                if path.startswith(_root + _os.sep):
                    return
                mode = values[1]
                flag = values[2] if len(values) > 2 and isinstance(values[2], int) else 0
                readable = ("r" in mode or "+" in mode) if isinstance(mode, str) else (
                    flag & _os.O_ACCMODE != _os.O_WRONLY)
                if not readable:
                    return
                value = ("read", _os.getpid(), path)
            if value not in _known:
                _emit(value)
                _known.add(value)
        except BaseException:
            _os._exit(71)

    try:
        _arguments = list(_sy.orig_argv[1:])
        _entry = ""
        _i = 0
        while _i < len(_arguments):
            _word = _arguments[_i]
            if _word in ("-W", "-X"):
                _i += 2
                continue
            if not _word.startswith("-"):
                _entry = _os.path.abspath(_word)
                break
            _i += 1
        _emit(("start", _os.getpid(), _os.getppid(), _entry))
        _sy.addaudithook(_observe)
        _ax.register(lambda: _emit(("end", _os.getpid())))
    except BaseException:
        _os._exit(71)
'''


def _dc_relative(root: Path, raw: str) -> str | None:
    path = Path(os.path.abspath(raw))
    if path.suffix == ".pyc" and "__pycache__" in path.parts:
        parts = path.parts
        index = parts.index("__pycache__")
        path = Path(*parts[:index], path.name.split(".")[0] + ".py")
    if path.is_relative_to(root):
        return path.relative_to(root).as_posix() if path.is_file() else None
    parts = path.parts
    for index in range(1, len(parts) - 1):
        if parts[index] not in ("harness", "pack_side"):
            continue
        relative = Path(*parts[index:])
        if (root / relative).is_file() and (parts[index] == "harness" or len(relative.parts) == 2):
            return relative.as_posix()
    if path.name == "SPLIT.json" or (path.name.startswith("split-C") and path.name.endswith(".json")):
        return "<split record>"
    return None


def _dc_derive(pack_side: Path, registry_kinds: dict[str, str],
               executable: dict[str, Any], mapping: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Derive every row's verdicts and analysis from this verifier's own traced runs."""
    import itertools
    import tempfile
    import threading
    from concurrent.futures import ThreadPoolExecutor

    root = pack_side.parent.resolve()
    pack = root / "pack_side"
    counter = itertools.count()
    lock = threading.Lock()

    with tempfile.TemporaryDirectory(prefix="verify-dual-trace-") as tmp:
        base = Path(tmp)
        hooks = base / "hooks"
        hooks.mkdir()
        (hooks / "sitecustomize.py").write_text(_DC_TRACE, encoding="utf-8")

        def launch(args: list[str]) -> tuple[subprocess.CompletedProcess, Path]:
            with lock:
                folder = base / str(next(counter))
            folder.mkdir()
            env = dict(os.environ)
            env.update({"PYTHONDONTWRITEBYTECODE": "1",
                        "PACK_SIDE_SEPARATE_TRACE": str(folder),
                        "PACK_SIDE_DUAL_CHECKER_ACTIVE": "1"})
            previous = env.get("PYTHONPATH")
            env["PYTHONPATH"] = str(hooks) + (os.pathsep + previous if previous else "")
            try:
                process = subprocess.Popen([sys.executable, *args], cwd=pack, env=env,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            except OSError as exc:
                raise ValueError("separate trace could not start %s" % args[0]) from exc
            try:
                stdout, stderr = process.communicate(timeout=600)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise ValueError("separate trace timed out: %s" % args[0])
            (folder / "root").write_text(str(process.pid), encoding="ascii")
            return subprocess.CompletedProcess(args, process.returncode, stdout, stderr), folder

        def collect(folders: list[Path], descendants: bool) -> dict[str, list[str]]:
            code: set[str] = set()
            reads: set[str] = set()
            comparisons: set[str] = set()

            def add(target: set[str], raw: str) -> None:
                if raw:
                    relative = _dc_relative(root, raw)
                    if relative is not None:
                        target.add(relative)

            for folder in folders:
                root_pid = int((folder / "root").read_text(encoding="ascii"))
                starts: dict[int, tuple[int, str]] = {}
                ends: set[int] = set()
                events = []
                for file in sorted(folder.glob("*.trace")):
                    for line in file.read_text(encoding="utf-8").splitlines():
                        event = json.loads(line)
                        if not isinstance(event, list) or not event:
                            raise ValueError("malformed separate trace")
                        kind = event[0]
                        if kind == "start" and len(event) == 4:
                            starts[event[1]] = (event[2], event[3])
                        elif kind == "end" and len(event) == 2:
                            ends.add(event[1])
                        elif kind in ("read", "code") and len(event) == 3:
                            events.append(event)
                        else:
                            raise ValueError("malformed separate trace")
                if root_pid not in starts or set(starts) != ends:
                    raise ValueError("separate trace is missing or incomplete")
                included = {root_pid}
                if descendants:
                    changed = True
                    while changed:
                        before = len(included)
                        included.update(pid for pid, (parent, _) in starts.items() if parent in included)
                        changed = len(included) != before
                for pid, (_, entry) in starts.items():
                    add(code if pid in included else comparisons, entry)
                for kind, pid, raw in events:
                    if pid in included:
                        add(code if kind == "code" else reads, raw)
            return {"code": sorted(code), "reads": sorted(reads - code),
                    "comparisons": sorted(comparisons)}

        def primary(cid: str) -> tuple[str, dict[str, list[str]], list[str]]:
            exp = executable[cid]
            good = True
            folders = []
            with tempfile.TemporaryDirectory(prefix="verify-dual-split-") as split_tmp:
                split = Path(split_tmp) / "SPLIT.json"
                for step in exp["steps"]:
                    result, folder = launch([arg.replace("{split}", str(split)) for arg in step["args"]])
                    folders.append(folder)
                    good = good and result.returncode == step["exit_code"]
                    good = good and all(marker in result.stdout for marker in step["stdout_markers"])
                    normalized = result.stdout.replace(str(root), "<repo>")
                    normalized = re.sub(r"^(solver_ms\b[^\n]*\):).*$", r"\1 <timing>",
                                        normalized, flags=re.MULTILINE)
                    if step.get("stdout_sha256") is not None:
                        good = good and hashlib.sha256(normalized.encode("utf-8")).hexdigest() == step["stdout_sha256"]
                    if "--emit-split" in step["args"]:
                        split.write_text(result.stdout, encoding="utf-8")
                    if step.get("file_sha256") is not None:
                        good = good and split.is_file() and hashlib.sha256(
                            split.read_bytes()).hexdigest() == step["file_sha256"]
            files = []
            for item in exp["file_checks"]:
                files.append(item["path"])
                path = root / item["path"]
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                    good = False
            return ("passed" if good else "failed"), collect(folders, True), files

        def secondary(section: str) -> tuple[dict[str, str], dict[str, list[str]]]:
            result, folder = launch(["verify_pack_computations.py", "--" + section, "--json"])
            data = json.loads(result.stdout)
            if not isinstance(data, dict) or data.get("sections") != [section] \
                    or not isinstance(data.get("claims"), dict) or result.returncode not in (0, 1):
                raise ValueError("separate trace received no usable result for " + section)
            verdicts = {}
            for cid, value in data["claims"].items():
                if not isinstance(value, dict) or type(value.get("checks")) is not int \
                        or type(value.get("failed")) is not int:
                    raise ValueError("separate trace received an invalid verdict")
                verdicts[cid] = "passed" if value["checks"] > 0 and value["failed"] == 0 else "failed"
            if result.returncode == 0 and "failed" in verdicts.values():
                raise ValueError("separate trace received contradictory verdicts")
            if result.returncode == 1 and all(v == "passed" for v in verdicts.values()):
                verdicts = {cid: "failed" for cid in verdicts}
            return verdicts, collect([folder], False)

        ids = [cid for cid in registry_kinds if cid != "C31"]
        run_ids = [cid for cid in ids if cid in executable]
        sections = sorted({mapping[cid] for cid in run_ids if cid in mapping})
        run_ids.sort(key=lambda cid: (cid != "C28", cid))
        sections.sort(key=lambda section: (section != "negative-control", section))
        with ThreadPoolExecutor(max_workers=8) as pool:
            first_jobs = {}
            for cid in run_ids[:1]:
                first_jobs[cid] = pool.submit(primary, cid)
            second_jobs = {section: pool.submit(secondary, section) for section in sections}
            for cid in run_ids[1:]:
                first_jobs[cid] = pool.submit(primary, cid)
            first_results = {cid: job.result() for cid, job in first_jobs.items()}
            second_results = {section: job.result() for section, job in second_jobs.items()}

    closure_cache: dict[str, tuple[set[str], set[str]]] = {}

    def describe(entries: list[str], traced: dict[str, list[str]],
                 extra: list[str]) -> dict[str, Any]:
        # Close over each entry through the module graph derived below.
        code = set(traced["code"])
        dynamic: set[str] = set()
        todo = list(entries) + [m for m in traced["code"] if m.endswith(".py")]
        visited: set[str] = set()
        while todo:
            module = todo.pop()
            if module in visited:
                continue
            visited.add(module)
            if module not in closure_cache:
                closure_cache[module] = _dc_direct(root, module)
            dependencies, loads = closure_cache[module]
            code.add(module)
            dynamic.update(loads)
            todo.extend(dependencies - visited)
        return {"checkers": list(entries), "code": sorted(code),
                "dynamic_loading": sorted(dynamic),
                "inputs": sorted((set(traced["reads"]) | set(extra)) - code),
                "comparison_subprocesses": traced["comparisons"]}

    derived: dict[str, dict[str, Any]] = {}
    for cid in ids:
        if cid not in executable:
            derived[cid] = {"coverage": "none", "verdicts": []}
            continue
        verdict, traced, files = first_results[cid]
        entries = list(dict.fromkeys("pack_side/" + step["args"][0] for step in executable[cid]["steps"]))
        item: dict[str, Any] = {"coverage": "single-checker",
                                "verdicts": [{"checker": entries, "verdict": verdict}]}
        if cid in mapping:
            section = mapping[cid]
            verdicts, second_trace = second_results[section]
            if cid not in verdicts:
                raise ValueError("separate trace omitted " + cid)
            second = "pack_side/verify_pack_computations.py"
            item["coverage"] = "two-checkers"
            item["verdicts"].append({"checker": [second], "verdict": verdicts[cid]})
            item["analysis"] = {"first": describe(entries, traced, files),
                                "second": describe([second], second_trace, [])}
        derived[cid] = item
    for section, (verdicts, _) in second_results.items():
        if set(verdicts) - set(mapping):
            raise ValueError("separate trace returned unmapped rows for " + section)
    return derived


def _dc_direct(root: Path, module: str) -> tuple[set[str], set[str]]:
    tree = ast.parse((root / module).read_text(encoding="utf-8"))
    names: list[str] = []
    dynamic: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                dynamic.add(module)
            if node.module:
                names.append(node.module)
            else:
                names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            function = node.func
            name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
            if name in ("__import__", "import_module"):
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    names.append(node.args[0].value)
                else:
                    dynamic.add(module)
            elif name in ("spec_from_file_location", "run_path", "run_module"):
                dynamic.add(module)
    dependencies = set()
    for name in names:
        filename = name.split(".")[0] + ".py"
        for candidate in ("pack_side/" + filename, filename):
            if (root / candidate).is_file():
                dependencies.add(candidate)
                break
    return dependencies, dynamic

def check_dual_checker_agreement(pack_side: Path = HERE,
                                 previous_output: tuple[int, str] | None = None) -> Checks:
    import tempfile

    ch = Checks("dual-checker-agreement")
    root = pack_side.parent
    try:
        tree = ast.parse((pack_side / "claim_recheck_audit.py").read_text(encoding="utf-8"))
        registry = {}
        for stmt in tree.body:
            targets = stmt.targets if isinstance(stmt, ast.Assign) else (
                [stmt.target] if isinstance(stmt, ast.AnnAssign) else [])
            for target in targets:
                if isinstance(target, ast.Name) and target.id in ("CLAIMS", "SEPARATE_PACK_CLAIMS"):
                    registry[target.id] = stmt.value
        kinds = {}
        for call in registry["CLAIMS"].elts:
            cid = ast.literal_eval(call.args[0])
            node = call.args[3]
            kinds[cid] = node.id if isinstance(node, ast.Name) else ast.literal_eval(node)
        mapping = ast.literal_eval(registry["SEPARATE_PACK_CLAIMS"])
        executable = {e["claim_id"]: e for e in
                      recompute_preregistered_expectations(pack_side / "claim_recheck_audit.py")}
        from concurrent.futures import ThreadPoolExecutor
        # The target output and this verifier's own traced runs are separate processes.
        with ThreadPoolExecutor(max_workers=1) as pool:
            own = pool.submit(_dc_derive, pack_side, kinds, executable, mapping)
            if previous_output is None:
                code, out = run_target(["dual_checker_agreement.py", "--json", "--verify"], pack_side)
            else:
                # The output printed by C31 earlier in this same audit.
                code, out = previous_output
            derived = own.result()
        ch.expect("C31", "dual_checker_agreement.py --json --verify exit code", code, 0)
        rec = json.loads(out)
        if not isinstance(rec, dict):
            raise ValueError("printed record is not an object")
        body = {k: v for k, v in rec.items() if k != "record_sha256"}
        ch.expect("C31", "format", rec.get("format"), "pack-side.dual-checker-agreement.v0")
        ch.expect("C31", "record digest", rec.get("record_sha256"), sha_obj(body))
        ch.expect("C31", "record ok", rec.get("ok"), True)
        ch.expect("C31", "full record", "scope" in rec, False)
        ch.expect("C31", "separate verifier covers C31", mapping.get("C31"), "dual-checker-agreement")
        ch.expect("C31", "self row excluded", rec.get("excluded_self", {}).get("claim_id"), "C31")
        expected_ids = [cid for cid in kinds if cid != "C31"]
        rows = rec["rows"]
        ch.expect("C31", "covered audit rows", [r["claim_id"] for r in rows], expected_ids)

        derived_problems = []
        for row in rows:
            cid = row["claim_id"]
            mine = derived.get(cid)
            if mine is None:
                derived_problems.append(cid + ": no separately derived row")
                continue
            for field in ("coverage", "verdicts"):
                if canon(row.get(field)) != canon(mine[field]):
                    derived_problems.append(cid + ": recorded " + field + " differs from separate trace")
            if mine["coverage"] == "two-checkers":
                if canon(row.get("analysis")) != canon(mine["analysis"]):
                    derived_problems.append(cid + ": recorded analysis differs from separate trace")
            elif "analysis" in row or "sharing" in row:
                derived_problems.append(cid + ": unexpected recorded analysis or sharing")
        ch.expect("C31", "analysis and verdicts equal separately traced execution", derived_problems, [])

        totals = {k: 0 for k in (
            "audit_rows_covered", "two_checker_rows", "single_checker_rows", "commentary_only_rows",
            "agreements", "consistency_checks", "independent_agreements", "disagreements",
            "shared_code_pairs", "shared_input_pairs", "failed_rows")}
        problems = []
        body_cache: dict[str, list[tuple[str, str]]] = {}
        for row in rows:
            cid = row["claim_id"]
            totals["audit_rows_covered"] += 1
            if cid not in executable:
                totals["commentary_only_rows"] += 1
                want = ("none", "commentary-only", None, False, False, True)
                if row.get("verdicts") != []:
                    problems.append(cid + ": commentary-only verdicts")
            elif cid not in mapping:
                totals["single_checker_rows"] += 1
                entries = list(dict.fromkeys("pack_side/" + s["args"][0] for s in executable[cid]["steps"]))
                want = ("single-checker", "single-checker", None, False, False, True)
                if row.get("verdicts") != [{"checker": entries, "verdict": "passed"}]:
                    problems.append(cid + ": single-checker verdict")
            else:
                totals["two_checker_rows"] += 1
                entries = list(dict.fromkeys("pack_side/" + s["args"][0] for s in executable[cid]["steps"]))
                second = "pack_side/verify_pack_computations.py"
                if row.get("verdicts") != [
                    {"checker": entries, "verdict": "passed"},
                    {"checker": [second], "verdict": "passed"},
                ]:
                    problems.append(cid + ": checker verdicts")
                if row.get("second_checker_section") != mapping[cid]:
                    problems.append(cid + ": second checker section")
                mine = derived.get(cid, {})
                if mine.get("coverage") != "two-checkers":
                    raise ValueError(cid + ": separate trace has no two-checker analysis")
                a = mine["analysis"]["first"]
                b = mine["analysis"]["second"]
                if a["checkers"] != entries or b["checkers"] != [second]:
                    problems.append(cid + ": analyzed checkers")
                for side in (a, b):
                    if not _dc_imports(root, side["checkers"]).issubset(set(side["code"])):
                        problems.append(cid + ": imported code omitted")
                ca, cb = set(a["code"]), set(b["code"])
                ia, ib = set(a["inputs"]), set(b["inputs"])
                common_code = sorted(ca & cb)
                common_inputs = sorted(f for f in (ia | ib)
                                       if (f in ia or f in ca) and (f in ib or f in cb))
                share = row["sharing"]
                bodies = []
                pair_bodies: list[dict[str, list[str]]] = []
                for modules in (sorted(ca), sorted(cb)):
                    found: dict[str, list[str]] = {}
                    for module in modules:
                        if module not in body_cache:
                            body_cache[module] = _dc_bodies(root, module)
                        for key, label in body_cache[module]:
                            found.setdefault(key, []).append(label)
                    pair_bodies.append(found)
                for key in pair_bodies[0].keys() & pair_bodies[1].keys():
                    for x in pair_bodies[0][key]:
                        for y in pair_bodies[1][key]:
                            if x.split(":", 1)[0] != y.split(":", 1)[0]:
                                bodies.append([x, y])
                shared_code = bool(common_code or bodies)
                shared_inputs = bool(common_inputs)
                expected_share = {
                    "shared_code": common_code,
                    "identical_function_bodies": sorted(bodies),
                    "shared_inputs": common_inputs,
                    "shares_code": shared_code,
                    "shares_inputs": shared_inputs,
                    "second_checker_compares_with_first_output":
                        bool(set(b["comparison_subprocesses"]) & set(entries)),
                }
                if share != expected_share:
                    problems.append(cid + ": sharing differs")
                status = "consistency-check" if shared_code or shared_inputs else "independent-agreement"
                independent = status == "independent-agreement"
                totals["agreements"] += 1
                totals["independent_agreements" if independent else "consistency_checks"] += 1
                totals["shared_code_pairs"] += int(shared_code)
                totals["shared_input_pairs"] += int(shared_inputs)
                want = ("two-checkers", status, True, True, independent, True)
            got = tuple(row.get(k) for k in (
                "coverage", "status", "agree", "counted_as_agreement", "counted_as_independent", "ok"))
            if got != want:
                problems.append(cid + ": classification %r, expected %r" % (got, want))
        ch.expect("C31", "rows and sharing", problems, [])
        ch.expect("C31", "counts", rec.get("counts"), totals)

        code, text = run_target(["dual_checker_agreement.py", "--control-row", "--verify"], pack_side)
        ch.expect("C31", "control-row baseline text", code, 0)
        ch.expect("C31", "control-row baseline reports agreement",
                  "C01  two-checkers  verdicts=passed,passed  agree=true" in text and "verify: ok" in text,
                  True)
        with tempfile.TemporaryDirectory(prefix="verify-dual-checker-") as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(pack_side, copy / "pack_side",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            target = copy / _nc_target("dual_checker_independence_swapped")
            original = target.read_bytes()
            target.write_bytes(_nc_break(original, "dual_checker_independence_swapped"))
            code, rejected = run_target(
                ["dual_checker_agreement.py", "--control-row", "--json", "--verify"], copy / "pack_side")
            ch.expect("C31", "swapped independence labels rejected", (code, rejected), (1, ""))
            code, observed = run_target(
                ["dual_checker_agreement.py", "--control-row", "--json"], copy / "pack_side")
            data = json.loads(observed)
            altered = {r["claim_id"]: r for r in data["rows"]}
            ch.expect("C31", "independence-label control changes recorded labels",
                      [altered[cid]["status"] for cid in ("C01", "C02")],
                      ["consistency-check", "independent-agreement"])
        ch.expect("C31", "uncovered stages",
                  [s.get("stage") for s in rec.get("uncovered_stages", [])],
                  ["python_runtime_and_host", "embedded_declarations", "output_comparison",
                   "verifier_section_inputs", "unexecuted_paths", "statement_anchors", "stray_files",
                   "repository_state_outside_run"])
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, SyntaxError,
            PackVerifyError) as exc:
        ch.fail("C31", "dual-checker agreement record readable and checkable",
                "%s: %s" % (type(exc).__name__, exc))
    return ch


# ---------------------------------------------------------------------------
# Record and CLI
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# (n) Kernel switch liveness record
# ---------------------------------------------------------------------------

_KL_OBS = ("node_E", "mean_E", "ema", "load_E", "contain_E", "gate_frac_on")
_KL_SWITCHES = ("holonomy", "clock_coupling", "ness", "ness_nonlinear", "seed", "load", "theta_fast_shift",
                "theta_mid_shift", "theta_slow_shift", "gate_close_branch", "gate_held_open", "gate_held_closed",
                "thesis_deferred")
_KL_AUX = "holonomy_linear_uniform"
_KL_PROBES = [["RK45", 2e-5, 2e-6], ["RK45", 5e-6, 5e-7], ["RK45", 1e-6, 1e-7], ["RK45", 1e-7, 1e-8],
              ["RK45", 1e-8, 1e-10], ["DOP853", None, None], ["Radau", None, None], ["LSODA", None, None]]


def _kl_const(src: str, name: str) -> float:
    m = re.search(r"^%s = (.+)$" % re.escape(name), src, flags=re.M)
    if m is None:
        raise PackVerifyError("kernel constant %s not found" % name)
    return float(eval(m.group(1), {"__builtins__": {}}, {}))


def _kl_band(delta: float, floor: float, live_weak: float, margin: float) -> str:
    if delta == 0.0:
        return "zero"
    if delta <= floor:
        return "noise"
    return "WEAK" if delta <= max(live_weak, margin * floor) else "LIVE"


def _kl_segment(src: str, name: str, cls: str | None = None) -> str:
    tree = ast.parse(src)
    nodes: list[ast.AST] = tree.body
    if cls is not None:
        nodes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls][0].body
    hit = [n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(hit) != 1:
        raise PackVerifyError("kernel function %s not found" % name)
    return ast.get_source_segment(src, hit[0]) or ""


def recompute_kernel_structure(src: str) -> dict[str, Any]:
    """Separate reading of the kernel source for the structural zeros (text, not imports)."""
    n = int(_kl_const(src, "N"))
    out: dict[str, Any] = {"N": n}
    # Z1: every theta[2] read sits in dtheta_dt on a line that assigns dth[2].
    lines = src.splitlines()
    dth = _kl_segment(src, "dtheta_dt")
    slow = [l.strip() for l in lines if re.search(r"theta\)?\[2\]", l)]
    out["theta2_lines"] = slow
    out["theta2_only_own_rate"] = bool(slow) and all(l.startswith("dth[2] =") and l in dth for l in slow)
    hol = _kl_segment(src, "face_holonomy")
    out["holonomy_theta_index"] = sorted(set(re.findall(r"theta, dtype=float\)\[(\d)\]", hol)))
    gate = _kl_segment(src, "__call__", cls="HysteresisGate")
    body = gate.split(":", 1)[1]
    out["gate_reads_mean_only"] = len(re.findall(r"\bE\b", body)) == body.count("np.mean(E)") and "np.mean(E)" in body \
        and "theta" not in body
    out["holonomy_gated"] = 'g * _as_N(faces["holonomy"])' in _kl_segment(src, "dE_dt")
    # Z2: column sums of the skew part of the default cycle, in exact integers (2K).
    graph = _kl_segment(src, "default_graph")
    kfun = _kl_segment(src, "_K")
    cycle = "A[i, (i + 1) % N] = 1.0" in graph and "0.5 * (A - A.T)" in kfun
    sums = []
    for j in range(n):
        sums.append(sum((1 if (i + 1) % n == j else 0) - (1 if (j + 1) % n == i else 0) for i in range(n)))
    out["skew_column_sums_zero"] = cycle and all(v == 0 for v in sums)
    ness = _kl_segment(src, "face_ness")
    out["ness_linear_part_only_when_gamma_zero"] = "KAPPA_N * (E_STAR - E) - GAMMA_N * (E - E.mean()) ** 2 * E" in ness \
        and "raw * (1.0 - load)" in ness and "_seed_mask(graph)" in _kl_segment(src, "face_seed") \
        and "_load_mask(graph)" in _kl_segment(src, "face_load")
    return out


def _kl_problems(rec: Any, src: str, kernel_sha: str) -> list[str]:
    p: list[str] = []
    if not isinstance(rec, dict) or rec.get("format") != "pack-side.kernel-liveness-record.v0":
        return ["format"]
    k = rec.get("kernel", {})
    if k.get("sha256") != kernel_sha:
        p.append("kernel sha256")
    lw = _kl_const(src, "LIVE_WEAK")
    rtol = _kl_const(src, "RTOL")
    for name in ("RTOL", "ATOL", "LIVE_WEAK", "GATE_ON", "GATE_OFF"):
        if k.get(name) != _kl_const(src, name):
            p.append("kernel constant " + name)
    rule = rec.get("rule", {})
    margin = rule.get("margin")
    if margin != 10.0 or rule.get("floor_probes") != _KL_PROBES or rule.get("observables") != list(_KL_OBS) \
            or rule.get("starts") != ["cold", "colder", "hot"]:
        p.append("declared rule")
        return p
    st = recompute_kernel_structure(src)
    want_zero = []
    if st["theta2_only_own_rate"] and st["holonomy_theta_index"] == ["1"]:
        want_zero.append(("Z1", "theta_slow_shift", list(_KL_OBS)))
    if st["skew_column_sums_zero"]:
        want_zero.append(("Z2", None, None))
        if st["gate_reads_mean_only"] and st["holonomy_gated"]:
            want_zero.append(("Z3", None, None))
        if st["ness_linear_part_only_when_gamma_zero"]:
            want_zero.append(("Z4", _KL_AUX, ["mean_E", "ema", "gate_frac_on"]))
    got_zero = [(z.get("id"), z.get("covers", {}).get("switch"), z.get("covers", {}).get("observables"))
                for z in rec.get("structural_zeros", [])]
    if got_zero != want_zero:
        p.append("structural zeros %r, separate reading gives %r" % (got_zero, want_zero))
    readers = rec.get("read_drive_map", {}).get("readers", {})
    if readers.get("theta[2]") != ["clock_rate_2"] or readers.get("mean(E)") != ["gate"] \
            or readers.get("gate") != ["holonomy"]:
        p.append("read/drive map readers")
    covered = {sw: obs for _, sw, obs in want_zero if sw}
    counts = {"zero": 0, "noise": 0, "WEAK": 0, "LIVE": 0, "structural-zero": 0}
    above: list[str] = []
    starts = rec.get("starts", {})
    if sorted(starts) != ["cold", "colder", "hot"]:
        return p + ["starts"]
    for start in ("cold", "colder", "hot"):
        s = starts[start]
        ladder = s.get("ladder", [])
        if [[r.get("method"), r.get("rtol"), r.get("atol")] for r in ladder] != _KL_PROBES:
            p.append(start + " floor probes")
            continue
        floor = {o: max(float(r["delta"][o]) for r in ladder) for o in _KL_OBS}
        if s.get("floor") != floor:
            p.append(start + " floor")
        if sorted(s.get("switches", {})) != sorted(_KL_SWITCHES) or sorted(s.get("aux", {})) != [_KL_AUX]:
            p.append(start + " rows")
            continue
        rows = [(n, r, floor, True) for n, r in s["switches"].items()]
        rows += [(n, r, r.get("floor", {}), False) for n, r in s["aux"].items()]
        for name, row, fl, counted in rows:
            for o in _KL_OBS:
                band = _kl_band(float(row["delta"][o]), float(fl[o]), lw, margin)
                final = "structural-zero" if o in covered.get(name, []) else band
                if row.get("measured_class", {}).get(o) != band or row.get("class", {}).get(o) != final:
                    p.append("%s/%s/%s class" % (start, name, o))
                if counted:
                    counts[final] += 1
                if final == "structural-zero" and band not in ("zero", "noise"):
                    above.append("%s/%s/%s" % (start, name, o))
        hm = s.get("base", {}).get("holonomy_direct_mean_rate_max")
        if not isinstance(hm, float) or abs(hm) > 1e-15:
            p.append(start + " holonomy direct mean rate")
    summ = rec.get("summary", {})
    if summ.get("classes") != counts or summ.get("cells") != sum(counts.values()) \
            or summ.get("structural_zero_cells_above_floor") != above:
        p.append("summary")
    obs = rec.get("observation", {})
    cf = float(starts["colder"]["floor"]["ema"]) if "floor" in starts["colder"] else -1.0
    if obs.get("kernel_RTOL") != rtol or obs.get("colder_floor_ema") != cf \
            or obs.get("kernel_RTOL_below_colder_floor") != (rtol < cf):
        p.append("observation")
    if rec.get("rows_closed") != 0 or rec.get("bound") != 100000:
        p.append("rows closed / bound")
    return p


def check_kernel_liveness(pack_side: Path = HERE) -> Checks:
    import tempfile

    ch = Checks("kernel-liveness")
    root = pack_side.parent
    path = pack_side / "kernel_liveness_record.json"
    try:
        raw = path.read_bytes()
        rec = json.loads(raw.decode("utf-8"))
        src_bytes = (root / "coherence_pump.py").read_bytes()
        src = src_bytes.decode("utf-8")
        problems = _kl_problems(rec, src, hashlib.sha256(src_bytes).hexdigest())
        structure = recompute_kernel_structure(src)
    except (PackVerifyError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        ch.fail("C32", "record and kernel source readable and record recomputable", str(exc))
        return ch
    ch.expect("C32", "record recomputed from its stored deltas and the kernel source", problems, [])
    ch.expect("C32", "theta[2] read only by its own rate", structure["theta2_only_own_rate"], True)
    ch.expect("C32", "holonomy reads theta index", structure["holonomy_theta_index"], ["1"])
    ch.expect("C32", "gate reads only np.mean(E)", structure["gate_reads_mean_only"], True)
    ch.expect("C32", "skew column sums of the default cycle are exactly 0", structure["skew_column_sums_zero"], True)
    ch.expect("C32", "record is canonical", raw.decode("utf-8"),
              json.dumps(rec, indent=1, sort_keys=True, allow_nan=False) + "\n")
    s = rec.get("summary", {})
    code, text = run_target(["kernel_liveness_record.py", "--verify"], pack_side)
    ch.expect("C32", "target exit code", code, 0)
    c = s.get("classes", {})
    line = "switch cells: %d  zero %d  noise %d  WEAK %d  LIVE %d  structural-zero %d" % (
        s.get("cells", -1), c.get("zero", -1), c.get("noise", -1), c.get("WEAK", -1), c.get("LIVE", -1),
        c.get("structural-zero", -1))
    ch.expect("C32", "target prints the recomputed counts", line in text and "verify: ok" in text, True)
    broken = _nc_break(raw, "kernel_liveness_relabeled")
    ch.expect("C32", "relabeled record rejected by this verifier",
              bool(_kl_problems(json.loads(broken.decode("utf-8")), src, hashlib.sha256(src_bytes).hexdigest())), True)
    with tempfile.TemporaryDirectory(prefix="verify-kernel-liveness-") as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(pack_side, copy / "pack_side",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
        shutil.copy2(root / "coherence_pump.py", copy / "coherence_pump.py")
        (copy / "pack_side" / "kernel_liveness_record.json").write_bytes(broken)
        code, out = run_target(["kernel_liveness_record.py", "--verify"], copy / "pack_side")
        ch.expect("C32", "negative control rejected by the target", (code, "verify: FAILED" in out), (1, True))
    ch.expect("C32", "stored record unchanged", path.read_bytes() == raw, True)
    # Kernel spot rerun: the stored deltas of the spot cells are compared with
    # fresh kernel runs. Exit 2 means numpy or scipy is missing; the rerun is
    # then unavailable, which is not a pass, and the claim audit reports C32
    # as unavailable. Any other nonzero exit fails this section.
    code, out = run_target(["kernel_liveness_record.py", "--spot-rerun"], pack_side)
    if not (code == 2 and "spot rerun: unavailable" in out and "not a pass" in out):
        ch.expect("C32", "kernel spot rerun exit code", code, 0)
        ch.expect("C32", "kernel spot rerun within the floor of the stored deltas",
                  "spot rerun: ok" in out and "spot rerun: FAILED" not in out, True)
        with tempfile.TemporaryDirectory(prefix="verify-kernel-liveness-spot-") as tmp:
            doctored = Path(tmp) / "doctored.json"
            doctored.write_bytes(_kl_doctor_cold_holonomy(raw))
            code, out = run_target(["kernel_liveness_record.py", "--spot-rerun", "--record", str(doctored)],
                                   pack_side)
            ch.expect("C32", "doctored cold holonomy delta rejected by the kernel spot rerun",
                      (code, "spot rerun: FAILED" in out), (1, True))
    else:
        ch.mark_unavailable("C32", "kernel spot rerun", out)
    ch.expect("C32", "stored record unchanged after the spot rerun", path.read_bytes() == raw, True)
    return ch


def _kl_doctor_cold_holonomy(raw: bytes) -> bytes:
    """Copy of the record with the cold holonomy node_E delta set to 5.0e-05 and
    its classes and summary counts updated to match (stdlib only)."""
    rec = json.loads(raw.decode("utf-8"))
    cell = rec["starts"]["cold"]["switches"]["holonomy"]
    cell["delta"]["node_E"] = 5.0e-05
    live_weak = float(rec["kernel"]["LIVE_WEAK"])
    margin = float(rec["rule"]["margin"])
    floor = rec["starts"]["cold"]["floor"]
    structural = {z["covers"]["switch"]: z["covers"]["observables"]
                  for z in rec["structural_zeros"] if "switch" in z["covers"]}
    for o in _KL_OBS:
        d = float(cell["delta"][o])
        f = float(floor[o])
        if d == 0.0:
            m = "zero"
        elif d <= f:
            m = "noise"
        elif d <= max(live_weak, margin * f):
            m = "WEAK"
        else:
            m = "LIVE"
        cell["measured_class"][o] = m
        cell["class"][o] = "structural-zero" if o in structural.get("holonomy", []) else m
    counts = {"zero": 0, "noise": 0, "WEAK": 0, "LIVE": 0, "structural-zero": 0}
    for st in rec["starts"].values():
        for sw in st["switches"].values():
            for o in _KL_OBS:
                counts[sw["class"][o]] += 1
    rec["summary"]["classes"] = counts
    rec["summary"]["cells"] = sum(counts.values())
    return (json.dumps(rec, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# (o) Gate timing record
# ---------------------------------------------------------------------------

_GT_STARTS = ("cold", "colder", "hot")


def _gt_rnd(x: float) -> float:
    return float("%.6e" % float(x))


def _gt_gap(open_t: Any, cross_t: Any) -> Any:
    if open_t is None or cross_t is None:
        return None
    return _gt_rnd(float(open_t) - float(cross_t))


def recompute_gate_structure(src: str) -> dict[str, Any]:
    """Separate reading of where the kernel keeps its gate state (text, not imports)."""
    call = _kl_segment(src, "__call__", cls="HysteresisGate")
    sl = _kl_segment(src, "slice_y")
    run = _kl_segment(src, "run")
    comb = _kl_segment(src, "combined_dynamics")
    pk = _kl_segment(src, "pack")
    rc = _kl_segment(src, "receipt") + _kl_segment(src, "detroit_receipt")
    out: dict[str, Any] = {}
    out["call_sets_open"] = "self.open = True" in call and "self.open = False" in call \
        and re.findall(r"self\.(\w+) =", call) == ["open", "open"]
    keys = sorted(set(re.findall(r'"(\w+)":', sl)))
    out["state_vector_keys"] = keys
    out["state_vector_sizes_N_and_N3"] = "y.size == N:" in sl and "y.size == N + 3:" in sl \
        and len(re.findall(r"y\.size == ", sl)) == 2
    out["rhs_closure_over_gate_fn"] = "gate_fn = HysteresisGate(" in run \
        and "fun=lambda t, y: combined_dynamics(t, y, graph, gate_fn, face_fn)," in run \
        and "gate_fn(" in comb
    out["event_non_terminal"] = "_gate_upcross_event.terminal = False" in src \
        and "events=_gate_upcross_event," in run and "dense_output=False," in run
    out["replay_gate_separate"] = "pack_gate = HysteresisGate(" in run and "pack_gate," in run \
        and run.count("HysteresisGate(") == 2
    out["pack_computes_conv_pol"] = bool(re.search(r"^\s+conv = np\.array", pk, flags=re.M)) \
        and bool(re.search(r"^\s+pol = np\.array", pk, flags=re.M))
    out["receipt_reads_conv_or_pol"] = bool(re.search(r"""["'](conv|pol)["']""", rc))
    ids = []
    if out["call_sets_open"] and "gate" not in keys and out["state_vector_sizes_N_and_N3"]:
        ids.append("G1")
    if out["rhs_closure_over_gate_fn"]:
        ids.append("G2")
    if out["event_non_terminal"]:
        ids.append("G3")
    if out["replay_gate_separate"]:
        ids.append("G4")
    if out["pack_computes_conv_pol"] and not out["receipt_reads_conv_or_pol"]:
        ids.append("G5")
    out["statement_ids"] = ids
    return out


def _gt_flags(b: dict[str, Any]) -> dict[str, Any]:
    f = b["floors"]
    cb = b["close_branch"]
    lad = b["ladder"]
    return {
        "gap_outside_time_floor": None if b["gap"] is None else abs(float(b["gap"])) > float(f["time"]),
        "divergence_above_replay_floor": float(b["divergence"]["node_E"]) > float(f["replay_node_E"]),
        "divergence_above_liveness_floor": float(b["divergence"]["node_E"]) > float(f["liveness_node_E"]),
        "close_branch_fired": cb["integrator_close_flips"] + cb["replayed_gate_close_flips"]
        + cb["event_replay_close_switches"] > 0,
        "close_branch_fired_in_probes": [r["method"] + ("" if r["rtol"] is None else " rtol %g" % r["rtol"])
                                         for r in lad if r["integrator_close_flips"] > 0],
        "kernel_vs_replay_min_over_probes": min(float(r["kernel_vs_replay"]["node_E"]) for r in lad),
        "conv": "grows" if b["readouts"]["conv"]["final"] > b["readouts"]["conv"]["initial"] else "does not grow",
        "pol": "grows" if b["readouts"]["pol"]["final"] > b["readouts"]["pol"]["initial"] else "contracts",
    }


def _gt_problems(rec: Any, src: str, kernel_sha: str, liveness: Any) -> list[str]:
    p: list[str] = []
    if not isinstance(rec, dict) or rec.get("format") != "pack-side.gate-timing-record.v0":
        return ["format"]
    k = rec.get("kernel", {})
    if k.get("sha256") != kernel_sha:
        p.append("kernel sha256")
    for name in ("RTOL", "ATOL", "GATE_ON", "GATE_OFF"):
        if k.get(name) != _kl_const(src, name):
            p.append("kernel constant " + name)
    rule = rec.get("rule", {})
    if rule.get("floor_probes") != _KL_PROBES or rule.get("starts") != list(_GT_STARTS):
        return p + ["declared rule"]
    if not isinstance(liveness, dict) or liveness.get("format") != "pack-side.kernel-liveness-record.v0" \
            or liveness.get("kernel", {}).get("sha256") != kernel_sha \
            or rule.get("liveness_record", {}).get("kernel_sha256") != kernel_sha:
        p.append("kernel liveness record")
        return p
    ids = recompute_gate_structure(src)["statement_ids"]
    if [g.get("id") for g in rec.get("gate_state_statements", [])] != ids:
        p.append("gate state statements")
    starts = rec.get("starts", {})
    if sorted(starts) != list(_GT_STARTS):
        return p + ["starts"]
    gate_on = _kl_const(src, "GATE_ON")
    for s in _GT_STARTS:
        b = starts[s]
        lad = b.get("ladder", [])
        if [[r.get("method"), r.get("rtol"), r.get("atol")] for r in lad] != _KL_PROBES:
            p.append(s + " floor probes")
            continue
        ev = b["crossing"]["event_t"]
        times = [r["event_t"] for r in lad]
        if ev is None:
            tf = None if all(t is None for t in times) else "probe crossing"
        else:
            tf = None if any(t is None for t in times) else _gt_rnd(max(abs(float(t) - float(ev)) for t in times))
        lf = liveness["starts"][s]["floor"]
        floors = {"time": tf,
                  "replay_node_E": max(float(r["replay_delta"]["node_E"]) for r in lad),
                  "replay_mean_E": max(float(r["replay_delta"]["mean_E"]) for r in lad),
                  "liveness_node_E": float(lf["node_E"]), "liveness_mean_E": float(lf["mean_E"])}
        if b.get("floors") != floors:
            p.append(s + " floors")
            continue
        if b["gap"] != _gt_gap(b["integrator"]["earliest_open_evaluation_t"], ev):
            p.append(s + " gap")
        if any(r["gap"] != _gt_gap(r["earliest_open_evaluation_t"], r["event_t"]) for r in lad):
            p.append(s + " probe gap")
        if b["open_at_start"] != (float(b["y0_mean"]) >= gate_on):
            p.append(s + " open at start")
        cb = b["close_branch"]
        if cb["integrator_close_flips"] != b["integrator"]["close_flips"] \
                or cb["event_replay_close_switches"] != sum(x["to"] == "closed" for x in b["event_replay"]["switches"]) \
                or cb["replayed_gate_close_flips"] != b["replayed_gate"]["close_flips"]:
            p.append(s + " close branch")
        if b.get("flags") != _gt_flags(b):
            p.append(s + " flags")
    try:
        summ = {
            "crossing_starts": [s for s in _GT_STARTS if starts[s]["crossing"]["event_t"] is not None],
            "open_at_start": [s for s in _GT_STARTS if starts[s]["open_at_start"]],
            "gap": {s: starts[s]["gap"] for s in _GT_STARTS if starts[s]["gap"] is not None},
            "gap_outside_time_floor": [s for s in _GT_STARTS if _gt_flags(starts[s])["gap_outside_time_floor"]],
            "first_open_flip_on_rejected_step": [s for s in _GT_STARTS
                                                 if starts[s]["integrator"]["first_open_flip_on_rejected_step"]],
            "divergence_above_replay_floor": [s for s in _GT_STARTS if _gt_flags(starts[s])["divergence_above_replay_floor"]],
            "divergence_above_liveness_floor": [s for s in _GT_STARTS
                                                if _gt_flags(starts[s])["divergence_above_liveness_floor"]],
            "close_branch_fired": [s for s in _GT_STARTS if _gt_flags(starts[s])["close_branch_fired"]],
            "gate_state_statements": ids,
        }
    except (KeyError, TypeError, ValueError) as exc:
        return p + ["summary: %s" % exc]
    if rec.get("summary") != summ:
        p.append("summary")
    if rec.get("rows_closed") != 0 or rec.get("bound") != 100000:
        p.append("rows closed / bound")
    return p


def _gt_zero_gap(raw: bytes) -> bytes:
    rec = json.loads(raw.decode("utf-8"))
    rec["starts"]["colder"]["gap"] = 0.0
    return (json.dumps(rec, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _gt_doctor_colder_gap(raw: bytes) -> bytes:
    """Copy of the record with the colder earliest open-gate evaluation moved onto
    the crossing (gap 0) and its flags and summary updated to match (stdlib only)."""
    rec = json.loads(raw.decode("utf-8"))
    b = rec["starts"]["colder"]
    b["integrator"]["earliest_open_evaluation_t"] = b["crossing"]["event_t"]
    b["gap"] = _gt_gap(b["crossing"]["event_t"], b["crossing"]["event_t"])
    b["flags"] = _gt_flags(b)
    rec["summary"]["gap"]["colder"] = b["gap"]
    rec["summary"]["gap_outside_time_floor"] = [s for s in _GT_STARTS
                                                if rec["starts"][s]["flags"]["gap_outside_time_floor"]]
    return (json.dumps(rec, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def check_gate_timing(pack_side: Path = HERE) -> Checks:
    import tempfile

    ch = Checks("gate-timing")
    root = pack_side.parent
    path = pack_side / "gate_timing_record.json"
    try:
        raw = path.read_bytes()
        rec = json.loads(raw.decode("utf-8"))
        liveness = json.loads((pack_side / "kernel_liveness_record.json").read_text(encoding="utf-8"))
        src_bytes = (root / "coherence_pump.py").read_bytes()
        src = src_bytes.decode("utf-8")
        sha = hashlib.sha256(src_bytes).hexdigest()
        problems = _gt_problems(rec, src, sha, liveness)
        structure = recompute_gate_structure(src)
    except (PackVerifyError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        ch.fail("C33", "record, liveness record and kernel source readable and record recomputable", str(exc))
        return ch
    ch.expect("C33", "record recomputed from its stored values, the liveness record and the kernel source", problems, [])
    ch.expect("C33", "gate state set only as self.open in HysteresisGate.__call__", structure["call_sets_open"], True)
    ch.expect("C33", "solver state vector holds no gate", "gate" in structure["state_vector_keys"], False)
    ch.expect("C33", "right-hand side is a closure over gate_fn", structure["rhs_closure_over_gate_fn"], True)
    ch.expect("C33", "upcross event is non-terminal", structure["event_non_terminal"], True)
    ch.expect("C33", "receipt reads neither conv nor pol", structure["receipt_reads_conv_or_pol"], False)
    ch.expect("C33", "record is canonical", raw.decode("utf-8"),
              json.dumps(rec, indent=1, sort_keys=True, allow_nan=False) + "\n")
    code, text = run_target(["gate_timing_record.py", "--verify"], pack_side)
    ch.expect("C33", "target exit code", code, 0)
    b = rec.get("starts", {}).get("colder", {})
    try:
        line = "colder: open at start %s  crossing %.4f  earliest open-gate evaluation %.4f  gap %.4f  time floor %.2e" % (
            b["open_at_start"], b["crossing"]["event_t"], b["integrator"]["earliest_open_evaluation_t"], b["gap"],
            b["floors"]["time"])
    except (KeyError, TypeError):
        line = "colder timing line cannot be formed"
    ch.expect("C33", "target prints the stored colder timing", line in text and "verify: ok" in text, True)
    try:
        broken: bytes | None = _nc_break(raw, "gate_timing_gap_zeroed")
    except (ValueError, KeyError, TypeError) as exc:
        broken = None
        ch.fail("C33", "zeroed-gap negative control applies to the stored record", str(exc))
    if broken is not None:
        ch.expect("C33", "zeroed-gap record rejected by this verifier",
                  bool(_gt_problems(json.loads(broken.decode("utf-8")), src, sha, liveness)), True)
        with tempfile.TemporaryDirectory(prefix="verify-gate-timing-") as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(pack_side, copy / "pack_side",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            shutil.copy2(root / "coherence_pump.py", copy / "coherence_pump.py")
            (copy / "pack_side" / "gate_timing_record.json").write_bytes(broken)
            code, out = run_target(["gate_timing_record.py", "--verify"], copy / "pack_side")
            ch.expect("C33", "negative control rejected by the target", (code, "verify: FAILED" in out), (1, True))
    ch.expect("C33", "stored record unchanged", path.read_bytes() == raw, True)
    # Kernel spot rerun: the colder timing and the colder divergence cell are
    # compared with fresh kernel runs through gate_timing_record.py. Exit 2 means
    # numpy or scipy is missing; the rerun is then unavailable, which is not a
    # pass, and the claim audit reports C33 as unavailable. This shares the
    # target's kernel driver and is not independent of it.
    code, out = run_target(["gate_timing_record.py", "--spot-rerun"], pack_side)
    if not (code == 2 and "spot rerun: unavailable" in out and "not a pass" in out):
        ch.expect("C33", "kernel spot rerun exit code", code, 0)
        ch.expect("C33", "kernel spot rerun within the stored floors",
                  "spot rerun: ok" in out and "spot rerun: FAILED" not in out, True)
        with tempfile.TemporaryDirectory(prefix="verify-gate-timing-spot-") as tmp:
            doctored = Path(tmp) / "doctored.json"
            doctored.write_bytes(_gt_doctor_colder_gap(raw))
            code, out = run_target(["gate_timing_record.py", "--spot-rerun", "--record", str(doctored)], pack_side)
            ch.expect("C33", "doctored colder gap rejected by the kernel spot rerun",
                      (code, "spot rerun: FAILED" in out), (1, True))
    else:
        ch.mark_unavailable("C33", "kernel spot rerun", out)
    ch.expect("C33", "stored record unchanged after the spot rerun", path.read_bytes() == raw, True)
    return ch


def verify(sections: Sequence[str], pack_side: Path = HERE, ledger: Path = LEDGER,
           receipts: Path = RECEIPTS, dual_checker_output: tuple[int, str] | None = None) -> dict[str, Any]:
    results: list[Checks] = []
    if "order" in sections:
        order = check_order(pack_side)
        order.items.extend(check_step_limit_independence(pack_side).items)
        results.append(order)
    if "ledger" in sections:
        results.append(check_ledger(pack_side, ledger))
    if "specialize" in sections:
        results.append(check_specialize(pack_side, ledger, receipts))
    if "open-rows" in sections:
        results.append(check_open_rows(pack_side, ledger))
    if "prefix-baseline" in sections:
        results.append(check_prefix_baseline(pack_side, ledger))
    if "second-pass" in sections:
        results.append(check_second_pass(pack_side, ledger, receipts))
    if "recorded-receipt-residual" in sections:
        results.append(check_recorded_receipt_residual(pack_side, receipts))
    if "operand-order" in sections:
        results.append(check_operand_order(pack_side, ledger, receipts))
    if "preregistered" in sections:
        results.append(check_preregistered(pack_side))
    if "negative-control" in sections:
        results.append(check_negative_control(pack_side))
    if "open-row-quotient" in sections:
        results.append(check_open_row_quotient(pack_side, ledger))
    if "mod3-tseitin-gf3" in sections:
        results.append(check_mod3_tseitin_gf3(pack_side, ledger))
    if "dual-checker-agreement" in sections:
        results.append(check_dual_checker_agreement(pack_side, dual_checker_output))
    if "kernel-liveness" in sections:
        results.append(check_kernel_liveness(pack_side))
    if "gate-timing" in sections:
        results.append(check_gate_timing(pack_side))
    items = [dict(i, section=r.section) for r in results for i in r.items]
    claims: dict[str, dict[str, int]] = {}
    for i in items:
        c = claims.setdefault(i["claim"], {"checks": 0, "failed": 0})
        c["checks"] += 1
        c["failed"] += 0 if i["ok"] else 1
    ok = bool(items) and all(i["ok"] for i in items)
    rec = {
        "format": FORMAT,
        "ok": ok,
        "sections": [r.section for r in results],
        "summary": {
            "checks": len(items),
            "passed": sum(1 for i in items if i["ok"]),
            "failed": sum(1 for i in items if not i["ok"]),
        },
        "claims": {k: claims[k] for k in sorted(claims)},
        "checks": items,
    }
    # Checks that could not run for a missing module; listed only when present,
    # so a run with every module installed keeps its earlier record.
    unavailable = [dict(u, section=r.section) for r in results for u in r.unavailable]
    if unavailable:
        rec["unavailable"] = unavailable
    return rec


def claim_results(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per-claim view used by the claim-to-recheck audit."""
    out: dict[str, dict[str, Any]] = {}
    for cid, c in record["claims"].items():
        out[cid] = {
            "ok": c["failed"] == 0 and c["checks"] > 0,
            "checks": c["checks"],
            "problems": [
                "%s: got %r, expected %r" % (i["check"], i["got"], i["expected"])
                for i in record["checks"] if i["claim"] == cid and not i["ok"]
            ],
        }
    return out


def format_record(rec: dict[str, Any]) -> str:
    s = rec["summary"]
    lines = [
        "verify_pack_computations (%s; pack-side; separate verifier; internal consistency only)" % FORMAT,
        "ok: %s" % rec["ok"],
        "sections: %s" % ", ".join(rec["sections"]),
        "checks: %d  passed: %d  failed: %d" % (s["checks"], s["passed"], s["failed"]),
    ]
    for cid, c in rec["claims"].items():
        lines.append("  %s  checks %d  failed %d" % (cid, c["checks"], c["failed"]))
    for i in rec["checks"]:
        if not i["ok"]:
            lines.append("  FAILED %s %s: got %r, expected %r" % (
                i["claim"], i["check"], i["got"], i["expected"]))
    for u in rec.get("unavailable", []):
        lines.append("  spot rerun unavailable: %s %s (%s); not a pass" % (u["claim"], u["check"], u["module"]))
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Independently recompute pack_side orbit, ledger, and specialization results."
    )
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--order", action="store_true", help="orbit closure of residual_dual_order.py")
    g.add_argument("--ledger", action="store_true", help="97-row summary of residual_ledger.py")
    g.add_argument("--specialize", action="store_true",
                   help="specialization outputs of residual_dual_specialize.py")
    g.add_argument("--open-rows", action="store_true",
                   help="open-row residual structure of open_row_residual_structure.py")
    g.add_argument("--prefix-baseline", action="store_true",
                   help="prefix-baseline attribution of prefix_baseline_attribution.py")
    g.add_argument("--second-pass", action="store_true",
                   help="second-pass specialization of second_pass_specialization.py")
    g.add_argument("--recorded-receipt-residual", action="store_true",
                   help="recorded-receipt residual of recorded_receipt_residual.py")
    g.add_argument("--operand-order", action="store_true",
                   help="operand-order / unstated-hypothesis scan of operand_order_hypothesis_scan.py")
    g.add_argument("--preregistered", action="store_true",
                   help="pre-registered checks of preregistered_checks.py")
    g.add_argument("--negative-control", action="store_true",
                   help="negative-control record of negative_control_record.py")
    g.add_argument("--open-row-quotient", action="store_true",
                   help="open-row quotient of open_row_quotient.py")
    g.add_argument("--mod3-tseitin-gf3", action="store_true",
                   help="GF(3) check of mod3_tseitin_gf3.py, including N09")
    g.add_argument("--dual-checker-agreement", action="store_true",
                   help="dual-checker agreement record of dual_checker_agreement.py")
    g.add_argument("--kernel-liveness", action="store_true",
                   help="kernel switch liveness record of kernel_liveness_record.py")
    g.add_argument("--gate-timing", action="store_true",
                   help="gate timing record of gate_timing_record.py")
    g.add_argument("--all", action="store_true", help="all fifteen (default)")
    parser.add_argument("--json", action="store_true", help="emit the JSON check record")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.order:
        sections = ["order"]
    elif args.ledger:
        sections = ["ledger"]
    elif args.specialize:
        sections = ["specialize"]
    elif args.open_rows:
        sections = ["open-rows"]
    elif args.prefix_baseline:
        sections = ["prefix-baseline"]
    elif args.second_pass:
        sections = ["second-pass"]
    elif args.recorded_receipt_residual:
        sections = ["recorded-receipt-residual"]
    elif args.operand_order:
        sections = ["operand-order"]
    elif args.preregistered:
        sections = ["preregistered"]
    elif args.negative_control:
        sections = ["negative-control"]
    elif args.open_row_quotient:
        sections = ["open-row-quotient"]
    elif args.mod3_tseitin_gf3:
        sections = ["mod3-tseitin-gf3"]
    elif args.dual_checker_agreement:
        sections = ["dual-checker-agreement"]
    elif args.kernel_liveness:
        sections = ["kernel-liveness"]
    elif args.gate_timing:
        sections = ["gate-timing"]
    else:
        sections = ["order", "ledger", "specialize", "open-rows", "prefix-baseline", "second-pass",
                    "recorded-receipt-residual", "operand-order", "preregistered", "negative-control", "open-row-quotient", "mod3-tseitin-gf3", "dual-checker-agreement", "kernel-liveness", "gate-timing"]
    rec = verify(sections)
    if args.json:
        json.dump(rec, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_record(rec))
    return 0 if rec["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
