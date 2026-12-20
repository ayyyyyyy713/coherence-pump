"""Separate split-record verifier with an anchor check (pack-side only).

Verify a pack-side.residual-specialize-split.v0 JSON record with the Python
standard library only. This module imports nothing from
pack_side/residual_dual_specialize.py, pack_side/residual_ledger.py,
pack_side/residual_dual_order.py, or coherence_pump.py, and shares no code
with them. It re-implements, from the recorded format:

* canonical JSON (sorted keys, no spaces, ASCII only) and SHA-256 digests;
* format-label and shape validation of the split, the spec, and the
  derivation;
* recomputation of spec_sha256, input_sha256, and derivation_sha256;
* a deterministic replay of the specialization from the spec and the
  inputs, compared step by step and against the recorded output.

Anchor check
------------
After the internal checks, the recomputed spec_sha256, input_sha256, and
derivation_sha256 must each start with a digest prefix recorded in
pack_side/quiet_center_log.md (default; --anchor-log PATH overrides it).
An anchor line carries all three prefixes, as in
"spec sha256 X, input sha256 Y and derivation sha256 Z". A record whose
digests match no anchor line fails, as does a missing or unreadable log.
The log is a file in the same repository, so this ties the record to the
recorded log entry; it is not an anchor outside the repository.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. Reads files and
  writes nothing. No network.
* Internal consistency plus a match against the log; internal consistency only.
  No term enters \\(\\dot{E}\\). Schema remains mbcad.receipt.v0.
* Fail-closed: a malformed record, a failed check, or a missing or
  mismatching anchor gives exit 1 with an explicit reason.

Run
---
python3 verify_split_record.py --record SPLIT.json [--anchor-log PATH] [--json]
python3 residual_dual_specialize.py --receipts --emit-split | python3 verify_split_record.py
python3 verify_split_record.py --receipts [FILE] [--dynamic FIELD ...]

--receipts builds the split record for recorded receipts with the declared
receipt rule set (re-implemented here) and verifies it. Exit 0 when every
check and the anchor check pass, 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

SPLIT_FORMAT = "pack-side.residual-specialize-split.v0"
SPEC_FORMAT = "pack-side.residual-specialize-spec.v0"
DERIVATION_FORMAT = "pack-side.residual-specialize-derivation.v0"
OUTPUT_FORMAT = "pack-side.residual-specialize.v0"
RECORD_FORMAT = "pack-side.split-record-verification.v0"

OPS = ("==", "!=", "<", "<=", ">", ">=") + ("in",)
VERDICTS = ("close", "hold")
INPUT_KINDS = ("records", "ledger", "receipts")
LEDGER_NON_RESIDUAL = frozenset({"solver_ms"})

RECEIPT_KEYS = frozenset(
    {
        "schema", "file", "thesis", "y_shape", "FACE_BUNDLE", "PAIR", "SINK",
        "R_event", "R_event_gate", "ness", "seed", "holonomy_mean",
        "holonomy_rms", "coupling", "theta_dot", "load_final", "load_floor",
        "contain_E_end", "final_global_E", "final_ema", "gate_frac_on",
        "y0_mean", "nfev", "success", "pump_live", "Qstar", "center",
    }
)
RECEIPT_REQUIRED = ("thesis", "y_shape", "SINK", "R_event")

# The declared receipt rule set, restated here as data.
RECEIPT_RULE_SET = {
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

SPLIT_KEYS = frozenset({"format", "spec", "inputs", "derivation"})
SPEC_KEYS = frozenset({"format", "clauses"})
DERIVATION_KEYS = frozenset(
    {
        "format", "spec_sha256", "input_kind", "source", "dynamic", "refused",
        "outside", "input_sha256", "steps", "output", "derivation_sha256",
    }
)

HERE = Path(__file__).resolve().parent
DEFAULT_ANCHOR_LOG = HERE / "quiet_center_log.md"
DEFAULT_RECEIPTS = HERE / "receipts_v0_recorded.jsonl"

ANCHOR_RE = re.compile(
    r"spec sha256 ([0-9a-f]{12,64}), input sha256 ([0-9a-f]{12,64}) "
    r"and derivation sha256 ([0-9a-f]{12,64})"
)


class VerifyError(ValueError):
    """Fail-closed error with a reason."""


# ---------------------------------------------------------------------------
# Canonical JSON and digests
# ---------------------------------------------------------------------------


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode("ascii")).hexdigest()


def _same(a: Any, b: Any) -> bool:
    return canonical(a) == canonical(b)


# ---------------------------------------------------------------------------
# Rule evaluation (re-implemented)
# ---------------------------------------------------------------------------


def _kind(v: Any) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "str"
    if v is None:
        return "null"
    if isinstance(v, list):
        return "list"
    raise VerifyError("unsupported value type " + type(v).__name__)


def _frozen(v: Any) -> Any:
    if isinstance(v, list):
        return tuple(_frozen(x) for x in v)
    return v


def _check_spec(spec: Any) -> list[dict[str, Any]]:
    if not isinstance(spec, Mapping) or set(spec) != SPEC_KEYS:
        raise VerifyError("spec must have exactly format and clauses")
    if spec["format"] != SPEC_FORMAT:
        raise VerifyError("spec format must be " + SPEC_FORMAT)
    clauses = spec["clauses"]
    if not isinstance(clauses, list):
        raise VerifyError("spec clauses must be a list")
    names = []
    for i, c in enumerate(clauses):
        if not isinstance(c, Mapping) or set(c) != {"name", "verdict", "atoms"}:
            raise VerifyError("spec clause %d: bad shape" % i)
        if not isinstance(c["name"], str) or c["name"].strip() == "":
            raise VerifyError("spec clause %d: name must be a non-empty str" % i)
        if c["verdict"] not in VERDICTS:
            raise VerifyError("spec clause %d: verdict must be close or hold" % i)
        if not isinstance(c["atoms"], list) or not c["atoms"]:
            raise VerifyError("spec clause %d: needs at least one atom" % i)
        for a in c["atoms"]:
            if not isinstance(a, Mapping) or set(a) != {"field", "op", "value"}:
                raise VerifyError("spec clause %d: bad atom shape" % i)
            if not isinstance(a["field"], str) or a["field"].strip() == "":
                raise VerifyError("spec clause %d: atom field must be a non-empty str" % i)
            if a["op"] not in OPS:
                raise VerifyError("spec clause %d: unknown operator %r" % (i, a["op"]))
            k = _kind(a["value"])
            if a["op"] in ("<", "<=", ">", ">=") and k != "number":
                raise VerifyError("spec clause %d: ordering operator needs a number" % i)
            if a["op"] == "in" and k != "list":
                raise VerifyError("spec clause %d: operator in needs a list" % i)
        names.append(c["name"])
    if len(names) != len(set(names)):
        raise VerifyError("duplicate clause names")
    return list(clauses)


def _atom_value(atom: Mapping[str, Any], rec: Mapping[str, Any], dynamic: frozenset) -> Any:
    if atom["field"] in dynamic or atom["field"] not in rec:
        return None
    have = _frozen(rec[atom["field"]])
    want = _frozen(atom["value"])
    op = atom["op"]
    if op == "in":
        return have in want
    if _kind(rec[atom["field"]]) != _kind(atom["value"]):
        raise VerifyError("type mismatch on %r" % atom["field"])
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
    return have >= want


def _clause_value(clause: Mapping[str, Any], rec: Mapping[str, Any], dynamic: frozenset) -> Any:
    unknown = False
    for atom in clause["atoms"]:
        v = _atom_value(atom, rec, dynamic)
        if v is False:
            return False
        if v is None:
            unknown = True
    return None if unknown else True


_NAMES = {True: "true", False: "false", None: "unknown"}


def _replay(
    clauses: Sequence[Mapping[str, Any]],
    inputs: Mapping[str, Mapping[str, Any]],
    dynamic: Sequence[str],
    refused: Sequence[str],
    outside: Sequence[str],
    source: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Replay the specialization; return (steps, output)."""
    bad = sorted({a["field"] for c in clauses for a in c["atoms"]} & set(refused))
    if bad:
        raise VerifyError("clause names refused field(s) %s" % bad)
    dyn = frozenset(dynamic)
    skip = frozenset(outside)
    active = [c for c in clauses if c["name"] not in skip]
    keys = sorted(inputs)
    fired = {c["name"]: 0 for c in clauses}
    pending_count = {c["name"]: 0 for c in clauses}
    alone_true = {c["name"]: 0 for c in clauses}
    closed_keys: list[str] = []
    residual: list[dict[str, Any]] = []
    n_held = 0
    steps: list[dict[str, Any]] = []
    for index, key in enumerate(keys):
        rec = inputs[key]
        if not isinstance(rec, Mapping):
            raise VerifyError("input %r is not an object" % key)
        values = {c["name"]: _clause_value(c, rec, dyn) for c in active}
        for c in active:
            if values[c["name"]] is True:
                alone_true[c["name"]] += 1
        pending: list[str] = []
        decided = None
        for c in active:
            v = values[c["name"]]
            if v is False:
                continue
            if v is None:
                pending.append(c["name"])
                continue
            decided = c
            break
        for name in pending:
            pending_count[name] += 1
        decided_name = decided["name"] if decided is not None else None
        if decided is not None and not pending:
            fired[decided["name"]] += 1
            if decided["verdict"] == "close":
                outcome, state = "closed", None
                closed_keys.append(key)
            else:
                outcome, state = "held", "held"
                n_held += 1
                residual.append({"key": key, "state": "held", "pending": [], "then": decided_name})
        else:
            outcome, state = "open", "open"
            residual.append(
                {"key": key, "state": "open", "pending": list(pending), "then": decided_name}
            )
        steps.append(
            {
                "index": index,
                "key": key,
                "clauses": [
                    {
                        "name": c["name"],
                        "value": "skipped" if c["name"] in skip else _NAMES[values[c["name"]]],
                    }
                    for c in clauses
                ],
                "pending": pending,
                "decided_by": decided_name,
                "outcome": outcome,
                "residual": None
                if state is None
                else {
                    "key": key,
                    "state": state,
                    "pending": [] if state == "held" else list(pending),
                    "then": decided_name,
                },
            }
        )
    payload = {k: {f: inputs[k][f] for f in sorted(inputs[k])} for k in keys}
    specialized = {
        "source": source,
        "n_rows": len(keys),
        "n_closed": len(closed_keys),
        "n_held": n_held,
        "n_open": len(residual) - n_held,
        "closed_by": [[c["name"], fired[c["name"]]] for c in clauses
                      if c["verdict"] == "close" and fired[c["name"]]],
        "held_by": [[c["name"], fired[c["name"]]] for c in clauses
                    if c["verdict"] == "hold" and fired[c["name"]]],
        "closed_keys": closed_keys,
        "residual": residual,
        "input_sha256": sha(payload),
        "residual_sha256": sha(residual),
    }
    unused = [c["name"] for c in active if fired[c["name"]] == 0]
    self_body = {
        "rules": list(clauses),
        "dynamic": sorted(dyn),
        "fired": {c["name"]: fired[c["name"]] for c in clauses},
        "pending": {c["name"]: pending_count[c["name"]] for c in clauses if pending_count[c["name"]]},
        "outside_schema": sorted(skip & {c["name"] for c in clauses}),
    }
    specializer = {
        "rules_sha256": sha(list(clauses)),
        "n_clauses": len(clauses),
        "fired": [[c["name"], fired[c["name"]]] for c in clauses],
        "unused": unused,
        "shadowed": [n for n in unused if alone_true[n] > 0 and pending_count[n] == 0],
        "unmatched": [n for n in unused if alone_true[n] == 0 and pending_count[n] == 0],
        "undecidable": [[c["name"], pending_count[c["name"]]] for c in clauses if pending_count[c["name"]]],
        "outside_schema": [c["name"] for c in clauses if c["name"] in skip],
        "dynamic": sorted(dyn),
        "self_sha256": sha(self_body),
    }
    output = {"format": OUTPUT_FORMAT, "specialized": specialized, "specializer": specializer}
    return steps, json.loads(canonical(output))


# ---------------------------------------------------------------------------
# Recorded receipts -> split record (re-implemented)
# ---------------------------------------------------------------------------


def read_recorded_receipts(path: Path) -> dict[str, dict[str, Any]]:
    """Read a JSONL file of {"key": ..., "receipt": {...}} wrappers."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise VerifyError("receipt file not found: " + str(path))
    except UnicodeDecodeError:
        raise VerifyError("receipt file is not UTF-8")
    out: dict[str, dict[str, Any]] = {}
    for n, line in enumerate((l for l in text.splitlines() if l.strip()), start=1):
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise VerifyError("receipt line %d is not valid JSON: %s" % (n, exc))
        if not isinstance(item, dict) or set(item) != {"key", "receipt"}:
            raise VerifyError("receipt line %d must be a {key, receipt} wrapper" % n)
        key, rec = item["key"], item["receipt"]
        if not isinstance(key, str) or key.strip() == "":
            raise VerifyError("receipt line %d: key must be a non-empty str" % n)
        if not isinstance(rec, dict):
            raise VerifyError("receipt %r is not an object" % key)
        if key in out:
            raise VerifyError("duplicate receipt key %r" % key)
        unknown = sorted(set(rec) - RECEIPT_KEYS)
        if unknown:
            raise VerifyError("receipt %r: keys outside mbcad.receipt.v0 %s" % (key, unknown))
        out[key] = rec
    if not out:
        raise VerifyError("receipt file holds no receipts")
    return out


def _check_receipts(inputs: Mapping[str, Any]) -> None:
    for key, rec in inputs.items():
        if not isinstance(rec, Mapping):
            raise VerifyError("receipt %r is not an object" % key)
        missing = sorted(set(RECEIPT_REQUIRED) - set(rec))
        if missing:
            raise VerifyError("receipt %r: missing keys %s" % (key, missing))
        if rec.get("R_event") != "DIRTY":
            raise VerifyError("receipt %r: R_event must be DIRTY" % key)


def build_receipt_split(
    receipts: Mapping[str, Mapping[str, Any]],
    dynamic: Sequence[str] = (),
    source: str = "receipts_v0_recorded.jsonl",
) -> dict[str, Any]:
    _check_receipts(receipts)
    spec = json.loads(canonical(RECEIPT_RULE_SET))
    clauses = _check_spec(spec)
    inputs = {k: {f: receipts[k][f] for f in sorted(receipts[k])} for k in sorted(receipts)}
    outside = [
        c["name"] for c in clauses
        if not {a["field"] for a in c["atoms"]} <= RECEIPT_KEYS
    ]
    steps, output = _replay(clauses, inputs, sorted(set(dynamic)), [], outside, source)
    body = {
        "format": DERIVATION_FORMAT,
        "spec_sha256": sha(spec),
        "input_kind": "receipts",
        "source": source,
        "dynamic": sorted(set(dynamic)),
        "refused": [],
        "outside": outside,
        "input_sha256": sha(inputs),
        "steps": steps,
        "output": output,
    }
    derivation = dict(body, derivation_sha256=sha(body))
    return json.loads(canonical(
        {"format": SPLIT_FORMAT, "spec": spec, "inputs": inputs, "derivation": derivation}
    ))


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def verify_record(split: Any) -> dict[str, Any]:
    """Internal checks of a split record. Returns checks, problems, digests."""
    checks: list[list[Any]] = []
    problems: list[str] = []
    digests = {"spec_sha256": None, "input_sha256": None, "derivation_sha256": None}

    def mark(name: str, good: bool, msg: str = "") -> None:
        checks.append([name, good])
        if not good:
            problems.append(msg or name + " failed")

    def done() -> dict[str, Any]:
        return {"checks": checks, "problems": problems, "digests": digests,
                "ok": not problems}

    if (not isinstance(split, Mapping) or set(split) != SPLIT_KEYS
            or split.get("format") != SPLIT_FORMAT):
        mark("shape", False, "split record must have format " + SPLIT_FORMAT
             + " and exactly format, spec, inputs and derivation")
        return done()
    spec, inputs, der = split["spec"], split["inputs"], split["derivation"]
    if (not isinstance(der, Mapping) or set(der) != DERIVATION_KEYS
            or der.get("format") != DERIVATION_FORMAT):
        mark("shape", False, "derivation must have format " + DERIVATION_FORMAT
             + " and exactly the derivation fields")
        return done()
    mark("shape", True)

    try:
        clauses = _check_spec(spec)
    except VerifyError as exc:
        mark("spec", False, "spec: " + str(exc))
        return done()
    spec_h = sha(spec)
    digests["spec_sha256"] = spec_h
    mark("spec_sha256", der["spec_sha256"] == spec_h,
         "spec_sha256 does not match the spec")

    kind = der["input_kind"]
    if kind not in INPUT_KINDS:
        mark("input_kind", False, "input_kind must be one of " + ", ".join(INPUT_KINDS))
        return done()
    if not isinstance(inputs, Mapping) or not all(
        isinstance(k, str) and isinstance(v, Mapping) for k, v in inputs.items()
    ):
        mark("inputs", False, "inputs must map keys to records")
        return done()
    try:
        payload = {k: {f: inputs[k][f] for f in sorted(inputs[k])} for k in sorted(inputs)}
        canonical_inputs = _same(inputs, payload)
        in_h = sha(inputs)
    except (TypeError, ValueError):
        mark("inputs", False, "inputs are not canonical JSON")
        return done()
    digests["input_sha256"] = in_h
    input_ok = True
    if not canonical_inputs:
        problems.append("inputs are not in canonical form")
        input_ok = False
    if kind == "receipts":
        try:
            _check_receipts(inputs)
        except VerifyError as exc:
            problems.append(str(exc))
            input_ok = False
    if der["input_sha256"] != in_h:
        problems.append("input_sha256 does not match the inputs")
        input_ok = False
    out = der["output"]
    out_in = None
    if isinstance(out, Mapping) and isinstance(out.get("specialized"), Mapping):
        out_in = out["specialized"].get("input_sha256")
    if out_in != in_h:
        problems.append("output input_sha256 does not match the inputs")
        input_ok = False
    checks.append(["input_sha256", input_ok])

    if (not isinstance(der["dynamic"], list) or not isinstance(der["refused"], list)
            or not isinstance(der["outside"], list)
            or not all(isinstance(x, str) for x in der["dynamic"] + der["refused"])):
        mark("parameters", False, "dynamic, refused and outside must be lists of strings")
        return done()
    if kind == "receipts":
        outside = [c["name"] for c in clauses
                   if not {a["field"] for a in c["atoms"]} <= RECEIPT_KEYS]
    else:
        outside = []
    mark("outside", der["outside"] == outside,
         "outside list does not follow from the spec and input kind")
    if kind == "ledger":
        mark("refused", LEDGER_NON_RESIDUAL <= set(der["refused"]),
             "ledger derivation must refuse solver_ms")

    body = {k: v for k, v in der.items() if k != "derivation_sha256"}
    try:
        der_h = sha(body)
    except (TypeError, ValueError):
        der_h = None
    digests["derivation_sha256"] = der_h
    mark("derivation_sha256", der_h is not None and der["derivation_sha256"] == der_h,
         "derivation_sha256 does not match the derivation")

    try:
        steps, replay_out = _replay(
            clauses, inputs, der["dynamic"], der["refused"], outside, der["source"]
        )
    except (VerifyError, TypeError, ValueError) as exc:
        mark("replay", False, "replay failed: " + str(exc))
        return done()
    got_steps = der["steps"]
    step_problems: list[str] = []
    if not isinstance(got_steps, list):
        step_problems.append("steps must be a list")
    else:
        if len(got_steps) != len(steps):
            step_problems.append(
                "step count %d differs from replayed %d" % (len(got_steps), len(steps))
            )
        for i, (got, exp) in enumerate(zip(got_steps, steps)):
            if not _same(got, exp):
                key = got.get("key") if isinstance(got, Mapping) else None
                step_problems.append("step %d (%s) differs from the replayed step" % (i, key))
    problems.extend(step_problems)
    checks.append(["steps", not step_problems])
    try:
        same_out = _same(out, replay_out)
    except (TypeError, ValueError):
        same_out = False
    mark("output", same_out, "output differs from the replayed specialization")
    return done()


def read_anchors(path: Path) -> list[tuple[str, str, str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise VerifyError("anchor log not found: " + str(path))
    except UnicodeDecodeError:
        raise VerifyError("anchor log is not UTF-8")
    return [m.groups() for m in ANCHOR_RE.finditer(text)]


def check_anchor(digests: Mapping[str, Any], anchors: Sequence[tuple[str, str, str]]) -> dict[str, Any]:
    names = ("spec_sha256", "input_sha256", "derivation_sha256")
    if any(digests.get(n) is None for n in names):
        return {"ok": False, "anchors_found": len(anchors),
                "problems": ["anchor check: digests could not be recomputed"]}
    if not anchors:
        return {"ok": False, "anchors_found": 0,
                "problems": ["anchor check: no spec/input/derivation anchor found in the anchor log"]}
    for a in anchors:
        if all(digests[n].startswith(p) for n, p in zip(names, a)):
            return {"ok": True, "anchors_found": len(anchors), "matched_anchor": list(a),
                    "problems": []}
    problems = []
    best = max(anchors, key=lambda a: sum(digests[n].startswith(p) for n, p in zip(names, a)))
    for n, p in zip(names, best):
        if not digests[n].startswith(p):
            problems.append(
                "anchor mismatch: %s %s does not match anchored prefix %s"
                % (n, digests[n][:12], p)
            )
    return {"ok": False, "anchors_found": len(anchors), "matched_anchor": None,
            "problems": problems}


def verify(split: Any, anchor_log: Path) -> dict[str, Any]:
    internal = verify_record(split)
    problems = list(internal["problems"])
    try:
        anchors = read_anchors(anchor_log)
        anchor = check_anchor(internal["digests"], anchors)
    except VerifyError as exc:
        anchor = {"ok": False, "anchors_found": 0, "problems": ["anchor check: " + str(exc)]}
    problems.extend(anchor["problems"])
    return {
        "format": RECORD_FORMAT,
        "ok": internal["ok"] and anchor["ok"],
        "internal_ok": internal["ok"],
        "checks": internal["checks"],
        "digests": internal["digests"],
        "anchor": anchor,
        "problems": problems,
        "boundary": "internal consistency plus a match against the log; internal consistency only",
    }


def format_result(r: Mapping[str, Any]) -> str:
    lines = ["verify_split_record (pack-side; separate verifier; internal consistency plus log anchor)"]
    lines.append("verified: %s" % r["ok"])
    for name, good in r["checks"]:
        lines.append("  %s: %s" % (name, "ok" if good else "FAILED"))
    lines.append("  anchor: %s" % ("ok" if r["anchor"]["ok"] else "FAILED"))
    for p in r["problems"]:
        lines.append("  problem: " + p)
    d = r["digests"]
    lines.append("spec sha256:       %s" % d["spec_sha256"])
    lines.append("input sha256:      %s" % d["input_sha256"])
    lines.append("derivation sha256: %s" % d["derivation_sha256"])
    return "\n".join(lines) + "\n"


def _load_json_text(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as exc:
        raise VerifyError(what + " is not valid JSON: " + str(exc))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify a split record with a separate stdlib verifier and check it against the quiet-center log anchors."
    )
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--record", help="split record JSON file, or - for stdin (default: stdin)")
    src.add_argument("--receipts", nargs="?", const=str(DEFAULT_RECEIPTS),
                     help="build the split record for recorded receipts (default pack_side/receipts_v0_recorded.jsonl) and verify it")
    parser.add_argument("--dynamic", nargs="*", default=[], help="dynamic fields for --receipts")
    parser.add_argument("--anchor-log", default=str(DEFAULT_ANCHOR_LOG),
                        help="anchor log (default pack_side/quiet_center_log.md)")
    parser.add_argument("--json", action="store_true", help="emit the JSON verification record")
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.receipts is not None:
            path = Path(args.receipts)
            split = build_receipt_split(read_recorded_receipts(path), args.dynamic, path.name)
        else:
            if args.dynamic:
                raise VerifyError("--dynamic is only used with --receipts")
            if args.record is None or args.record == "-":
                split = _load_json_text(sys.stdin.read(), "split record on stdin")
            else:
                try:
                    text = Path(args.record).read_text(encoding="utf-8")
                except FileNotFoundError:
                    raise VerifyError("record file not found: " + args.record)
                except UnicodeDecodeError:
                    raise VerifyError("record file is not UTF-8")
                split = _load_json_text(text, "record file")
    except VerifyError as exc:
        if args.json:
            json.dump({"format": RECORD_FORMAT, "ok": False, "problems": [str(exc)]},
                      sys.stdout, indent=2, sort_keys=True)
            sys.stdout.write("\n")
        else:
            print("verify_split_record: " + str(exc), file=sys.stderr)
        return 1

    result = verify(split, Path(args.anchor_log))
    if args.json:
        json.dump(result, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_result(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
