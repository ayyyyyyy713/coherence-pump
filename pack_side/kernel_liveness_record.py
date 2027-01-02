#!/usr/bin/env python3
"""Kernel switch liveness record for the published kernel coherence_pump.py.

Pack-side only. The kernel is imported and executed read-only; its file is
never edited. Constants are set on the imported module object in memory for
one run and restored right after; the frozen file on disk is unchanged.

Modes:
  --write      run the kernel (needs numpy and scipy) and write the record
  --recompute  run the kernel again and compare with the stored record
  --verify     stdlib only: check the stored record against the kernel source
               and its own declared classification rule; fails closed
  --spot-rerun run the kernel again (needs numpy and scipy) for the spot set
               (one cell per start and non-empty class, by a declared rule,
               plus the earlier spot cells) and compare the fresh changes with
               the stored deltas
               within the stored floor of each start and observable; exits 2,
               which is not a pass, when numpy or scipy is missing

The noise floor of each published starting state is measured, not assumed:
it is the largest change of each observable across a declared tolerance
ladder. A switch whose off-versus-on change is at or below that floor is
indistinguishable from noise and is never promoted to WEAK or LIVE.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
KERNEL = REPO / "coherence_pump.py"
RECORD = HERE / "kernel_liveness_record.json"
FORMAT = "pack-side.kernel-liveness-record.v0"

STARTS = ("cold", "colder", "hot")
# Floor probes: (method, rtol, atol); None means the kernel's own RTOL / ATOL.
FLOOR_PROBES = (
    ("RK45", 2e-5, 2e-6), ("RK45", 5e-6, 5e-7), ("RK45", 1e-6, 1e-7), ("RK45", 1e-7, 1e-8), ("RK45", 1e-8, 1e-10),
    ("DOP853", None, None), ("Radau", None, None), ("LSODA", None, None),
)
MARGIN = 10.0
OBSERVABLES = ("node_E", "mean_E", "ema", "load_E", "contain_E", "gate_frac_on")
CLASSES = ("zero", "noise", "WEAK", "LIVE")
STRUCTURAL = "structural-zero"

# Declared before any run: name -> (what changes, how).
SWITCHES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("holonomy", "KAPPA_H set to 0", {"consts": {"KAPPA_H": 0.0}}),
    ("clock_coupling", "KAPPA_TH set to 0", {"consts": {"KAPPA_TH": 0.0}}),
    ("ness", "KAPPA_N and GAMMA_N set to 0", {"consts": {"KAPPA_N": 0.0, "GAMMA_N": 0.0}}),
    ("ness_nonlinear", "GAMMA_N set to 0", {"consts": {"GAMMA_N": 0.0}}),
    ("seed", "KAPPA_S set to 0", {"consts": {"KAPPA_S": 0.0}}),
    ("load", "KAPPA_L set to 0", {"consts": {"KAPPA_L": 0.0}}),
    ("theta_fast_shift", "theta[0] start shifted by +0.5", {"shift": (0, 0.5)}),
    ("theta_mid_shift", "theta[1] start shifted by +0.5", {"shift": (1, 0.5)}),
    ("theta_slow_shift", "theta[2] start shifted by +2.0", {"shift": (2, 2.0)}),
    ("gate_close_branch", "GATE_OFF set to -inf (close branch removed)", {"consts": {"GATE_OFF": -math.inf}}),
    ("gate_held_open", "gate replaced by a gate held open", {"gate": 1.0}),
    ("gate_held_closed", "gate replaced by a gate held closed", {"gate": 0.0}),
    ("thesis_deferred", "DEFERRED (energy sheet only) instead of LIVE", {"deferred": True}),
)

# Auxiliary pair: holonomy off versus on with the nonlinear ness term off and
# no load or seed mask. Under that base, d mean(E)/dt = KAPPA_N (E_STAR - mean(E))
# does not read holonomy at all, so holonomy cannot move mean(E) by any route.
AUX_NAME = "holonomy_linear_uniform"
AUX_DESC = "KAPPA_H set to 0, on a base with GAMMA_N 0 and empty load and seed masks"

UNCOVERED_STAGES = (
    "kernel_runs_not_repeated_by_verify: --verify reads the stored deltas; repeating the runs needs numpy and scipy (--recompute)",
    "float_reproducibility_across_builds: values are recorded with the numpy and scipy versions named in the record; other builds may differ in late digits",
    "integrator_gate_timing: the gate the integrator uses can switch at trial steps; gate_frac_on is the time-ordered replay readout; gate timing is left to a separate record",
    "floor_probe_coverage: the floor is the spread over the declared tolerance ladder and three other methods only; a structural zero can still measure above it",
    "published_starts_only: cold, colder and hot from the kernel's own start functions; other starts are not tried",
    "default_graph_only: the default cycle graph; --graph stays UNREPLAYED",
    "switch_magnitudes: each switch is set to zero or shifted once; no sweep",
    "receipt_keys: no receipt key is added or read beyond mbcad.receipt.v0 readouts",
)


class RecordError(Exception):
    pass


def rnd(x: float) -> float:
    return float("%.6e" % float(x))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def classify(delta: float, floor: float, live_weak: float, margin: float = MARGIN) -> str:
    if not isinstance(delta, float) or not isinstance(floor, float) or math.isnan(delta) or math.isnan(floor):
        raise RecordError("delta and floor must be finite floats")
    if delta < 0 or floor < 0:
        raise RecordError("delta and floor must be non-negative")
    if delta == 0.0:
        return "zero"
    if delta <= floor:
        return "noise"
    if delta <= max(live_weak, margin * floor):
        return "WEAK"
    return "LIVE"


# ---------------------------------------------------------------- kernel source (stdlib)

def kernel_constants(src: str) -> dict[str, float]:
    out: dict[str, float] = {}
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                v = ast.literal_eval(node.value)
            except Exception:
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[node.targets[0].id] = float(v)
    return out


def _func(tree: ast.Module, name: str, cls: str | None = None) -> ast.FunctionDef:
    body = tree.body
    if cls is not None:
        found = [n for n in body if isinstance(n, ast.ClassDef) and n.name == cls]
        if len(found) != 1:
            raise RecordError("kernel class %s not found" % cls)
        body = found[0].body
    fns = [n for n in body if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(fns) != 1:
        raise RecordError("kernel function %s not found" % name)
    return fns[0]


def _reads_theta(n: ast.AST) -> bool:
    """True if n is theta itself or a conversion call wrapping theta (np.asarray(theta, ...))."""
    if isinstance(n, ast.Name):
        return n.id == "theta"
    if isinstance(n, ast.Call) and n.args:
        return _reads_theta(n.args[0])
    return False


def _state_deps(expr: ast.AST, env: dict[str, set[str]], targets: dict[str, set[str]] | None = None) -> set[str]:
    """State symbols an expression reads: E, theta[k], gate."""
    deps: set[str] = set()
    targets = targets or {}

    def visit(n: ast.AST) -> None:
        if isinstance(n, ast.Subscript):
            sl = n.slice
            const = isinstance(sl, ast.Constant) and isinstance(sl.value, int)
            if _reads_theta(n.value):
                if const:
                    deps.add("theta[%d]" % sl.value)
                else:
                    deps.update({"theta[0]", "theta[1]", "theta[2]"})
                return
            if const and isinstance(n.value, ast.Name) and "%s[%d]" % (n.value.id, sl.value) in targets:
                deps.update(targets["%s[%d]" % (n.value.id, sl.value)])
                return
        if isinstance(n, ast.Name):
            if n.id == "theta":
                deps.update({"theta[0]", "theta[1]", "theta[2]"})
            elif n.id in env:
                deps.update(env[n.id])
            return
        for c in ast.iter_child_nodes(n):
            visit(c)

    visit(expr)
    return deps


def _param_env(fn: ast.FunctionDef) -> dict[str, set[str]]:
    env: dict[str, set[str]] = {}
    for a in fn.args.args:
        if a.arg == "E":
            env["E"] = {"E"}
        elif a.arg in ("gate", "g"):
            env[a.arg] = {"gate"}
    return env


def _walk_assign(fn: ast.FunctionDef, env: dict[str, set[str]]) -> tuple[dict[str, set[str]], set[str]]:
    """Return per-target deps for subscript targets like dth[k] and the deps of returned values."""
    targets: dict[str, set[str]] = {}
    returned: set[str] = set()
    for st in fn.body:
        _walk_stmt(st, env, targets, returned)
    return targets, returned


def _walk_stmt(st: ast.stmt, env: dict[str, set[str]], targets: dict[str, set[str]], returned: set[str]) -> None:
    if isinstance(st, ast.Assign) and len(st.targets) == 1:
        t = st.targets[0]
        if isinstance(t, ast.Name):
            v = st.value
            # element-wise np.array([...]) literal keeps per-element deps
            if isinstance(v, ast.Call) and v.args and isinstance(v.args[0], (ast.List, ast.Tuple)):
                for k, el in enumerate(v.args[0].elts):
                    targets["%s[%d]" % (t.id, k)] = _state_deps(el, env, targets)
            if t.id == "theta" and _reads_theta(v):
                return
            env[t.id] = _state_deps(v, env, targets)
        elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and isinstance(t.slice, ast.Constant):
            key = "%s[%d]" % (t.value.id, t.slice.value)
            targets[key] = set(targets.get(key, set())) | _state_deps(st.value, env, targets)
            env[t.value.id] = set(env.get(t.value.id, set())) | targets[key]
    elif isinstance(st, ast.Return) and st.value is not None:
        returned.update(_state_deps(st.value, env, targets))
    elif isinstance(st, ast.If):
        for s in st.body + st.orelse:
            _walk_stmt(s, env, targets, returned)


def read_drive_map(src: str) -> dict[str, Any]:
    tree = ast.parse(src)
    rows: list[dict[str, Any]] = []

    def face(name: str, term: str) -> None:
        fn = _func(tree, name)
        env = _param_env(fn)
        _, ret = _walk_assign(fn, env)
        rows.append({"term": term, "function": name, "reads": sorted(ret), "drives": ["E"]})

    face("face_ness", "ness")
    face("face_seed", "seed")
    face("face_load", "load")
    face("face_holonomy", "holonomy")
    # dE_dt multiplies the holonomy face by the gate value
    de = _func(tree, "dE_dt")
    gated = False
    for n in ast.walk(de):
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mult):
            names = {x.id for x in ast.walk(n) if isinstance(x, ast.Name)}
            subs = [x for x in ast.walk(n) if isinstance(x, ast.Constant) and x.value == "holonomy"]
            if "g" in names and subs:
                gated = True
    for r in rows:
        if r["term"] == "holonomy" and gated:
            r["reads"] = sorted(set(r["reads"]) | {"gate"})
    dth = _func(tree, "dtheta_dt")
    targets, _ = _walk_assign(dth, _param_env(dth))
    for k in range(3):
        key = "dth[%d]" % k
        if key not in targets:
            raise RecordError("dtheta_dt does not assign %s" % key)
        rows.append({"term": "clock_rate_%d" % k, "function": "dtheta_dt", "reads": sorted(targets[key]),
                     "drives": ["theta[%d]" % k]})
    gate = _func(tree, "__call__", cls="HysteresisGate")
    gate_reads: set[str] = set()
    mean_only = True
    for n in ast.walk(gate):
        if isinstance(n, ast.Name) and n.id == "E":
            gate_reads.add("E")
    calls = [n for n in ast.walk(gate) if isinstance(n, ast.Call)]
    e_uses = [n for n in ast.walk(gate) if isinstance(n, ast.Name) and n.id == "E" and isinstance(n.ctx, ast.Load)]
    mean_calls = [c for c in calls if isinstance(c.func, ast.Attribute) and c.func.attr == "mean"
                  and len(c.args) == 1 and isinstance(c.args[0], ast.Name) and c.args[0].id == "E"]
    if len(e_uses) != len(mean_calls):
        mean_only = False
    rows.append({"term": "gate", "function": "HysteresisGate.__call__",
                 "reads": ["mean(E)"] if mean_only and gate_reads else sorted(gate_reads),
                 "drives": ["gate"]})
    readers: dict[str, list[str]] = {}
    for r in rows:
        for s in r["reads"]:
            readers.setdefault(s, []).append(r["term"])
    return {"terms": rows, "readers": {k: sorted(v) for k, v in sorted(readers.items())}}


def default_cycle_column_sums(src: str) -> list[float]:
    """Column sums of K = (A - A^T)/2 for the kernel's default cycle, rebuilt in pure Python."""
    c = kernel_constants(src)
    n = int(c["N"])
    tree = ast.parse(src)
    fn = _func(tree, "default_graph")
    text = ast.get_source_segment(src, fn) or ""
    if "A[i, (i + 1) % N] = 1.0" not in text:
        raise RecordError("default_graph is not the directed cycle this record reads")
    kfn = ast.get_source_segment(src, _func(tree, "_K")) or ""
    if "0.5 * (A - A.T)" not in kfn:
        raise RecordError("_K is not the skew part this record reads")
    a = [[0.0] * n for _ in range(n)]
    for i in range(n):
        a[i][(i + 1) % n] = 1.0
    return [sum(0.5 * (a[i][j] - a[j][i]) for i in range(n)) for j in range(n)]


def structural_zeros(src: str, drive: dict[str, Any]) -> list[dict[str, Any]]:
    readers = drive["readers"]
    terms = {r["term"]: r for r in drive["terms"]}
    out: list[dict[str, Any]] = []
    slow_readers = readers.get("theta[2]", [])
    if slow_readers == ["clock_rate_2"]:
        out.append({
            "id": "Z1", "name": "theta_slow_dead_end",
            "statement": "theta[2] is read only by its own rate; no energy term and no other clock reads it",
            "reason": "read/drive map: readers of theta[2] = clock_rate_2 only",
            "covers": {"switch": "theta_slow_shift", "observables": list(OBSERVABLES)},
        })
    colsum = default_cycle_column_sums(src)
    if all(v == 0.0 for v in colsum) and "holonomy" in terms:
        out.append({
            "id": "Z2", "name": "holonomy_direct_mean_rate",
            "statement": "the holonomy term adds exactly 0 to d mean(E)/dt at every instant",
            "reason": "K = (A - A^T)/2 of the default cycle has column sums exactly 0 (%d/%d), so sum_i (K E)_i = 0" % (len(colsum), len(colsum)),
            "covers": {"quantity": "max_t |mean_i holonomy_i(t)|"},
        })
    if "gate" in terms["holonomy"]["reads"] and terms["gate"]["reads"] == ["mean(E)"]:
        out.append({
            "id": "Z3", "name": "gate_blind_to_holonomy_direct",
            "statement": "the gate reads only mean(E), and the holonomy term moves mean(E) by exactly 0 directly; while the gate is closed the holonomy term is multiplied by 0",
            "reason": "HysteresisGate.__call__ reads E only through np.mean(E); dE_dt multiplies holonomy by the gate value; Z2",
            "covers": {"quantity": "direct holonomy route into the gate"},
        })
    tree = ast.parse(src)
    ness = ast.get_source_segment(src, _func(tree, "face_ness")) or ""
    seed = ast.get_source_segment(src, _func(tree, "face_seed")) or ""
    load = ast.get_source_segment(src, _func(tree, "face_load")) or ""
    if any(x["id"] == "Z2" for x in out) and "KAPPA_N * (E_STAR - E) - GAMMA_N * (E - E.mean()) ** 2 * E" in ness \
            and "raw * (1.0 - load)" in ness and "_seed_mask(graph)" in seed and "_load_mask(graph)" in load:
        out.append({
            "id": "Z4", "name": "holonomy_mean_linear_uniform",
            "statement": "with GAMMA_N 0 and empty load and seed masks, d mean(E)/dt = KAPPA_N (E_STAR - mean(E)) + mean(holonomy) and mean(holonomy) = 0, so holonomy cannot move mean(E), ema or the gate by any route",
            "reason": "face_ness, face_seed and face_load source; Z2",
            "covers": {"switch": AUX_NAME, "observables": ["mean_E", "ema", "gate_frac_on"]},
        })
    return out


# ---------------------------------------------------------------- kernel runs (numpy and scipy)

def _load_kernel():
    sys.dont_write_bytecode = True
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    import coherence_pump as cp  # noqa: E402
    return cp


def _observe(cp: Any, res: dict[str, Any]) -> dict[str, Any]:
    import numpy as np
    sol_E = res["_E"]
    return {"E": sol_E, "mean_E": res["global_E"], "ema": res["ema"], "load_E": res["load_E"],
            "contain_E": res["contain_E"], "gate_frac_on": float(res["gate_frac_on"]),
            "upcross": [rnd(x) for x in np.asarray(res["gate_upcross_times"]).tolist()],
            "gate": res["gate_strength"], "hol_mean": res["holonomy_force"]}


def _run(cp: Any, start: str, consts: dict[str, float] | None = None, shift: tuple[int, float] | None = None,
         gate: float | None = None, deferred: bool = False, graph: Any = None) -> dict[str, Any]:
    import numpy as np
    consts = dict(consts or {})
    saved = {k: getattr(cp, k) for k in consts}
    saved_gate = cp.HysteresisGate
    saved_unpack = cp.unpack_sol
    captured: dict[str, Any] = {}

    def unpack(sol):
        out = saved_unpack(sol)
        captured["E"] = np.array(out[0], copy=True)
        return out

    class HeldGate:
        def __init__(self, start_open: bool = False) -> None:
            self.open = bool(gate)

        def __call__(self, E, theta, t, graph):
            return float(gate)

    try:
        for k, v in consts.items():
            setattr(cp, k, v)
        cp.unpack_sol = unpack
        if gate is not None:
            cp.HysteresisGate = HeldGate
        y0 = {"cold": cp.y0_cold, "colder": cp.y0_colder, "hot": cp.y0_hot}[start]()
        if shift is not None:
            y0[cp.N + shift[0]] += shift[1]
        if deferred:
            y0 = y0[: cp.N]
        res = cp.run(y0, graph=graph)
    finally:
        for k, v in saved.items():
            setattr(cp, k, v)
        cp.HysteresisGate = saved_gate
        cp.unpack_sol = saved_unpack
    res["_E"] = captured["E"]
    return _observe(cp, res)


def _deltas(a: dict[str, Any], b: dict[str, Any]) -> dict[str, float]:
    import numpy as np
    return {
        "node_E": rnd(np.max(np.abs(a["E"] - b["E"]))),
        "mean_E": rnd(np.max(np.abs(a["mean_E"] - b["mean_E"]))),
        "ema": rnd(np.max(np.abs(a["ema"] - b["ema"]))),
        "load_E": rnd(np.max(np.abs(a["load_E"] - b["load_E"]))),
        "contain_E": rnd(np.max(np.abs(a["contain_E"] - b["contain_E"]))),
        "gate_frac_on": rnd(abs(a["gate_frac_on"] - b["gate_frac_on"])),
    }


def _floor(cp: Any, start: str, base: dict[str, Any], **kw: Any) -> tuple[dict[str, float], list[dict[str, Any]]]:
    ladder = []
    floor = {o: 0.0 for o in OBSERVABLES}
    consts = dict(kw.pop("consts", {}) or {})
    for method, rtol, atol in FLOOR_PROBES:
        c = dict(consts)
        c.update({"METHOD": method, "RTOL": cp.RTOL if rtol is None else rtol, "ATOL": cp.ATOL if atol is None else atol})
        d = _deltas(base, _run(cp, start, consts=c, **kw))
        ladder.append({"method": method, "rtol": rtol, "atol": atol, "delta": d})
        for o in OBSERVABLES:
            floor[o] = max(floor[o], d[o])
    return floor, ladder


def build_record() -> dict[str, Any]:
    import numpy as np
    import scipy
    cp = _load_kernel()
    src = KERNEL.read_text(encoding="utf-8")
    consts = kernel_constants(src)
    drive = read_drive_map(src)
    zeros = structural_zeros(src, drive)
    live_weak = consts["LIVE_WEAK"]
    starts: dict[str, Any] = {}
    for start in STARTS:
        base = _run(cp, start)
        floor, ladder = _floor(cp, start, base)
        sw: dict[str, Any] = {}
        zcov = {z["covers"]["switch"]: z["covers"]["observables"] for z in zeros if "switch" in z["covers"]}
        for name, desc, how in SWITCHES:
            other = _run(cp, start, consts=how.get("consts"), shift=how.get("shift"), gate=how.get("gate"),
                         deferred=bool(how.get("deferred")))
            d = _deltas(base, other)
            mc = {o: classify(d[o], floor[o], live_weak) for o in OBSERVABLES}
            sw[name] = {"description": desc, "delta": d, "measured_class": mc,
                        "class": {o: (STRUCTURAL if o in zcov.get(name, []) else mc[o]) for o in OBSERVABLES},
                        "gate_frac_on_off": rnd(other["gate_frac_on"]), "upcross_off": other["upcross"]}
        g = cp.default_graph()
        g["load_mask"] = np.zeros(cp.N)
        g["seed_mask"] = np.zeros(cp.N)
        aux_consts = {"GAMMA_N": 0.0}
        aux_base = _run(cp, start, consts=aux_consts, graph=g)
        aux_floor, _ = _floor(cp, start, aux_base, consts=aux_consts, graph=g)
        aux_off = _run(cp, start, consts={"GAMMA_N": 0.0, "KAPPA_H": 0.0}, graph=g)
        ad = _deltas(aux_base, aux_off)
        amc = {o: classify(ad[o], aux_floor[o], live_weak) for o in OBSERVABLES}
        aux = {"description": AUX_DESC, "floor": aux_floor, "delta": ad, "measured_class": amc,
               "class": {o: (STRUCTURAL if o in zcov.get(AUX_NAME, []) else amc[o]) for o in OBSERVABLES}}
        gate_idx = [i for i, v in enumerate(base["gate"].tolist()) if v >= 0.5]
        post_min = rnd(float(np.min(base["mean_E"][gate_idx[0]:]))) if gate_idx else None
        starts[start] = {
            "base": {"gate_frac_on": rnd(base["gate_frac_on"]), "upcross": base["upcross"],
                     "gate_open_at_start": bool(base["gate"][0] >= 0.5),
                     "min_mean_E_after_first_open": post_min,
                     "holonomy_direct_mean_rate_max": rnd(np.max(np.abs(base["hol_mean"])))},
            "floor": floor, "ladder": ladder, "switches": sw, "aux": {AUX_NAME: aux},
        }
    colder_floor_ema = starts["colder"]["floor"]["ema"]
    colder_rk45_tight = [r["delta"]["ema"] for r in starts["colder"]["ladder"] if r["method"] == "RK45" and r["rtol"] == 1e-8][0]
    rec = {
        "format": FORMAT,
        "kernel": {"path": "coherence_pump.py", "sha256": sha256_file(KERNEL),
                   "RTOL": consts["RTOL"], "ATOL": consts["ATOL"], "LIVE_WEAK": live_weak,
                   "GATE_ON": consts["GATE_ON"], "GATE_OFF": consts["GATE_OFF"], "N": int(consts["N"])},
        "environment": {"python": "%d.%d" % sys.version_info[:2], "numpy": np.__version__, "scipy": scipy.__version__},
        "rule": {"starts": list(STARTS), "floor_probes": [list(x) for x in FLOOR_PROBES], "margin": MARGIN,
                 "observables": list(OBSERVABLES), "classes": list(CLASSES),
                 "statement": "floor = largest change of the observable across the floor probes; zero if delta is exactly 0; noise if delta <= floor; WEAK if floor < delta <= max(LIVE_WEAK, margin*floor); LIVE above; a cell covered by a structural zero is reported as structural-zero whatever it measures, and its measured class is kept beside it"},
        "switches": [{"name": n, "description": d} for n, d, _ in SWITCHES],
        "read_drive_map": drive,
        "structural_zeros": zeros,
        "starts": starts,
        "observation": {
            "statement": "the kernel's fixed RTOL sits below the measured floor; recorded as an observation only, the constants and gate semantics are owner calls",
            "kernel_RTOL": consts["RTOL"], "kernel_LIVE_WEAK": live_weak,
            "colder_floor_ema": colder_floor_ema,
            "colder_rk45_rtol_1e-8_ema": colder_rk45_tight,
            "kernel_RTOL_below_colder_floor": consts["RTOL"] < colder_floor_ema,
        },
        "uncovered_stages": list(UNCOVERED_STAGES),
        "rows_closed": 0, "bound": 100000,
    }
    rec["summary"] = summarize(rec)
    return rec


# ---------------------------------------------------------------- checking (stdlib)

def summarize(rec: dict[str, Any]) -> dict[str, Any]:
    counts = {c: 0 for c in CLASSES + (STRUCTURAL,)}
    above: list[str] = []
    for start, st in rec["starts"].items():
        rows = list(st["switches"].items()) + list(st["aux"].items())
        for name, s in rows:
            for o in OBSERVABLES:
                if name in st["switches"]:
                    counts[s["class"][o]] += 1
                if s["class"][o] == STRUCTURAL and s["measured_class"][o] not in ("zero", "noise"):
                    above.append("%s/%s/%s" % (start, name, o))
    return {"cells": sum(counts.values()), "classes": counts,
            "structural_zeros": [z["id"] for z in rec["structural_zeros"]],
            "structural_zero_cells_above_floor": above}


def canonical(rec: dict[str, Any]) -> str:
    return json.dumps(rec, indent=1, sort_keys=True, allow_nan=False) + "\n"


def check_record(rec: Any, src: str, kernel_sha: str) -> list[str]:
    p: list[str] = []
    if not isinstance(rec, dict) or rec.get("format") != FORMAT:
        return ["format is not %s" % FORMAT]
    k = rec.get("kernel") or {}
    if k.get("sha256") != kernel_sha:
        p.append("kernel sha256 differs from the record; the stored runs are stale")
    consts = kernel_constants(src)
    for key in ("RTOL", "ATOL", "LIVE_WEAK", "GATE_ON", "GATE_OFF"):
        if k.get(key) != consts.get(key):
            p.append("kernel constant %s differs from the record" % key)
    rule = rec.get("rule") or {}
    if rule.get("starts") != list(STARTS) or rule.get("floor_probes") != [list(x) for x in FLOOR_PROBES] \
            or rule.get("margin") != MARGIN or rule.get("observables") != list(OBSERVABLES):
        p.append("declared rule differs from this script")
    if [s.get("name") for s in rec.get("switches", [])] != [n for n, _, _ in SWITCHES]:
        p.append("declared switch list differs from this script")
    try:
        drive = read_drive_map(src)
        zeros = structural_zeros(src, drive)
    except RecordError as exc:
        return p + [str(exc)]
    if rec.get("read_drive_map") != drive:
        p.append("read/drive map differs from the kernel source")
    if rec.get("structural_zeros") != zeros:
        p.append("structural zeros differ from the kernel source")
    lw = consts.get("LIVE_WEAK", 1e-4)
    starts = rec.get("starts")
    if not isinstance(starts, dict) or sorted(starts) != sorted(STARTS):
        return p + ["starts differ from the declared starts"]
    zero_switches = {z["covers"]["switch"]: z["covers"]["observables"] for z in zeros if "switch" in z["covers"]}
    for start in STARTS:
        st = starts[start]
        floor = st.get("floor") or {}
        ladder = st.get("ladder") or []
        if [[r.get("method"), r.get("rtol"), r.get("atol")] for r in ladder] != [list(x) for x in FLOOR_PROBES]:
            p.append("%s: floor probes differ" % start)
        for o in OBSERVABLES:
            f = floor.get(o)
            if not isinstance(f, float) and f != 0:
                p.append("%s: floor %s missing" % (start, o))
                continue
            want = max([float(r["delta"][o]) for r in ladder] or [math.nan])
            if float(f) != want:
                p.append("%s: floor %s is not the ladder maximum" % (start, o))
        sw = st.get("switches") or {}
        if sorted(sw) != sorted(n for n, _, _ in SWITCHES):
            p.append("%s: switch rows differ" % start)
            continue
        rows = [(n, r, floor) for n, r in sw.items()]
        aux_rows = st.get("aux") or {}
        if list(aux_rows) != [AUX_NAME]:
            p.append("%s: auxiliary rows differ" % start)
        rows += [(n, r, r.get("floor") or {}) for n, r in aux_rows.items()]
        for name, row, fl in rows:
            for o in OBSERVABLES:
                try:
                    want = classify(float(row["delta"][o]), float(fl[o]), lw)
                    got_m = row["measured_class"][o]
                    got = row["class"][o]
                except (KeyError, TypeError, ValueError, RecordError) as exc:
                    p.append("%s/%s/%s: %s" % (start, name, o, exc))
                    continue
                if got_m != want:
                    p.append("%s/%s/%s: recorded measured class %s, rule gives %s" % (start, name, o, got_m, want))
                final = STRUCTURAL if o in zero_switches.get(name, []) else want
                if got != final:
                    p.append("%s/%s/%s: recorded class %s, rule gives %s" % (start, name, o, got, final))
        hm = st.get("base", {}).get("holonomy_direct_mean_rate_max")
        if not isinstance(hm, float) or hm > 1e-15:
            p.append("%s: holonomy direct mean rate is not zero to rounding" % start)
    obs = rec.get("observation") or {}
    cf = starts["colder"]["floor"]["ema"]
    tight = [r["delta"]["ema"] for r in starts["colder"].get("ladder", []) if r.get("method") == "RK45" and r.get("rtol") == 1e-8]
    if obs.get("colder_floor_ema") != cf or obs.get("kernel_RTOL") != consts.get("RTOL") \
            or [obs.get("colder_rk45_rtol_1e-8_ema")] != tight \
            or obs.get("kernel_RTOL_below_colder_floor") != (consts.get("RTOL", 0) < cf):
        p.append("observation differs from the record")
    if rec.get("rows_closed") != 0 or rec.get("bound") != 100000:
        p.append("rows_closed must be 0 and bound 100000")
    if rec.get("uncovered_stages") != list(UNCOVERED_STAGES):
        p.append("uncovered stages differ")
    try:
        if rec.get("summary") != summarize(rec):
            p.append("summary differs")
    except Exception as exc:  # malformed record
        p.append("summary cannot be recomputed: %s" % exc)
    return p


def report(rec: dict[str, Any]) -> list[str]:
    out = ["kernel liveness record (%s)" % FORMAT,
           "kernel: coherence_pump.py sha256 %s" % rec["kernel"]["sha256"][:12],
           "starts: %s" % ", ".join(STARTS)]
    for start in STARTS:
        st = rec["starts"][start]
        f = st["floor"]
        out.append("floor %s: node_E %.2e  mean_E %.2e  ema %.2e  replayed_gate_fraction %.2e" % (
            start, f["node_E"], f["mean_E"], f["ema"], f["gate_frac_on"]))
    for start in STARTS:
        for name, row in rec["starts"][start]["switches"].items():
            d = row["delta"]
            c = row["class"]
            out.append("%s %s: node_E %.2e %s  mean_E %.2e %s  replayed_gate_fraction %.2e %s" % (
                start, name, d["node_E"], c["node_E"], d["mean_E"], c["mean_E"], d["gate_frac_on"], c["gate_frac_on"]))
        aux = rec["starts"][start]["aux"][AUX_NAME]
        out.append("%s %s: node_E %.2e %s  mean_E %.2e %s (measured %s)" % (
            start, AUX_NAME, aux["delta"]["node_E"], aux["class"]["node_E"], aux["delta"]["mean_E"], aux["class"]["mean_E"],
            aux["measured_class"]["mean_E"]))
    s = rec["summary"]
    out.append("switch cells: %d  zero %d  noise %d  WEAK %d  LIVE %d  structural-zero %d" % (
        s["cells"], s["classes"]["zero"], s["classes"]["noise"], s["classes"]["WEAK"], s["classes"]["LIVE"],
        s["classes"][STRUCTURAL]))
    out.append("structural zeros: %s" % ", ".join(s["structural_zeros"]))
    out.append("structural-zero cells measuring above the floor: %d (never promoted)" % len(s["structural_zero_cells_above_floor"]))
    readers = rec["read_drive_map"]["readers"]
    out.append("readers of theta[2]: %s" % ", ".join(readers.get("theta[2]", [])))
    out.append("gate reads: %s" % ", ".join(t["reads"][0] for t in rec["read_drive_map"]["terms"] if t["term"] == "gate"))
    o = rec["observation"]
    out.append("kernel RTOL %.0e below measured colder floor (ema) %.2e: %s (observation only)" % (
        o["kernel_RTOL"], o["colder_floor_ema"], o["kernel_RTOL_below_colder_floor"]))
    out.append("colder ema change at RK45 rtol 1e-8: %.2e" % o["colder_rk45_rtol_1e-8_ema"])
    out.append("rows closed: 0  bound: 100000")
    out.append("uncovered stages (%d):" % len(UNCOVERED_STAGES))
    for u in UNCOVERED_STAGES:
        out.append("  - " + u.split(":")[0])
    return out


def load_record(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecordError("record cannot be read: %s" % exc)


# ---------------------------------------------------------------- spot rerun (numpy and scipy)

# Spot set, fixed by a declared rule. For each start and each class that is
# not empty from that start, taken in SPOT_CLASS_ORDER, the spot cell is the
# first cell of that class in canonical order: switches in declared order, then
# observables in declared order. Only the 13 switch cells are in the rule; the
# auxiliary pair is not. The earlier spot cells (the holonomy cells from every
# start, theta[2] shift from cold and clock coupling from cold) are kept. The
# switch of every spot cell is rerun and all of its observables are compared.
SPOT_CLASS_ORDER = ("LIVE", "WEAK", "noise", "zero", STRUCTURAL)
SPOT_CLASS_CELLS = (
    ("cold", "LIVE", "holonomy", "node_E"),
    ("cold", "zero", "holonomy", "gate_frac_on"),
    ("cold", STRUCTURAL, "theta_slow_shift", "node_E"),
    ("colder", "LIVE", "ness", "mean_E"),
    ("colder", "WEAK", "holonomy", "node_E"),
    ("colder", "noise", "theta_mid_shift", "node_E"),
    ("colder", "zero", "holonomy", "gate_frac_on"),
    ("colder", STRUCTURAL, "theta_slow_shift", "node_E"),
    ("hot", "LIVE", "holonomy", "node_E"),
    ("hot", "zero", "holonomy", "gate_frac_on"),
    ("hot", STRUCTURAL, "theta_slow_shift", "node_E"),
)
SPOT_KEPT = (("cold", "holonomy"), ("colder", "holonomy"), ("hot", "holonomy"),
             ("cold", "theta_slow_shift"), ("cold", "clock_coupling"))


def spot_class_cells(rec: dict[str, Any]) -> tuple[tuple[str, str, str, str], ...]:
    """Apply the declared spot rule to a record: one cell per start and non-empty class."""
    out = []
    for start in STARTS:
        sw = rec["starts"][start]["switches"]
        for cls in SPOT_CLASS_ORDER:
            hit = next(((name, o) for name, _, _ in SWITCHES for o in OBSERVABLES
                        if sw[name]["class"][o] == cls), None)
            if hit is not None:
                out.append((start, cls, hit[0], hit[1]))
    return tuple(out)


def spot_switch_cells(class_cells: tuple[tuple[str, str, str, str], ...] = SPOT_CLASS_CELLS,
                      kept: tuple[tuple[str, str], ...] = SPOT_KEPT) -> tuple[tuple[str, str], ...]:
    """The (start, switch) runs that cover the spot cells and the kept cells, in canonical order."""
    want = {(s, n) for s, _, n, _ in class_cells} | set(kept)
    return tuple((s, n) for s in STARTS for n, _, _ in SWITCHES if (s, n) in want)


SPOT_CELLS = spot_switch_cells()


def spot_rerun(rec: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Rerun the spot cells on the kernel and compare with the stored deltas."""
    cp = _load_kernel()
    how = {n: h for n, _, h in SWITCHES}
    problems: list[str] = []
    lines: list[str] = []
    bases: dict[str, dict[str, Any]] = {}
    for start, name in SPOT_CELLS:
        if start not in bases:
            bases[start] = _run(cp, start)
        h = how[name]
        other = _run(cp, start, consts=h.get("consts"), shift=h.get("shift"), gate=h.get("gate"),
                     deferred=bool(h.get("deferred")))
        fresh = _deltas(bases[start], other)
        stored = rec["starts"][start]["switches"][name]["delta"]
        floor = rec["starts"][start]["floor"]
        worst = 0.0
        for o in OBSERVABLES:
            gap = abs(float(fresh[o]) - float(stored[o]))
            if gap > float(floor[o]):
                problems.append("%s %s %s: stored %.6e, rerun %.6e, gap %.3e above floor %.3e" % (
                    start, name, o, float(stored[o]), float(fresh[o]), gap, float(floor[o])))
            if floor[o] > 0:
                worst = max(worst, gap / float(floor[o]))
            elif gap > 0:
                worst = float("inf")
        lines.append("spot %s %s: stored node_E %.2e  rerun node_E %.2e  largest gap/floor %.2e" % (
            start, name, float(stored["node_E"]), float(fresh["node_E"]), worst))
    for start, cls, name, o in SPOT_CLASS_CELLS:
        lines.append("spot class %s %s: %s %s" % (start, cls, name, o))
    return problems, lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--write", action="store_true")
    g.add_argument("--recompute", action="store_true")
    g.add_argument("--verify", action="store_true")
    g.add_argument("--spot-rerun", action="store_true")
    ap.add_argument("--record", type=Path, default=RECORD)
    args = ap.parse_args(argv)
    if args.write:
        rec = build_record()
        args.record.write_text(canonical(rec), encoding="utf-8")
        print("\n".join(report(rec)))
        print("written: %s" % args.record.name)
        return 0
    try:
        rec = load_record(args.record)
        src = KERNEL.read_text(encoding="utf-8")
    except (RecordError, OSError) as exc:
        print("verify: FAILED - %s" % exc)
        return 1
    problems = check_record(rec, src, sha256_file(KERNEL))
    if problems:
        for x in problems[:40]:
            print("problem: " + x)
        print("verify: FAILED")
        return 1
    if args.spot_rerun:
        try:
            import numpy  # noqa: F401
            import scipy  # noqa: F401
        except ImportError as exc:
            print("spot rerun: unavailable (%s); not a pass" % exc)
            return 2
        try:
            problems, lines = spot_rerun(rec)
        except ImportError as exc:
            print("spot rerun: unavailable (%s); not a pass" % exc)
            return 2
        except Exception as exc:  # a rerun that cannot complete is not a pass
            print("spot rerun: FAILED - %s" % exc)
            return 1
        print("\n".join(lines))
        if problems:
            for x in problems:
                print("problem: " + x)
            print("spot rerun: FAILED - stored deltas differ from the kernel rerun beyond the floor")
            return 1
        print("spot rerun: %d switch runs cover %d class cells; all rerun on the kernel and within the floor of the stored deltas" % (
            len(SPOT_CELLS), len(SPOT_CLASS_CELLS)))
        print("spot rerun: ok")
        return 0
    if args.recompute:
        try:
            fresh = build_record()
        except ImportError as exc:
            print("recompute: unavailable (%s); not a pass" % exc)
            return 2
        a = dict(rec); b = dict(fresh)
        a.pop("environment", None); b.pop("environment", None)
        if canonical(a) != canonical(b):
            print("recompute: FAILED - fresh runs differ from the stored record")
            return 1
        print("recompute: identical to the stored record")
    print("\n".join(report(rec)))
    print("verify: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
