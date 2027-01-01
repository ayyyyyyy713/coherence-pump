#!/usr/bin/env python3
"""Negative-control record for executable audit rows (pack-side only).

For every executable row of pack_side/claim_recheck_audit.py, run the row in a
temporary copy with its unchanged input and again with one deliberately broken
input declared in pack_side/negative_control_record.json. Compare both runs
with the expectations stored in pack_side/preregistered_checks.json. The
split-record controls reuse the tamper cases of the second separate verifier.

Audit integrity is not theorem truth: rejecting these broken inputs shows only
that each row's recorded check rejected the particular input tried here.

Scope
-----
* Pack-side utility. Standard library only. Python 3.10+. No network.
* Mutations are made only in temporary copies. Tracked inputs and receipts are
  not modified. Does not import the kernel or the stepper.
* The declared bound stays 100000. No open row is closed, and no receipt, rule
  set, or bound is changed. Closed is never certified. Schema remains
  mbcad.receipt.v0.

Run
---
python3 negative_control_record.py [--json] [--verify]
python3 negative_control_record.py --check-controls [--json] [--verify]
Exit 0 on success, 1 on a missing or malformed input, a missing control, an
unfinished control, or a control that was not rejected, 2 on bad arguments.
"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Sequence

FORMAT = "pack-side.negative-control-record.v0"
HERE = Path(__file__).resolve().parent
SELF_ID = "C28"
NESTED_ENV = "PACK_SIDE_NEGATIVE_CONTROL_SELF_CHECK"
LEDGER = "harness/136/ledger.csv"
KERNEL = "coherence_pump.py"
RECEIPTS = "pack_side/receipts_v0_recorded.jsonl"
SPLIT = "{split}"

TARGETS = {
    "orbit_start": "pack_side/residual_dual_order.py",
    "ledger_duplicate": LEDGER,
    "ledger_disagree": LEDGER,
    "ledger_charge_noninteger": LEDGER,
    "ledger_charge_changed": LEDGER,
    "ledger_missing_column": LEDGER,
    "receipt_malformed": RECEIPTS,
    "receipt_removed": RECEIPTS,
    "receipt_unsuccessful": RECEIPTS,
    "split_spec_digest": SPLIT,
    "split_input_digest": SPLIT,
    "split_derivation_digest": SPLIT,
    "split_output_changed": SPLIT,
    "preregistered_digest": "pack_side/preregistered_checks.json",
    "control_removed": "pack_side/negative_control_record.json",
    "mod3_cnf_balanced": "harness/136/instances/tseitin3-N8-s2-unbalanced.cnf",
    "dual_checker_independence_swapped": "pack_side/dual_checker_agreement.py",
    "kernel_liveness_relabeled": "pack_side/kernel_liveness_record.json",
    "gate_timing_gap_zeroed": "pack_side/gate_timing_record.json",
}

UNCOVERED_STAGES = (
    {"stage": "control_representativeness",
     "why": "each executable row is tried with one broken input; whether that input is representative of other broken inputs is not checked"},
    {"stage": "mutation_coverage",
     "why": "no systematic mutation coverage of the checker scripts is measured"},
    {"stage": "commentary_only_rows",
     "why": "commentary-only audit rows have no command and are not given negative controls"},
    {"stage": "self_control_baseline",
     "why": "the unchanged baseline of the negative-control record itself checks control coverage only, to avoid a recursive run"},
    {"stage": "temporary_copy_creation",
     "why": "the temporary copies are created before the runs; only the recorded inputs and the source files hashed here are compared"},
    {"stage": "upstream_solver_execution",
     "why": "the solver that produced the ledger rows is not rerun or checked here"},
    {"stage": "theorem_truth",
     "why": "audit integrity is not theorem truth; rejection of a broken input does not prove the statement behind a row"},
    {"stage": "python_runtime_and_stdlib",
     "why": "the evaluation runs on the Python interpreter and standard library"},
    {"stage": "report_rendering",
     "why": "the text and JSON rendering of this record is not compared"},
)


class ControlError(ValueError):
    """Fail-closed input error. No partial record is returned."""


class NestedControlError(ControlError):
    """A nested full run was stopped; this is not counted as a rejection."""


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj).encode("ascii")).hexdigest()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ControlError("%s is missing or not readable JSON (%s). No partial record." % (
            path.name, type(exc).__name__))


def literal(node: ast.AST) -> Any:
    if isinstance(node, ast.Name) and node.id in ("EXECUTABLE", "COMMENTARY"):
        return "executable-recheck" if node.id == "EXECUTABLE" else "commentary-only"
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError) as exc:
        raise ControlError("claim registry contains an unsupported literal. No partial record.") from exc


def executable_claims(audit_path: Path) -> tuple[list[dict[str, Any]], int]:
    try:
        tree = ast.parse(audit_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise ControlError("claim registry is missing or unreadable. No partial record.") from exc
    claims = None
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "CLAIMS" for t in stmt.targets):
            claims = stmt.value
        elif (isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
              and stmt.target.id == "CLAIMS"):
            claims = stmt.value
    if not isinstance(claims, ast.Tuple):
        raise ControlError("claim registry has no CLAIMS tuple. No partial record.")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    commentary = 0
    try:
        for c in claims.elts:
            if not (isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                    and c.func.id == "Claim" and len(c.args) >= 4):
                raise ControlError("unexpected claim entry. No partial record.")
            cid = literal(c.args[0])
            kind = literal(c.args[3])
            if not isinstance(cid, str) or cid in seen:
                raise ControlError("invalid or duplicate claim id. No partial record.")
            seen.add(cid)
            if kind == "commentary-only":
                commentary += 1
                continue
            if kind != "executable-recheck":
                raise ControlError("%s: unknown claim kind. No partial record." % cid)
            fields: dict[str, ast.AST] = {}
            if len(c.args) > 4:
                fields["steps"] = c.args[4]
            if len(c.args) > 5:
                fields["file_checks"] = c.args[5]
            for kw in c.keywords:
                if kw.arg in ("steps", "file_checks"):
                    fields[kw.arg] = kw.value
            steps = []
            step_nodes = fields.get("steps")
            if step_nodes is not None:
                if not isinstance(step_nodes, (ast.Tuple, ast.List)):
                    raise ControlError("%s: steps are not a sequence. No partial record." % cid)
                for s in step_nodes.elts:
                    if not (isinstance(s, ast.Call) and isinstance(s.func, ast.Name)
                            and s.func.id == "Step" and s.args):
                        raise ControlError("%s: unexpected step. No partial record." % cid)
                    names = ("args", "exit_code", "stdout_markers", "stdout_sha256", "file_sha256")
                    step: dict[str, Any] = {
                        "args": [], "exit_code": 0, "stdout_markers": [],
                        "stdout_sha256": None, "file_sha256": None,
                    }
                    for name, value in zip(names, s.args):
                        step[name] = literal(value)
                    for kw in s.keywords:
                        if kw.arg not in names:
                            raise ControlError("%s: unexpected step field. No partial record." % cid)
                        step[kw.arg] = literal(kw.value)
                    step["args"] = list(step["args"])
                    step["stdout_markers"] = list(step["stdout_markers"])
                    steps.append(step)
            files = literal(fields["file_checks"]) if "file_checks" in fields else ()
            rows.append({
                "claim_id": cid,
                "file_checks": [{"path": p, "sha256": h} for p, h in files],
                "steps": steps,
            })
    except (TypeError, ValueError, IndexError) as exc:
        if isinstance(exc, ControlError):
            raise
        raise ControlError("claim registry is malformed. No partial record.") from exc
    rows.sort(key=lambda r: r["claim_id"])
    return rows, commentary


def load_controls(path: Path, live: list[dict[str, Any]], stored_path: Path
                  ) -> tuple[dict[str, Any], dict[str, Any]]:
    data = read_json(path)
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("controls"), list):
        raise ControlError("negative-control manifest is malformed. No partial record.")
    ids = [r["claim_id"] for r in live]
    controls: dict[str, Any] = {}
    for c in data["controls"]:
        if not isinstance(c, dict):
            raise ControlError("negative-control entry is not an object. No partial record.")
        cid = c.get("claim_id")
        if not isinstance(cid, str):
            raise ControlError("negative-control entry has no claim id. No partial record.")
        if cid in controls:
            raise ControlError("%s: duplicate negative control. No partial record." % cid)
        if cid not in ids:
            raise ControlError("%s: negative control names no executable audit row. No partial record." % cid)
        body = {k: v for k, v in c.items() if k != "control_sha256"}
        if c.get("control_sha256") != digest(body):
            raise ControlError("%s: negative-control digest does not match. No partial record." % cid)
        mutation = c.get("mutation")
        if not isinstance(mutation, str) or mutation not in TARGETS or c.get("target") != TARGETS[mutation]:
            raise ControlError("%s: unknown or mismatched negative control. No partial record." % cid)
        if not isinstance(c.get("description"), str) or not c["description"].strip():
            raise ControlError("%s: negative control has no description. No partial record." % cid)
        if (cid == SELF_ID) != (mutation == "control_removed"):
            raise ControlError("%s: self control is reserved for %s. No partial record." % (cid, SELF_ID))
        controls[cid] = c
    missing = [cid for cid in ids if cid not in controls]
    if missing:
        raise ControlError("%s: executable audit row has no negative control. No partial record." % ", ".join(missing))

    stored = read_json(stored_path)
    if not isinstance(stored, dict) or not isinstance(stored.get("rows"), list):
        raise ControlError("pre-registered expectations are malformed. No partial record.")
    expected: dict[str, Any] = {}
    for row in stored["rows"]:
        if not isinstance(row, dict) or not isinstance(row.get("claim_id"), str):
            raise ControlError("pre-registered expectation row is malformed. No partial record.")
        cid = row["claim_id"]
        if cid in expected:
            raise ControlError("%s: duplicate pre-registered expectation. No partial record." % cid)
        expected[cid] = row
    if set(expected) != set(ids):
        raise ControlError("pre-registered expectations do not cover exactly the executable audit rows. No partial record.")
    out: dict[str, Any] = {}
    for exp in live:
        cid = exp["claim_id"]
        row = expected[cid]
        d = digest(exp)
        if row.get("expectation_sha256") != d or digest(row.get("expectation")) != d:
            raise ControlError("%s: live expectation differs from the pre-registered expectation. No partial record." % cid)
        if not exp["steps"]:
            raise ControlError("%s: executable audit row has no command. No partial record." % cid)
        if controls[cid]["mutation"].startswith("split_"):
            args = [a for s in exp["steps"] for a in s["args"]]
            if "--emit-split" not in args or SPLIT not in args:
                raise ControlError("%s: split control needs an emitted split record. No partial record." % cid)
        out[cid] = exp
    return controls, out


def _ledger(path: Path, mutation: str) -> bytes:
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    lines = text.splitlines(keepends=True)
    ending = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if len(rows) < 3:
        raise ControlError("ledger copy has too few rows. No partial record.")
    header = rows[0]
    if mutation == "ledger_duplicate":
        rows.append(list(rows[1]))
    elif mutation == "ledger_missing_column":
        if "fallback_charge" not in header:
            raise ControlError("ledger copy has no fallback_charge column. No partial record.")
        i = header.index("fallback_charge")
        for row in rows:
            del row[i]
    else:
        col = "agree" if mutation == "ledger_disagree" else "fallback_charge"
        if col not in header:
            raise ControlError("ledger copy has no %s column. No partial record." % col)
        i = header.index(col)
        target = rows[1] if mutation == "ledger_disagree" else rows[2]
        if mutation == "ledger_disagree":
            target[i] = "0" if target[i] != "0" else "1"
        elif mutation == "ledger_charge_noninteger":
            target[i] = "many"
        elif mutation == "ledger_charge_changed":
            target[i] = "1"
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator=ending).writerows(rows)
    return buf.getvalue().encode("utf-8")


def _replace_once(data: bytes, old: bytes, new: bytes) -> bytes:
    if data.count(old) != 1:
        raise ControlError("negative-control target text was not found exactly once. No partial record.")
    return data.replace(old, new)


def mutate(data: bytes, mutation: str, path: Path | None = None) -> bytes:
    try:
        if mutation.startswith("ledger_"):
            if path is None:
                raise ControlError("ledger path missing. No partial record.")
            changed = _ledger(path, mutation)
        elif mutation == "orbit_start":
            changed = _replace_once(data, b"        config=(6,),\n", b"        config=(5,),\n")
        elif mutation in ("receipt_malformed", "receipt_removed", "receipt_unsuccessful"):
            lines = data.decode("utf-8").splitlines(keepends=True)
            if not lines:
                raise ControlError("receipt copy is empty. No partial record.")
            if mutation == "receipt_malformed":
                lines[0] = "{not json\n"
            elif mutation == "receipt_removed":
                del lines[0]
            else:
                obj = json.loads(lines[0])
                obj["receipt"]["success"] = not obj["receipt"]["success"]
                lines[0] = json.dumps(obj, separators=(",", ":")) + "\n"
            changed = "".join(lines).encode("utf-8")
        elif mutation.startswith("split_"):
            obj = json.loads(data.decode("utf-8"))
            key = {
                "split_spec_digest": "spec_sha256",
                "split_input_digest": "input_sha256",
                "split_derivation_digest": "derivation_sha256",
            }.get(mutation)
            if key is not None:
                value = obj["derivation"][key]
                obj["derivation"][key] = ("1" if value[0] == "0" else "0") + value[1:]
            else:
                specialized = obj["derivation"]["output"]["specialized"]
                specialized["n_closed"] = specialized["n_closed"] + 1
            changed = (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")
        elif mutation == "preregistered_digest":
            obj = json.loads(data.decode("utf-8"))
            row = obj["rows"][0]
            value = row["expectation_sha256"]
            row["expectation_sha256"] = ("1" if value[0] == "0" else "0") + value[1:]
            changed = (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")
        elif mutation == "mod3_cnf_balanced":
            old = b"1 2 3 0\n-1 -2 0\n-1 -3 0\n-2 -3 0\n"
            if data.splitlines(keepends=True)[1:5] != old.splitlines(keepends=True):
                raise ControlError("mod3 CNF control block differs. No partial record.")
            changed = _replace_once(data, old, b"-1 2 0\n-2 1 0\n-2 3 0\n-3 2 0\n")
        elif mutation == "dual_checker_independence_swapped":
            before = b'    # The record is assembled from the rows above.\n'
            changed = _replace_once(data, before, b'    _by_id = {r["claim_id"]: r for r in rows}\n    _c01 = _by_id["C01"]\n    _c02 = _by_id["C02"]\n    for _r in (_c01, _c02):\n        for _side in ("first", "second"):\n            _inputs = [x for x in _r["analysis"][_side]["inputs"] if x != "harness/136/ledger.csv"]\n            if _r is _c01:\n                _inputs.append("harness/136/ledger.csv")\n            _r["analysis"][_side]["inputs"] = sorted(_inputs)\n        _r["sharing"] = sharing(repo, _r["analysis"]["first"], _r["analysis"]["second"])\n        _r.update(pair_result("passed", "passed", _r["sharing"]))\n    counts = record_counts(rows)\n' + before)
        elif mutation == "kernel_liveness_relabeled":
            obj = json.loads(data.decode("utf-8"))
            cell = obj["starts"]["colder"]["switches"]["theta_mid_shift"]
            if cell["measured_class"]["node_E"] != "noise":
                raise ControlError("kernel liveness control cell is not a below-floor cell. No partial record.")
            cell["measured_class"]["node_E"] = "LIVE"
            cell["class"]["node_E"] = "LIVE"
            changed = (json.dumps(obj, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        elif mutation == "gate_timing_gap_zeroed":
            obj = json.loads(data.decode("utf-8"))
            block = obj["starts"]["colder"]
            if not isinstance(block["gap"], float) or block["gap"] == 0.0:
                raise ControlError("gate timing control gap is not a nonzero stored gap. No partial record.")
            block["gap"] = 0.0
            changed = (json.dumps(obj, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        elif mutation == "control_removed":
            obj = json.loads(data.decode("utf-8"))
            obj["controls"] = [c for c in obj["controls"] if c.get("claim_id") != "C01"]
            changed = (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")
        else:
            raise ControlError("unknown negative control. No partial record.")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ControlError("negative control %s could not be applied (%s). No partial record." % (
            mutation, type(exc).__name__)) from exc
    if changed == data:
        raise ControlError("negative control %s left its input unchanged. No partial record." % mutation)
    return changed


def normalize(text: str, repo: Path) -> str:
    text = text.replace(str(repo.resolve()), "<repo>")
    return re.sub(r"^(solver_ms\b[^\n]*\):).*$", r"\1 <timing>", text, flags=re.MULTILINE)


def run_row(repo: Path, exp: dict[str, Any], control: dict[str, Any] | None) -> dict[str, Any]:
    cid = exp["claim_id"]
    steps = exp["steps"]
    self_check = cid == SELF_ID
    if self_check:
        steps = [{
            "args": ["negative_control_record.py", "--check-controls", "--verify"],
            "exit_code": exp["steps"][0]["exit_code"],
            "stdout_markers": [],
            "stdout_sha256": None,
            "file_sha256": None,
        }]
    if cid == "C31":
        # C28 runs the negative controls of every row. C31 covers C28, so this
        # control runs the same agreement procedure on C01 and C02 only.
        steps = [{
            "args": ["dual_checker_agreement.py", "--control-row", "--verify"],
            "exit_code": exp["steps"][0]["exit_code"],
            "stdout_markers": ["control rows C01 and C02 only; not the full agreement record",
                               "C01  two-checkers  verdicts=passed,passed  agree=true",
                               "verify: ok"],
            "stdout_sha256": None,
            "file_sha256": None,
        }]
    problems: list[str] = []
    exits: list[int] = []
    unfinished = False
    broken: dict[str, str] = {}
    target = control["target"] if control is not None else None
    path = None if target is None else (repo / target)
    original = None
    try:
        if control is not None and target != SPLIT:
            assert path is not None
            original = path.read_bytes()
            changed = mutate(original, control["mutation"], path)
            path.write_bytes(changed)
            broken = {"baseline_sha256": sha(original), "broken_input_sha256": sha(changed)}
        with tempfile.TemporaryDirectory(prefix="negative-control-split-") as tmp:
            split = Path(tmp) / "SPLIT.json"
            for index, step in enumerate(steps, 1):
                args = [a.replace(SPLIT, str(split)) for a in step["args"]]
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
                if self_check:
                    env[NESTED_ENV] = "1"
                    if control is not None:
                        args = ["negative_control_record.py", "--verify"]
                if (control is not None and target == SPLIT and SPLIT in step["args"]):
                    if not split.is_file():
                        unfinished = True
                        problems.append("emitted split record is missing")
                        break
                    before = split.read_bytes()
                    after = mutate(before, control["mutation"])
                    split.write_bytes(after)
                    broken = {"baseline_sha256": sha(before), "broken_input_sha256": sha(after)}
                try:
                    proc = subprocess.run(
                        [sys.executable, *args], cwd=repo / "pack_side", env=env,
                        capture_output=True, text=True, timeout=300, check=False,
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    unfinished = True
                    problems.append("step %d did not finish (%s)" % (index, type(exc).__name__))
                    break
                exits.append(proc.returncode)
                if self_check and proc.returncode == 3:
                    unfinished = True
                    problems.append("step %d: nested negative-control run was stopped" % index)
                if "Traceback (most recent call last):" in proc.stderr:
                    unfinished = True
                    problems.append("step %d ended with an unhandled error" % index)
                if proc.returncode != step["exit_code"]:
                    problems.append("step %d: exit %d, expected %d" % (index, proc.returncode, step["exit_code"]))
                for marker in step["stdout_markers"]:
                    if marker not in proc.stdout:
                        problems.append("step %d: missing marker %r" % (index, marker))
                if "--emit-split" in step["args"]:
                    split.write_text(proc.stdout, encoding="utf-8")
                if step["stdout_sha256"] is not None:
                    if sha(normalize(proc.stdout, repo).encode("utf-8")) != step["stdout_sha256"]:
                        problems.append("step %d: stdout sha256 differs" % index)
                if step["file_sha256"] is not None:
                    got = sha(split.read_bytes()) if split.is_file() else None
                    if got != step["file_sha256"]:
                        problems.append("step %d: split file sha256 differs" % index)
            for fc in exp["file_checks"]:
                fp = repo / fc["path"]
                got = sha(fp.read_bytes()) if fp.is_file() else None
                if got != fc["sha256"]:
                    problems.append("%s: sha256 differs from expected" % fc["path"])
    except OSError as exc:
        raise ControlError("%s: temporary copy could not be read or written (%s). No partial record." % (
            cid, type(exc).__name__)) from exc
    finally:
        if path is not None and original is not None:
            path.write_bytes(original)
    if control is not None and not broken and not unfinished:
        raise ControlError("%s: negative control was not applied. No partial record." % cid)
    return {"exit_codes": exits, "problems": problems, "unfinished": unfinished, **broken}


def source_digests(repo: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    paths = [repo / LEDGER, repo / KERNEL]
    paths.extend(sorted((repo / "harness" / "136" / "instances").glob("tseitin3-*.cnf")))
    paths.extend(p for p in (repo / "pack_side").rglob("*")
                 if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"))
    try:
        for p in sorted(paths):
            out[p.relative_to(repo).as_posix()] = sha(p.read_bytes())
    except OSError as exc:
        raise ControlError("source files could not be read (%s). No partial record." % type(exc).__name__) from exc
    return out


def classify(baseline: dict[str, Any], control_run: dict[str, Any]) -> str:
    if baseline["unfinished"] or baseline["problems"]:
        return "baseline_failed"
    if control_run["unfinished"]:
        return "unfinished"
    if not control_run["problems"]:
        return "accepted"
    return "rejected"


def _rows_for(copy: Path, ids: list[str], expectations: dict[str, Any],
              controls: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for cid in ids:
        exp = expectations[cid]
        control = controls[cid]
        baseline = run_row(copy, exp, None)
        result = run_row(copy, exp, control)
        outcome = classify(baseline, result)
        rows.append({
            "claim_id": cid,
            "commands": [" ".join(["python3", *s["args"]]).replace(SPLIT, "SPLIT.json")
                         for s in exp["steps"]],
            "expectation_sha256": digest(exp),
            "negative_control": {
                "mutation": control["mutation"],
                "target": control["target"],
                "description": control["description"],
                "control_sha256": control["control_sha256"],
                "baseline_sha256": result.get("baseline_sha256"),
                "broken_input_sha256": result.get("broken_input_sha256"),
            },
            "baseline_accepted": not baseline["unfinished"] and not baseline["problems"],
            "baseline_exit_codes": baseline["exit_codes"],
            "control_exit_codes": result["exit_codes"],
            "outcome": outcome,
            "rejected": outcome == "rejected",
            "rejection_reasons": result["problems"],
        })
    return rows


def build_report(repo: Path = HERE.parent, controls_path: Path | None = None) -> dict[str, Any]:
    pack = repo / "pack_side"
    controls_path = controls_path or pack / "negative_control_record.json"
    live, commentary = executable_claims(pack / "claim_recheck_audit.py")
    controls, expectations = load_controls(controls_path, live, pack / "preregistered_checks.json")
    if os.environ.get(NESTED_ENV) == "1":
        raise NestedControlError("nested negative-control run is not started. No partial record.")
    before = source_digests(repo)
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="negative-control-") as tmp:
            copy = Path(tmp) / "repo"
            copy.mkdir()
            shutil.copytree(pack, copy / "pack_side",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            (copy / "harness" / "136").mkdir(parents=True)
            shutil.copy2(repo / LEDGER, copy / LEDGER)
            (copy / "harness" / "136" / "instances").mkdir()
            for cnf in sorted((repo / "harness" / "136" / "instances").glob("tseitin3-*.cnf")):
                shutil.copy2(cnf, copy / "harness" / "136" / "instances" / cnf.name)
            shutil.copy2(repo / KERNEL, copy / KERNEL)
            if controls_path.resolve() != (pack / "negative_control_record.json").resolve():
                shutil.copy2(controls_path, copy / "pack_side" / "negative_control_record.json")
            workers = min(4, max(1, os.cpu_count() or 1), len(expectations))
            ids = sorted(expectations)
            copies = [copy]
            for i in range(1, workers):
                other = Path(tmp) / ("repo-%d" % i)
                shutil.copytree(copy, other)
                copies.append(other)
            chunks = [ids[i::workers] for i in range(workers)]
            if workers == 1:
                rows = _rows_for(copy, ids, expectations, controls)
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(_rows_for, copies[i], chunks[i], expectations, controls)
                               for i in range(workers)]
                    for future in futures:
                        rows.extend(future.result())
            rows.sort(key=lambda r: r["claim_id"])
            for row in rows:
                if row["outcome"] != "rejected":
                    problems.append("%s: negative control %s" % (row["claim_id"], row["outcome"]))
    except OSError as exc:
        raise ControlError("temporary copy could not be created (%s). No partial record." % type(exc).__name__) from exc
    after = source_digests(repo)
    unchanged = before == after
    if not unchanged:
        problems.append("source files changed during the negative-control run")
    if not UNCOVERED_STAGES:
        problems.append("uncovered_stages is empty")
    rejected = sum(1 for r in rows if r["rejected"])
    return {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": not problems,
        "problems": problems,
        "executable_rows": len(live),
        "commentary_only_rows": commentary,
        "control_rows": len(rows),
        "baseline_accepted_rows": sum(1 for r in rows if r["baseline_accepted"]),
        "rejected_controls": rejected,
        "accepted_controls": sum(1 for r in rows if r["outcome"] == "accepted"),
        "unfinished_or_baseline_failed": sum(
            1 for r in rows if r["outcome"] in ("unfinished", "baseline_failed")),
        "source_files_unchanged": unchanged,
        "input_sha256": {LEDGER: before[LEDGER], RECEIPTS: before.get(RECEIPTS)},
        "controls_sha256": digest([controls[cid] for cid in sorted(controls)]),
        "rows": rows,
        "verdict": (
            "every executable audit row rejected its negative control in a temporary copy; "
            "audit integrity is not theorem truth"
            if not problems else
            "the negative-control record failed; audit integrity is not theorem truth"
        ),
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
        "uncovered_stages_note": "this record tries one negative control per executable audit row; "
                                 "the stages listed here are not covered",
    }


def format_report(rec: dict[str, Any]) -> str:
    lines = [
        "negative_control_record (%s; format label only, not a schema; schema remains "
        "mbcad.receipt.v0; closed is never certified)" % FORMAT,
        "ok: %s" % rec["ok"],
        "executable rows: %d  negative controls: %d  rejected: %d  accepted: %d" % (
            rec["executable_rows"], rec["control_rows"], rec["rejected_controls"], rec["accepted_controls"]),
        "unchanged baselines accepted: %d/%d" % (rec["baseline_accepted_rows"], rec["control_rows"]),
        "unfinished or baseline failed: %d" % rec["unfinished_or_baseline_failed"],
        "source files unchanged: %s" % rec["source_files_unchanged"],
        "",
        "rows:",
    ]
    for r in rec["rows"]:
        c = r["negative_control"]
        lines.append("  %s  %s  target %s  control exit %s  outcome: %s" % (
            r["claim_id"], c["mutation"], "SPLIT.json" if c["target"] == SPLIT else c["target"],
            ",".join(str(x) for x in r["control_exit_codes"]) or "(none)",
            r["outcome"]))
    lines += ["", "verdict: %s" % rec["verdict"],
              "uncovered stages (%d):" % len(rec["uncovered_stages"])]
    for st in rec["uncovered_stages"]:
        lines.append("  %s: %s" % (st["stage"], st["why"]))
    for p in rec["problems"]:
        lines.append("  PROBLEM " + p)
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one negative control per executable audit row in temporary copies.")
    parser.add_argument("--controls", default=None, help="negative-control manifest JSON")
    parser.add_argument("--check-controls", action="store_true",
                        help="check only that every executable audit row has a negative control")
    parser.add_argument("--json", action="store_true", help="emit the JSON record")
    parser.add_argument("--verify", action="store_true", help="exit 1 unless every check passes")
    args = parser.parse_args(list(argv) if argv is not None else None)
    path = Path(args.controls) if args.controls else HERE / "negative_control_record.json"
    try:
        if args.check_controls:
            live, _ = executable_claims(HERE / "claim_recheck_audit.py")
            controls, _ = load_controls(path, live, HERE / "preregistered_checks.json")
            if args.json:
                json.dump({"ok": True, "executable_rows": len(live), "control_rows": len(controls)},
                          sys.stdout, indent=2, sort_keys=True)
                sys.stdout.write("\n")
            else:
                sys.stdout.write("control coverage: %d/%d\n" % (len(controls), len(live)))
                if args.verify:
                    sys.stdout.write("verify: ok\n")
            return 0
        rec = build_report(HERE.parent, path)
    except NestedControlError as exc:
        print("negative_control_record: " + str(exc), file=sys.stderr)
        return 3
    except ControlError as exc:
        print("negative_control_record: " + str(exc), file=sys.stderr)
        return 1
    if args.json:
        json.dump(rec, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_report(rec))
        if args.verify:
            sys.stdout.write("verify: %s\n" % ("ok" if rec["ok"] else "FAILED"))
    return 0 if rec["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
