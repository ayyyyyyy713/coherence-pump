#!/usr/bin/env python3
"""Dual-checker agreement record (pack-side only).

For every audit row, compare the verdict of the row's own recheck command
with the verdict of pack_side/verify_pack_computations.py where that verifier
covers the row. Record both verdicts and whether they agree. A disagreement,
or a failed checker, is a failed row. Nothing is repaired.

Sharing is determined for each pair from AST imports, executed local modules,
identical nontrivial function bodies, and the files each checker opens during
the same run. Agreement with shared code or shared inputs is a consistency
check only. A row with one checker is single-checker and is not an agreement.

This record covers C01-C30, C32 and C33. C31, which runs this record, is
listed separately and is not rerun inside itself.

python3 dual_checker_agreement.py [--json] [--verify]
python3 dual_checker_agreement.py --record FILE [--json] [--verify]
python3 dual_checker_agreement.py --control-row [--json] [--verify]

--control-row reruns only C01 and C02 through the same procedure. The negative-control
record uses it so that C28, which checks C31, does not recursively rerun itself.
Its output is labeled as a control row and is not the full record.

Standard library only. Writes no file in the repository. No open row is
closed; rule sets and the declared bound 100000 are unchanged. Closed is never
certified. Schema remains mbcad.receipt.v0.
"""

from __future__ import annotations

import argparse
import ast
import copy
import functools
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Sequence

FORMAT = "pack-side.dual-checker-agreement.v0"
HERE = Path(__file__).resolve().parent
SELF_ID = "C31"
SECOND = "pack_side/verify_pack_computations.py"
ACTIVE_ENV = "PACK_SIDE_DUAL_CHECKER_ACTIVE"
UNCOVERED_STAGES = (
    {"stage": "python_runtime_and_host",
     "why": "all checkers run on the same Python standard library and host; this common runtime is not counted separately"},
    {"stage": "embedded_declarations",
     "why": "two checkers may each hold their own written copy of the same declared examples or rule parameters; only identical function bodies and shared files are compared"},
    {"stage": "output_comparison",
     "why": "the second checker runs the first checker as a separate process and compares its recomputation with the first checker's output; this dependency is recorded per pair and is not counted as a shared code file or a shared input file"},
    {"stage": "verifier_section_inputs",
     "why": "the inputs of the second checker are those opened by the whole verifier section that covers the row, which can include inputs used by another row of that section"},
    {"stage": "unexecuted_paths",
     "why": "runtime input tracing covers the paths executed in this run; static imports are added to the code analysis"},
    {"stage": "statement_anchors",
     "why": "the audit's statement-anchor check is not a second computation of the row and is not counted as a checker"},
    {"stage": "stray_files",
     "why": "the negative-control checkers of C28 read every file under pack_side/ to snapshot and compare the source files; any extra or untracked file there is recorded as a C28 input and changes the record and its record_sha256"},
    {"stage": "repository_state_outside_run",
     "why": "the record describes this run only; agreement is not theorem truth"},
)


class RecordError(ValueError):
    """Fail-closed error."""


TRACE = r"""
import os, sys, json, atexit
_dir = os.environ.get("PACK_SIDE_DUAL_TRACE")
if _dir:
    _path = os.path.join(_dir, "%d.jsonl" % os.getpid())
    _busy = False
    _seen = set()

    def _fatal(exc):
        global _busy
        _busy = True
        try:
            fd = os.open(os.path.join(_dir, "trace-error-%d" % os.getpid()),
                         os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, (type(exc).__name__ + "\n").encode("ascii", "replace"))
            finally:
                os.close(fd)
        except BaseException:
            pass
        os._exit(70)

    def _write(item):
        global _busy
        _busy = True
        try:
            with open(_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(item) + "\n")
        except BaseException as exc:
            _fatal(exc)
        finally:
            _busy = False

    try:
        _script = ""
        _args = list(getattr(sys, "orig_argv", []))[1:]
        while _args:
            _a = _args.pop(0)
            if _a in ("-X", "-W"):
                if _args:
                    _args.pop(0)
                continue
            if _a.startswith("-"):
                continue
            _script = os.path.abspath(_a)
            break
        _write(["process", os.getpid(), os.getppid(), _script])
    except BaseException as exc:
        _fatal(exc)

    def _hook(event, args):
        if _busy or (event != "open" and event != "exec"):
            return
        try:
            if event == "open":
                p = args[0]
                if isinstance(p, int) or p is None:
                    return
                p = os.path.abspath(os.fsdecode(p))
                if p.startswith(_dir + os.sep):
                    return
                mode = args[1]
                flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
                if isinstance(mode, str):
                    if "r" not in mode and "+" not in mode:
                        return
                elif (flags & os.O_ACCMODE) == os.O_WRONLY:
                    return
                item = ("open", os.getpid(), p)
            else:
                co = args[0]
                if co.co_name != "<module>" or not co.co_filename:
                    return
                item = ("exec", os.getpid(), os.path.abspath(co.co_filename))
            if item not in _seen:
                _write(list(item))
                _seen.add(item)
        except BaseException as exc:
            _fatal(exc)

    def _finished():
        _write(["finished", os.getpid()])

    try:
        sys.addaudithook(_hook)
        atexit.register(_finished)
    except BaseException as exc:
        _fatal(exc)
"""


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _literal(node: ast.AST) -> Any:
    if isinstance(node, ast.Name) and node.id in ("EXECUTABLE", "COMMENTARY"):
        return {"EXECUTABLE": "executable-recheck", "COMMENTARY": "commentary-only"}[node.id]
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError) as exc:
        raise RecordError("unsupported value in the audit registry") from exc


def read_registry(repo: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    path = repo / "pack_side" / "claim_recheck_audit.py"
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise RecordError("audit registry cannot be read") from exc
    values: dict[str, ast.AST] = {}
    for n in tree.body:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    values[t.id] = n.value
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None:
            values[n.target.id] = n.value
    calls = values.get("CLAIMS")
    mapping = values.get("SEPARATE_PACK_CLAIMS")
    if not isinstance(calls, ast.Tuple) or mapping is None:
        raise RecordError("audit registry lacks CLAIMS or SEPARATE_PACK_CLAIMS")
    claims = []
    seen = set()
    for c in calls.elts:
        if not isinstance(c, ast.Call) or not isinstance(c.func, ast.Name) or c.func.id != "Claim" or len(c.args) < 4:
            raise RecordError("unexpected audit registry entry")
        cid = _literal(c.args[0])
        if cid in seen:
            raise RecordError("duplicate audit row %s" % cid)
        seen.add(cid)
        fields = {kw.arg: kw.value for kw in c.keywords}
        if len(c.args) > 4:
            fields["steps"] = c.args[4]
        if len(c.args) > 5:
            fields["file_checks"] = c.args[5]
        steps = []
        if "steps" in fields:
            if not isinstance(fields["steps"], (ast.Tuple, ast.List)):
                raise RecordError("unexpected steps for %s" % cid)
            for s in fields["steps"].elts:
                if not isinstance(s, ast.Call):
                    raise RecordError("unexpected step for %s" % cid)
                step = {"args": None, "exit_code": 0, "stdout_markers": (),
                        "stdout_sha256": None, "file_sha256": None}
                names = list(step)
                for name, value in zip(names, s.args):
                    step[name] = _literal(value)
                for kw in s.keywords:
                    step[kw.arg] = _literal(kw.value)
                step["args"] = list(step["args"])
                step["stdout_markers"] = list(step["stdout_markers"])
                steps.append(step)
        kind = _literal(c.args[3])
        if kind not in ("executable-recheck", "commentary-only"):
            raise RecordError("unknown claim kind for %s" % cid)
        claims.append({
            "claim_id": cid,
            "kind": kind,
            "steps": steps,
            "file_checks": [{"path": p, "sha256": h} for p, h in
                            (_literal(fields["file_checks"]) if "file_checks" in fields else ())],
        })
    separate = _literal(mapping)
    if not isinstance(separate, dict) or any(k not in seen for k in separate):
        raise RecordError("separate verifier mapping names an unknown audit row")
    return claims, {str(k): str(v) for k, v in separate.items()}


def _repo_path(repo: Path, raw: str) -> str | None:
    p = Path(os.path.abspath(raw))
    parts = list(p.parts)
    if "__pycache__" in parts and p.suffix == ".pyc":
        i = parts.index("__pycache__")
        name = p.name.split(".")[0] + ".py"
        p = Path(*parts[:i], name)
        parts = list(p.parts)
    try:
        rel = p.relative_to(repo)
        if p.is_file():
            return rel.as_posix()
        return None
    except ValueError:
        pass
    # Temporary copies made by negative controls retain the repository layout.
    for i, part in enumerate(parts[1:-1], 1):
        if part in ("pack_side", "harness"):
            rel = Path(*parts[i:])
            candidate = repo / rel
            if candidate.is_file() and (part == "harness" or (
                    part == "pack_side" and len(rel.parts) == 2)):
                return rel.as_posix()
    name = p.name
    if name == "SPLIT.json" or (name.startswith("split-C") and name.endswith(".json")):
        return "<split record>"
    return None


def _run(repo: Path, args: Sequence[str], trace_base: Path, index: int,
         trace_dirs: list[Path]) -> subprocess.CompletedProcess:
    trace = trace_base / ("%d-%d" % (index, len(trace_dirs)))
    trace.mkdir()
    trace_dirs.append(trace)
    hook = trace_base / "hook"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PACK_SIDE_DUAL_TRACE=str(trace))
    env[ACTIVE_ENV] = "1"
    old = os.environ.get("PYTHONPATH")
    env["PYTHONPATH"] = str(hook) + (os.pathsep + old if old else "")
    try:
        proc = subprocess.Popen(
            [sys.executable, *args], cwd=repo / "pack_side", env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
    except OSError as exc:
        raise RecordError("could not start %s" % args[0]) from exc
    try:
        out, err = proc.communicate(timeout=600)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise RecordError("%s timed out" % args[0])
    (trace / "root").write_text(str(proc.pid), encoding="ascii")
    return subprocess.CompletedProcess(list(args), proc.returncode, out, err)


def collect_trace(repo: Path, traces: Sequence[Path], follow_children: bool) -> dict[str, list[str]]:
    executed: set[str] = set()
    opened: set[str] = set()
    children: set[str] = set()
    for trace in traces:
        try:
            if list(trace.glob("trace-error-*")):
                raise RecordError("execution tracing failed")
            root = int((trace / "root").read_text(encoding="ascii"))
            events = []
            for f in sorted(trace.glob("*.jsonl")):
                for line in f.read_text(encoding="utf-8").splitlines():
                    events.append(json.loads(line))
        except RecordError:
            raise
        except (OSError, ValueError) as exc:
            raise RecordError("execution trace is missing or malformed") from exc
        widths = {"process": 4, "open": 3, "exec": 3, "finished": 2}
        for e in events:
            if not isinstance(e, list) or not e or not isinstance(e[0], str) \
                    or e[0] not in widths or len(e) != widths[e[0]]:
                raise RecordError("execution trace is missing or malformed")
        processes = {e[1]: (e[2], e[3]) for e in events if e[0] == "process"}
        finished = {e[1] for e in events if e[0] == "finished"}
        if set(processes) != finished:
            raise RecordError("execution trace is incomplete")
        if root not in processes:
            raise RecordError("execution trace has no root process")
        included = {root}
        if follow_children:
            changed = True
            while changed:
                changed = False
                for pid, (parent, _) in processes.items():
                    if pid not in included and parent in included:
                        included.add(pid)
                        changed = True
        for pid, (_, script) in processes.items():
            rel = _repo_path(repo, script) if script else None
            if pid in included:
                if rel:
                    executed.add(rel)
            elif rel:
                children.add(rel)
        mapping: dict[str, str | None] = {}
        for e in events:
            if e[0] == "process" or e[1] not in included:
                continue
            if e[0] == "finished":
                continue
            if e[2] not in mapping:
                mapping[e[2]] = _repo_path(repo, e[2])
            rel = mapping[e[2]]
            if rel is None:
                continue
            if e[0] == "exec":
                executed.add(rel)
            elif e[0] == "open":
                opened.add(rel)
    return {
        "executed": sorted(executed),
        "inputs": sorted(opened - executed),
        "comparison_subprocesses": sorted(children),
    }


@functools.lru_cache(maxsize=256)
def _parse_bytes(data: bytes) -> ast.AST:
    return ast.parse(data.decode("utf-8"))


def _parse(path: Path) -> ast.AST:
    return _parse_bytes(path.read_bytes())


def local_module(repo: Path, name: str) -> str | None:
    top = name.split(".")[0]
    for base in ("pack_side", ""):
        rel = (Path(base) / (top + ".py")).as_posix()
        if (repo / rel).is_file():
            return rel
    return None


@functools.lru_cache(maxsize=256)
def _import_names(data: bytes) -> tuple[tuple[str, ...], bool]:
    tree = _parse_bytes(data)
    out: list[str] = []
    dynamic = False
    for n in ast.walk(tree):
        names: list[str] = []
        if isinstance(n, ast.Import):
            names = [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            if n.level:
                dynamic = True
            if n.module:
                names = [n.module]
            else:
                names = [a.name for a in n.names]
        elif isinstance(n, ast.Call):
            fn = n.func
            called = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            if called in ("__import__", "import_module"):
                if n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                    names = [n.args[0].value]
                else:
                    dynamic = True
            elif called in ("spec_from_file_location", "run_path", "run_module"):
                dynamic = True
        out.extend(names)
    return tuple(dict.fromkeys(out)), dynamic


def import_closure(repo: Path, entries: Sequence[str]) -> dict[str, Any]:
    seen: set[str] = set()
    dynamic: set[str] = set()
    todo = list(entries)
    resolved: dict[str, str | None] = {}
    while todo:
        rel = todo.pop()
        if rel in seen:
            continue
        seen.add(rel)
        try:
            names, has_dynamic = _import_names((repo / rel).read_bytes())
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            raise RecordError("cannot analyze %s" % rel) from exc
        if has_dynamic:
            dynamic.add(rel)
        for name in names:
            if name not in resolved:
                resolved[name] = local_module(repo, name)
            found = resolved[name]
            if found and found not in seen:
                todo.append(found)
    return {"modules": sorted(seen), "dynamic_loading": sorted(dynamic)}


def function_bodies(repo: Path, modules: Sequence[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for rel in modules:
        if not rel.endswith(".py"):
            continue
        for key, name in _module_functions(str((repo / rel)), sha((repo / rel).read_bytes())):
            out.setdefault(key, []).append("%s:%s" % (rel, name))
    return out


@functools.lru_cache(maxsize=256)
def _module_functions(path: str, digest: str) -> tuple[tuple[str, str], ...]:
    tree = _parse(Path(path))
    out = []
    for n in ast.walk(tree):
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = list(n.body)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            body = body[1:]
        module = ast.Module(body=body, type_ignores=[])
        if sum(1 for _ in ast.walk(module)) < 40:
            continue
        key = sha(ast.dump(module, include_attributes=False).encode("utf-8"))
        out.append((key, n.name))
    return tuple(out)


def describe_checker(repo: Path, entries: Sequence[str], trace: dict[str, list[str]],
                     extra_inputs: Sequence[str] = ()) -> dict[str, Any]:
    static = import_closure(repo, list(entries) + [x for x in trace["executed"] if x.endswith(".py") and x not in entries])
    code = sorted(set(static["modules"]) | set(trace["executed"]))
    inputs = sorted((set(trace["inputs"]) | set(extra_inputs)) - set(code))
    return {
        "checkers": list(entries),
        "code": code,
        "dynamic_loading": static["dynamic_loading"],
        "inputs": inputs,
        "comparison_subprocesses": trace["comparison_subprocesses"],
    }


def sharing(repo: Path, first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    c1, c2 = set(first["code"]), set(second["code"])
    i1, i2 = set(first["inputs"]), set(second["inputs"])
    f1 = function_bodies(repo, sorted(c1))
    f2 = function_bodies(repo, sorted(c2))
    identical = []
    for key in sorted(set(f1) & set(f2)):
        for a in f1[key]:
            for b in f2[key]:
                if a.split(":", 1)[0] != b.split(":", 1)[0]:
                    identical.append([a, b])
    shared_code = sorted(c1 & c2)
    shared_inputs = sorted((i1 & i2) | (i1 & c2) | (c1 & i2))
    return {
        "shared_code": shared_code,
        "identical_function_bodies": sorted(identical),
        "shared_inputs": shared_inputs,
        "shares_code": bool(shared_code or identical),
        "shares_inputs": bool(shared_inputs),
        "second_checker_compares_with_first_output": bool(set(second["comparison_subprocesses"]) & set(first["checkers"])),
    }


def pair_result(first: str, second: str, share: dict[str, Any]) -> dict[str, Any]:
    if first not in ("passed", "failed") or second not in ("passed", "failed"):
        raise RecordError("checker verdict must be passed or failed")
    agree = first == second
    if not agree:
        status = "disagreement"
    elif first == "failed":
        status = "agreed-failure"
    elif share["shares_code"] or share["shares_inputs"]:
        status = "consistency-check"
    else:
        status = "independent-agreement"
    return {
        "agree": agree,
        "status": status,
        "counted_as_agreement": agree and first == "passed",
        "counted_as_independent": status == "independent-agreement",
        "ok": agree and first == "passed",
    }


def primary_run(repo: Path, claim: dict[str, Any], base: Path, index: int) -> tuple[str, dict[str, list[str]], list[str]]:
    traces: list[Path] = []
    ok = True
    with tempfile.TemporaryDirectory(prefix="dual-checker-split-") as tmp:
        split = Path(tmp) / "SPLIT.json"
        for step in claim["steps"]:
            args = [a.replace("{split}", str(split)) for a in step["args"]]
            p = _run(repo, args, base, index, traces)
            if p.returncode != step["exit_code"]:
                ok = False
            if any(m not in p.stdout for m in step["stdout_markers"]):
                ok = False
            normalized = p.stdout.replace(str(repo.resolve()), "<repo>")
            import re
            normalized = re.sub(r"^(solver_ms\b[^\n]*\):).*$", r"\1 <timing>", normalized, flags=re.M)
            if step["stdout_sha256"] is not None and sha(normalized.encode("utf-8")) != step["stdout_sha256"]:
                ok = False
            if "--emit-split" in step["args"]:
                split.write_text(p.stdout, encoding="utf-8")
            if step["file_sha256"] is not None:
                if not split.is_file() or sha(split.read_bytes()) != step["file_sha256"]:
                    ok = False
    extra = []
    for fc in claim["file_checks"]:
        path = repo / fc["path"]
        extra.append(fc["path"])
        if not path.is_file() or sha(path.read_bytes()) != fc["sha256"]:
            ok = False
    trace = collect_trace(repo, traces, follow_children=True)
    return ("passed" if ok else "failed"), trace, extra


def second_run(repo: Path, section: str, base: Path, index: int) -> tuple[dict[str, str], dict[str, list[str]]]:
    traces: list[Path] = []
    p = _run(repo, ["verify_pack_computations.py", "--" + section, "--json"], base, index, traces)
    try:
        data = json.loads(p.stdout)
        claims = data["claims"]
        if not isinstance(claims, dict):
            raise ValueError("bad claims")
        if data.get("sections") != [section]:
            raise ValueError("unexpected section")
        verdicts = {}
        for cid, value in claims.items():
            if not isinstance(value, dict) or type(value.get("checks")) is not int or type(value.get("failed")) is not int:
                raise ValueError("bad claim result")
            verdicts[cid] = "passed" if value["checks"] > 0 and value["failed"] == 0 else "failed"
        if p.returncode not in (0, 1):
            raise ValueError("bad exit")
        if p.returncode == 0 and any(v == "failed" for v in verdicts.values()):
            raise ValueError("exit contradicts verdict")
        if p.returncode == 1 and all(v == "passed" for v in verdicts.values()):
            verdicts = {cid: "failed" for cid in verdicts}
    except (ValueError, KeyError, TypeError) as exc:
        raise RecordError("second checker returned no usable record for section %s" % section) from exc
    return verdicts, collect_trace(repo, traces, follow_children=False)


def build_record(repo: Path = HERE.parent, nested_control: bool = False,
                 observed: dict[str, Any] | None = None) -> dict[str, Any]:
    repo = repo.resolve()
    claims, separate = read_registry(repo)
    selected = [c for c in claims if c["claim_id"] != SELF_ID]
    if nested_control:
        selected = [c for c in selected if c["claim_id"] in ("C01", "C02")]
    executable = [c for c in selected if c["kind"] == "executable-recheck"]
    for c in executable:
        if not c["steps"]:
            raise RecordError("%s has no command" % c["claim_id"])

    sections = sorted({separate[c["claim_id"]] for c in executable if c["claim_id"] in separate})
    with tempfile.TemporaryDirectory(prefix="dual-checker-trace-") as tmp:
        base = Path(tmp)
        hook = base / "hook"
        hook.mkdir()
        (hook / "sitecustomize.py").write_text(TRACE, encoding="utf-8")
        with ThreadPoolExecutor(max_workers=8) as pool:
            # Start the longest checks first.
            porder = sorted(executable, key=lambda c: (c["claim_id"] != "C28", c["claim_id"]))
            sorder = sorted(sections, key=lambda s: (s != "negative-control", s))
            sf = {}
            pf = {}
            if not nested_control:
                for i, c in enumerate(porder[:1]):
                    pf[c["claim_id"]] = pool.submit(primary_run, repo, c, base, 100 + i)
            for i, s in enumerate(sorder):
                sf[s] = pool.submit(second_run, repo, s, base, 200 + i)
            for i, c in enumerate(porder):
                if c["claim_id"] not in pf:
                    pf[c["claim_id"]] = pool.submit(primary_run, repo, c, base, i)
            pr = {cid: f.result() for cid, f in pf.items()}
            sr = {s: f.result() for s, f in sf.items()}

    for s, (verdicts, _) in sr.items():
        expected = {cid for cid, sec in separate.items() if sec == s and cid in pf}
        if not nested_control:
            extra = set(verdicts) - set(separate)
            if extra:
                raise RecordError("second checker returned unmapped rows: " + ", ".join(sorted(extra)))
        if not expected.issubset(verdicts):
            raise RecordError("second checker omitted rows in section %s" % s)

    if observed is not None:
        observed.update({"claims": copy.deepcopy(selected), "separate": dict(separate),
                         "primary": copy.deepcopy(pr), "second": copy.deepcopy(sr)})

    rows = []
    for c in selected:
        cid = c["claim_id"]
        if c["kind"] == "commentary-only":
            if cid in separate:
                raise RecordError("%s: commentary-only row has a separate checker" % cid)
            rows.append({"claim_id": cid, "coverage": "none", "status": "commentary-only",
                         "verdicts": [], "agree": None, "counted_as_agreement": False,
                         "counted_as_independent": False, "ok": True})
            continue
        verdict, trace, extra = pr[cid]
        entries = list(dict.fromkeys("pack_side/" + s["args"][0] for s in c["steps"]))
        first = describe_checker(repo, entries, trace, extra)
        row: dict[str, Any] = {
            "claim_id": cid,
            "verdicts": [{"checker": entries, "verdict": verdict}],
        }
        if cid not in separate:
            row.update({
                "coverage": "single-checker",
                "status": "single-checker",
                "agree": None,
                "counted_as_agreement": False,
                "counted_as_independent": False,
                "ok": verdict == "passed",
            })
            rows.append(row)
            continue
        section = separate[cid]
        sverdicts, strace = sr[section]
        second = describe_checker(repo, [SECOND], strace)
        share = sharing(repo, first, second)
        second_verdict = sverdicts[cid]
        row["verdicts"].append({"checker": [SECOND], "verdict": second_verdict})
        row.update({
            "coverage": "two-checkers",
            "second_checker_section": section,
            "sharing": share,
            "analysis": {"first": first, "second": second},
        })
        row.update(pair_result(row["verdicts"][0]["verdict"], row["verdicts"][1]["verdict"], share))
        rows.append(row)

    counts = record_counts(rows)
    # The record is assembled from the rows above.
    ok = bool(rows) and counts["failed_rows"] == 0
    rec = {
        "format": FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": ok,
        "excluded_self": {
            "claim_id": SELF_ID,
            "why": "C31 runs this agreement record; it is not rerun inside itself and is not counted as an agreement",
        },
        "counts": counts,
        "rows": rows,
        "verdict": (
            "every two-checker row agrees with both checkers passing; shared code or inputs give a consistency check only; closed is never certified"
            if ok else
            "one or more rows failed; both verdicts are recorded as observed and nothing is repaired"
        ),
        "uncovered_stages": [dict(s) for s in UNCOVERED_STAGES],
    }
    if nested_control:
        rec["scope"] = "control rows C01 and C02 only; not the full agreement record"
    rec["record_sha256"] = sha(canonical(rec).encode("ascii"))
    return rec


def row_line(r: dict[str, Any]) -> str:
    verdicts = ",".join(v["verdict"] for v in r["verdicts"]) or "none"
    if r["coverage"] == "two-checkers":
        s = r["sharing"]
        return "%s  %s  verdicts=%s  agree=%s  shared_code=%s  shared_inputs=%s  independent_code_and_input_files=%s  %s" % (
            r["claim_id"], r["coverage"], verdicts, str(r["agree"]).lower(),
            str(s["shares_code"]).lower(), str(s["shares_inputs"]).lower(),
            str(r["counted_as_independent"]).lower(), r["status"])
    return "%s  %s  verdicts=%s  %s" % (r["claim_id"], r["coverage"], verdicts, r["status"])


def format_record(rec: dict[str, Any]) -> str:
    c = rec["counts"]
    lines = [
        "dual_checker_agreement (%s; closed is never certified)" % FORMAT,
        "ok: %s" % rec["ok"],
    ]
    lines.extend(row_line(r) for r in rec["rows"])
    lines.extend([
        "audit rows: %d  two-checker rows: %d  single-checker rows: %d  commentary-only rows: %d" % (
            c["audit_rows_covered"], c["two_checker_rows"], c["single_checker_rows"], c["commentary_only_rows"]),
        "agreements: %d  consistency checks: %d  agreements independent only in code files and input files: %d  disagreements: %d" % (
            c["agreements"], c["consistency_checks"], c["independent_agreements"], c["disagreements"]),
        "shared-code pairs: %d  shared-input pairs: %d  failed rows: %d" % (
            c["shared_code_pairs"], c["shared_input_pairs"], c["failed_rows"]),
        "verdict: " + rec["verdict"],
        "uncovered stages (%d):" % len(rec["uncovered_stages"]),
    ])
    lines.extend("  %s: %s" % (s["stage"], s["why"]) for s in rec["uncovered_stages"])
    return "\n".join(lines) + "\n"


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def record_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "audit_rows_covered": len(rows),
        "two_checker_rows": sum(r["coverage"] == "two-checkers" for r in rows),
        "single_checker_rows": sum(r["coverage"] == "single-checker" for r in rows),
        "commentary_only_rows": sum(r["coverage"] == "none" for r in rows),
        "agreements": sum(r["counted_as_agreement"] for r in rows),
        "consistency_checks": sum(r["status"] == "consistency-check" for r in rows),
        "independent_agreements": sum(r["counted_as_independent"] for r in rows),
        "disagreements": sum(r["status"] == "disagreement" for r in rows),
        "shared_code_pairs": sum(r.get("sharing", {}).get("shares_code", False) for r in rows),
        "shared_input_pairs": sum(r.get("sharing", {}).get("shares_inputs", False) for r in rows),
        "failed_rows": sum(not r["ok"] for r in rows),
    }


def check_labels(repo: Path, rec: Any, expected_analysis: dict[str, Any] | None = None,
                 expected_rows: list[dict[str, Any]] | None = None) -> list[str]:
    """Recompute sharing and labels; reject a record that differs from its analysis."""
    problems: list[str] = []
    if not isinstance(rec, dict) or not isinstance(rec.get("rows"), list):
        return ["record has no rows"]
    body = {k: v for k, v in rec.items() if k != "record_sha256"}
    if rec.get("record_sha256") != sha(canonical(body).encode("ascii")):
        problems.append("record digest differs")
    rows = rec["rows"]
    if expected_rows is not None:
        if [r.get("claim_id") for r in rows] != [r["claim_id"] for r in expected_rows]:
            problems.append("recorded audit rows differ from the audit registry")
    for r in rows:
        cid = r["claim_id"]
        coverage = r.get("coverage")
        if coverage == "two-checkers":
            analysis = r["analysis"]
            share = sharing(repo, analysis["first"], analysis["second"])
            if canonical(r.get("sharing")) != canonical(share):
                problems.append("%s: recorded sharing differs from sharing recomputed from analysis" % cid)
            verdicts = r["verdicts"]
            if len(verdicts) != 2:
                problems.append("%s: two-checker row does not record two verdicts" % cid)
                continue
            want = pair_result(verdicts[0]["verdict"], verdicts[1]["verdict"], share)
        elif coverage == "single-checker":
            verdicts = r["verdicts"]
            if len(verdicts) != 1 or verdicts[0]["verdict"] not in ("passed", "failed"):
                problems.append("%s: single-checker row has invalid verdicts" % cid)
                continue
            want = {"status": "single-checker", "agree": None, "counted_as_agreement": False,
                    "counted_as_independent": False, "ok": verdicts[0]["verdict"] == "passed"}
        elif coverage == "none":
            if r.get("verdicts") != []:
                problems.append("%s: commentary-only row has verdicts" % cid)
            want = {"status": "commentary-only", "agree": None, "counted_as_agreement": False,
                    "counted_as_independent": False, "ok": True}
        else:
            problems.append("%s: unknown coverage" % cid)
            continue
        for key, value in want.items():
            if key not in r or canonical(r[key]) != canonical(value):
                problems.append("%s: recorded %s differs from recomputed label" % (cid, key))
        if expected_analysis is not None and coverage == "two-checkers":
            if canonical(r.get("analysis")) != canonical(expected_analysis.get(cid)):
                problems.append("%s: recorded analysis differs from the traced execution" % cid)
    if expected_rows is not None and not problems:
        if canonical(rows) != canonical(expected_rows):
            for actual, expected in zip(rows, expected_rows):
                if canonical(actual) != canonical(expected):
                    problems.append("%s: recorded row differs from the traced execution" % expected["claim_id"])
            if not problems:
                problems.append("recorded rows differ from the traced execution")
    if canonical(rec.get("counts")) != canonical(record_counts(rows)):
        problems.append("recorded counts differ from recorded rows")
    return problems


def observed_rows(repo: Path, observed: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    separate = observed["separate"]
    for c in observed["claims"]:
        cid = c["claim_id"]
        if c["kind"] == "commentary-only":
            out.append({"claim_id": cid, "coverage": "none", "status": "commentary-only",
                        "verdicts": [], "agree": None, "counted_as_agreement": False,
                        "counted_as_independent": False, "ok": True})
            continue
        verdict, trace, extra = observed["primary"][cid]
        entries = list(dict.fromkeys("pack_side/" + step["args"][0] for step in c["steps"]))
        row: dict[str, Any] = {"claim_id": cid,
                               "verdicts": [{"checker": entries, "verdict": verdict}]}
        if cid not in separate:
            row.update({"coverage": "single-checker", "status": "single-checker", "agree": None,
                        "counted_as_agreement": False, "counted_as_independent": False,
                        "ok": verdict == "passed"})
        else:
            section = separate[cid]
            second_verdicts, second_trace = observed["second"][section]
            first = describe_checker(repo, entries, trace, extra)
            second = describe_checker(repo, [SECOND], second_trace)
            share = sharing(repo, first, second)
            row["verdicts"].append({"checker": [SECOND], "verdict": second_verdicts[cid]})
            row.update({"coverage": "two-checkers", "second_checker_section": section,
                        "sharing": share, "analysis": {"first": first, "second": second}})
            row.update(pair_result(verdict, second_verdicts[cid], share))
        out.append(row)
    return out


def verify_labels(repo: Path, rec: Any, expected: list[dict[str, Any]]) -> list[str]:
    analysis = {r["claim_id"]: r["analysis"] for r in expected if r["coverage"] == "two-checkers"}
    return check_labels(repo, rec, analysis, expected)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record agreement between checkers of the same audit row.")
    parser.add_argument("--json", action="store_true", help="emit the deterministic JSON record")
    parser.add_argument("--verify", action="store_true",
                        help="exit 1 unless every recorded checker passed and every pair agrees")
    parser.add_argument("--record", help="compare a saved JSON record with the recomputed record")
    parser.add_argument("--control-row", action="store_true",
                        help="run only C01 and C02 for the negative-control record; not the full record")
    args = parser.parse_args(argv)
    try:
        if os.environ.get(ACTIVE_ENV) == "1" and not args.control_row:
            raise RecordError("recursive full agreement run is not started")
        saved = None
        if args.record is not None:
            try:
                saved = json.loads(Path(args.record).read_text(encoding="utf-8"),
                                   object_pairs_hook=_unique_object)
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                raise RecordError("saved record is missing or malformed") from exc
        observed: dict[str, Any] = {}
        rec = build_record(nested_control=args.control_row, observed=observed)
        problems = []
        if args.verify or args.record is not None:
            repo = HERE.parent.resolve()
            expected = observed_rows(repo, observed)
            problems.extend(verify_labels(repo, rec, expected))
            if args.record is not None:
                problems.extend("saved record: " + x for x in verify_labels(repo, saved, expected))
        if not rec["ok"]:
            problems.extend("%s: %s" % (r["claim_id"], r["status"]) for r in rec["rows"] if not r["ok"])
        if args.record is not None and canonical(saved) != canonical(rec):
            problems.append("saved record differs from the recomputed record")
        if (args.verify or args.record is not None) and problems:
            raise RecordError("verification failed: " + "; ".join(problems))
        if args.json:
            sys.stdout.write(json.dumps(rec, indent=2, sort_keys=True) + "\n")
        else:
            if args.control_row:
                sys.stdout.write("control rows C01 and C02 only; not the full agreement record\n")
            sys.stdout.write(format_record(rec))
            if args.verify or args.record is not None:
                sys.stdout.write("verify: ok\n")
        return 1 if problems else 0
    except (RecordError, OSError, UnicodeDecodeError, SyntaxError, ValueError, TypeError,
            KeyError, AttributeError, IndexError) as exc:
        text = str(exc).replace(str(HERE.parent), "<repo>")
        print("dual_checker_agreement: %s. No partial record." % text, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
