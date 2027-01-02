#!/usr/bin/env python3
"""Gate timing record for the published kernel coherence_pump.py.

Pack-side only. The kernel is imported and executed read-only; its file is
never edited. For one run at a time the solver method and tolerances are set
on the imported module object in memory and restored right after; the gate
class and the solver entry point are wrapped for readout only (the wrap calls
the kernel's own objects and records what they did). No second kernel: the
event replay calls the kernel's own combined_dynamics and face_fn.

Modes:
  --write      run the kernel (needs numpy and scipy) and write the record
  --recompute  run the kernel again and compare with the stored record
  --verify     stdlib only: check the stored record against the kernel source,
               the stored kernel liveness record and its own declared rule;
               fails closed
  --spot-rerun run the kernel again (needs numpy and scipy) for the spot set:
               the colder gate timing, the colder divergence cell, the first
               colder ladder-probe row and the cold divergence cell, compared
               with the stored values within the stored floors; exits 2, which
               is not a pass, when numpy or scipy is missing

Gap: the earliest time at which the integrator evaluates the right-hand side
with the gate open, minus the time at which the accepted-step trajectory's
mean(E) first crosses GATE_ON (the kernel's own upcross event, located on its
dense step interpolant). A kernel that switches the gate only at located
crossings has a gap within the time floor; measure_gap() takes a kernel module
and returns the gap, so the same check can serve a rewritten kernel.
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
KERNEL = REPO / "coherence_pump.py"
RECORD = HERE / "gate_timing_record.json"
LIVENESS = HERE / "kernel_liveness_record.json"
FORMAT = "pack-side.gate-timing-record.v0"
LIVENESS_FORMAT = "pack-side.kernel-liveness-record.v0"

sys.path.insert(0, str(HERE))
import kernel_liveness_record as klr  # noqa: E402

STARTS = ("cold", "colder", "hot")
FLOOR_PROBES = klr.FLOOR_PROBES
OBSERVABLES = ("conv", "pol")

UNCOVERED_STAGES = (
    "kernel_runs_not_repeated_by_verify: --verify reads the stored times and divergences; repeating the runs needs numpy and scipy (--recompute)",
    "float_reproducibility_across_builds: values are recorded with the numpy and scipy versions named in the record; other builds may differ in late digits",
    "rejected_steps_inferred: a step is read as rejected when a later right-hand-side call has an earlier time; the solver's own accepted-step list is not read",
    "crossing_location: the crossing is the kernel's own non-terminal upcross event on its dense step interpolant; the grid interpolation is a coarse cross-check only",
    "event_replay_reference: the event replay calls the kernel's combined_dynamics and face_fn with the gate held between located crossings; it is a reference readout, not a second kernel",
    "floor_probe_coverage: the floors are the spread over the declared tolerance ladder and three other methods only",
    "published_starts_only: cold, colder and hot from the kernel's own start functions; other starts are not tried",
    "default_graph_only: the default cycle graph; --graph stays UNREPLAYED",
    "receipt_keys: conv and pol are pack-side readouts, not receipt keys; no receipt key is added or read beyond mbcad.receipt.v0 readouts",
)


class RecordError(Exception):
    pass


rnd = klr.rnd
sha256_file = klr.sha256_file


def rnd_or_none(x: Any) -> float | None:
    return None if x is None else rnd(x)


def gap_of(open_t: float | None, cross_t: float | None) -> float | None:
    if open_t is None or cross_t is None:
        return None
    return rnd(float(open_t) - float(cross_t))


# ---------------------------------------------------------------- kernel source (stdlib)

def _names(n: ast.AST) -> set[str]:
    return {x.id for x in ast.walk(n) if isinstance(x, ast.Name)}


def read_gate_state(src: str) -> dict[str, Any]:
    """Where the gate state lives, read from the kernel source with ast."""
    tree = ast.parse(src)
    call = klr._func(tree, "__call__", cls="HysteresisGate")
    init = klr._func(tree, "__init__", cls="HysteresisGate")

    def self_attr_stores(fn: ast.FunctionDef) -> list[str]:
        out = []
        for n in ast.walk(fn):
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and isinstance(n.value, ast.Name) \
                    and n.value.id == "self":
                out.append(n.attr)
        return sorted(set(out))

    call_stores = self_attr_stores(call)
    init_stores = self_attr_stores(init)
    levels = sorted({n.id for n in ast.walk(call) if isinstance(n, ast.Name) and n.id in ("GATE_ON", "GATE_OFF")})

    run = klr._func(tree, "run")
    gate_instances: list[str] = []
    for n in ast.walk(run):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) \
                and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) \
                and n.value.func.id == "HysteresisGate":
            gate_instances.append(n.targets[0].id)
    solve = [n for n in ast.walk(run) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "solve_ivp"]
    if len(solve) != 1:
        raise RecordError("run does not make exactly one solve_ivp call")
    kw = {k.arg: k.value for k in solve[0].keywords}
    fun = kw.get("fun")
    rhs_lambda = isinstance(fun, ast.Lambda)
    rhs_reads = sorted(_names(fun) & set(gate_instances)) if fun is not None else []
    dense = kw.get("dense_output")
    dense_output = dense.value if isinstance(dense, ast.Constant) else None
    events = kw.get("events")
    event_name = events.id if isinstance(events, ast.Name) else None
    terminal = direction = None
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Attribute) \
                and isinstance(n.targets[0].value, ast.Name) and n.targets[0].value.id == event_name:
            try:
                v = ast.literal_eval(n.value)
            except Exception:
                continue
            if n.targets[0].attr == "terminal":
                terminal = v
            elif n.targets[0].attr == "direction":
                direction = float(v)
    pack_gate = None
    for n in ast.walk(run):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "pack" and len(n.args) >= 3 \
                and isinstance(n.args[2], ast.Name):
            pack_gate = n.args[2].id
    sl = klr._func(tree, "slice_y")
    sizes = []
    for n in ast.walk(sl):
        if isinstance(n, ast.Compare) and isinstance(n.left, ast.Attribute) and n.left.attr == "size" \
                and len(n.comparators) == 1:
            sizes.append(ast.get_source_segment(src, n.comparators[0]))
    keys = set()
    for n in ast.walk(sl):
        if isinstance(n, ast.Dict):
            keys |= {k.value for k in n.keys if isinstance(k, ast.Constant)}
    comb = klr._func(tree, "combined_dynamics")
    rhs_calls_gate = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "gate_fn"
                         for n in ast.walk(comb))
    pk = klr._func(tree, "pack")
    pack_assigns = sorted({t.id for n in ast.walk(pk) if isinstance(n, ast.Assign) for t in n.targets
                           if isinstance(t, ast.Name)} & {"conv", "pol"})
    receipt_reads: list[str] = []
    for fn_name in ("receipt", "detroit_receipt"):
        fn = klr._func(tree, fn_name)
        receipt_reads += [n.value for n in ast.walk(fn) if isinstance(n, ast.Constant) and n.value in ("conv", "pol")]
    return {
        "gate_class": "HysteresisGate",
        "state_attributes_set_in_init": init_stores,
        "state_attributes_set_in_call": call_stores,
        "call_reads_levels": levels,
        "run_gate_instances": gate_instances,
        "rhs_is_lambda_closure": rhs_lambda,
        "rhs_closure_reads": rhs_reads,
        "rhs_calls_gate": rhs_calls_gate,
        "state_vector_sizes": sizes,
        "state_vector_keys": sorted(keys),
        "event": {"name": event_name, "terminal": terminal, "direction": direction},
        "dense_output": dense_output,
        "pack_gate": pack_gate,
        "pack_computes": pack_assigns,
        "receipt_reads_conv_or_pol": sorted(set(receipt_reads)),
    }


def gate_state_statements(g: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if g["state_attributes_set_in_call"] == ["open"] and "gate" not in g["state_vector_keys"] \
            and g["state_vector_sizes"] == ["N", "N + 3"]:
        out.append({"id": "G1", "name": "gate_state_outside_state_vector",
                    "statement": "the gate state is the attribute open of a HysteresisGate instance; the solver state vector holds E and theta only (sizes N and N + 3)",
                    "reason": "HysteresisGate.__call__ assigns self.open; slice_y accepts sizes N and N + 3 and returns E, theta and thesis"})
    if g["rhs_is_lambda_closure"] and g["run_gate_instances"][:1] == g["rhs_closure_reads"] and g["rhs_calls_gate"]:
        out.append({"id": "G2", "name": "gate_state_in_rhs_closure",
                    "statement": "the solver's right-hand side is a lambda closure over the first gate instance of run; every right-hand-side call, trial and rejected stages included, calls the gate and can switch it",
                    "reason": "run passes fun=lambda t, y: combined_dynamics(t, y, graph, %s, face_fn); combined_dynamics calls gate_fn" % g["rhs_closure_reads"][0]})
    ev = g["event"]
    if ev["terminal"] is False and g["dense_output"] is False:
        out.append({"id": "G3", "name": "event_locates_but_does_not_switch",
                    "statement": "the upcross event is non-terminal: it locates the crossing on accepted steps but neither restarts the solve nor switches the gate",
                    "reason": "%s.terminal = False; solve_ivp is called with events=%s and dense_output=False" % (ev["name"], ev["name"])})
    if len(g["run_gate_instances"]) == 2 and g["pack_gate"] == g["run_gate_instances"][1]:
        out.append({"id": "G4", "name": "replay_gate_separate",
                    "statement": "pack() replays a second HysteresisGate instance in time order on the output grid; the replayed gate fraction reads that replay, not the integrator's gate",
                    "reason": "run creates %s and %s; pack receives %s" % (g["run_gate_instances"][0], g["run_gate_instances"][1], g["pack_gate"])})
    if g["pack_computes"] == ["conv", "pol"] and g["receipt_reads_conv_or_pol"] == []:
        out.append({"id": "G5", "name": "conv_pol_unreported",
                    "statement": "pack() computes conv and pol; receipt() and detroit_receipt() read neither",
                    "reason": "pack assigns conv and pol; no 'conv' or 'pol' key appears in receipt or detroit_receipt"})
    return out


# ---------------------------------------------------------------- kernel runs (numpy and scipy)

def _load_kernel():
    return klr._load_kernel()


def _instrumented(cp: Any, start: str, consts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the kernel once with readout-only wraps of HysteresisGate and solve_ivp."""
    import numpy as np
    consts = dict(consts or {})
    saved = {k: getattr(cp, k) for k in consts}
    saved_gate = cp.HysteresisGate
    saved_solve = cp.solve_ivp
    gates: list[Any] = []
    sols: list[Any] = []

    class ReadoutGate(saved_gate):
        def __init__(self, start_open: bool = False) -> None:
            super().__init__(start_open=start_open)
            self.calls: list[tuple[float, bool]] = []
            gates.append(self)

        def __call__(self, E, theta, t, graph):
            out = super().__call__(E, theta, t, graph)
            self.calls.append((float(t), bool(self.open)))
            return out

    def readout_solve(*a: Any, **k: Any) -> Any:
        sol = saved_solve(*a, **k)
        sols.append(sol)
        return sol

    try:
        for k, v in consts.items():
            setattr(cp, k, v)
        cp.HysteresisGate = ReadoutGate
        cp.solve_ivp = readout_solve
        y0 = {"cold": cp.y0_cold, "colder": cp.y0_colder, "hot": cp.y0_hot}[start]()
        res = cp.run(y0)
    finally:
        for k, v in saved.items():
            setattr(cp, k, v)
        cp.HysteresisGate = saved_gate
        cp.solve_ivp = saved_solve
    if not gates or not sols:
        raise RecordError("kernel run did not create a gate or call solve_ivp")
    integ = gates[0]
    replay = gates[1] if len(gates) > 1 else None
    ev = [float(x) for s in sols for x in (np.asarray(s.t_events[0]).tolist() if getattr(s, "t_events", None) else [])]
    return {"res": res, "E": np.array(np.asarray(sols[0].y)[: cp.N], copy=True), "t": np.asarray(sols[0].t),
            "integ": integ, "replay": replay, "events": sorted(ev),
            "open_at_start": bool(integ.calls[0][1]) if integ.calls else None}


def _gate_reading(calls: list[tuple[float, bool]], open_at_start: bool) -> dict[str, Any]:
    flips = []
    prev = open_at_start
    tmax = -math.inf
    for i, (t, o) in enumerate(calls):
        if o != prev:
            later = [c[0] for c in calls[i + 1:]]
            flips.append({"t": rnd(t), "to": "open" if o else "closed", "call": i + 1,
                          "later_call_at_earlier_time": bool(later and min(later) < t),
                          "largest_time_before": rnd(tmax) if tmax > -math.inf else None})
            prev = o
        tmax = max(tmax, t)
    open_ts = [t for t, o in calls if o]
    first_open = next((f for f in flips if f["to"] == "open"), None)
    return {"rhs_calls": len(calls), "open_flips": sum(f["to"] == "open" for f in flips),
            "close_flips": sum(f["to"] == "closed" for f in flips), "flips": flips[:8],
            "first_open_flip_t": first_open["t"] if first_open else None,
            "first_open_flip_on_rejected_step": first_open["later_call_at_earlier_time"] if first_open else None,
            "earliest_open_evaluation_t": rnd(min(open_ts)) if open_ts else None}


def _grid_crossing(t: Any, m: Any, level: float) -> float | None:
    for k in range(1, len(t)):
        if m[k - 1] < level <= m[k]:
            return float(t[k - 1] + (level - m[k - 1]) * (t[k] - t[k - 1]) / (m[k] - m[k - 1]))
    return None


def event_replay(cp: Any, start: str, method: str | None = None, rtol: float | None = None,
                 atol: float | None = None) -> dict[str, Any]:
    """Reference readout: the gate is held constant between crossings located by
    terminal solve_ivp events, and the solve restarts at each crossing. The
    right-hand side is the kernel's own combined_dynamics and face_fn."""
    import numpy as np
    from scipy.integrate import solve_ivp
    y0 = {"cold": cp.y0_cold, "colder": cp.y0_colder, "hot": cp.y0_hot}[start]()
    graph = cp.default_graph()
    n = cp.N
    g = 1.0 if float(np.mean(y0[:n])) >= cp.GATE_ON else 0.0
    grid = np.linspace(0.0, cp.T_END, cp.N_EVAL)
    t0, y = 0.0, np.array(y0, dtype=float)
    ts, ys, switches = [], [], []
    while True:
        held = g

        def up(t, yy):
            return float(np.mean(yy[:n]) - cp.GATE_ON)

        def down(t, yy):
            return float(np.mean(yy[:n]) - cp.GATE_OFF)

        up.terminal, up.direction = True, 1.0
        down.terminal, down.direction = True, -1.0
        te = grid[(grid >= t0) & (grid <= cp.T_END)]
        if ts and te.size and te[0] == t0:
            te = te[1:]
        sol = solve_ivp(lambda t, yy: cp.combined_dynamics(t, yy, graph, lambda *a: held, cp.face_fn),
                        (t0, cp.T_END), y, method=method or cp.METHOD, t_eval=te,
                        rtol=cp.RTOL if rtol is None else rtol, atol=cp.ATOL if atol is None else atol,
                        events=down if held else up)
        if not sol.success and sol.status != 1:
            raise RecordError("event replay failed: %s" % sol.message)
        ts.append(sol.t)
        ys.append(sol.y)
        if sol.status == 1:
            t0 = float(sol.t_events[0][0])
            y = np.array(sol.y_events[0][0], dtype=float)
            g = 1.0 - held
            switches.append({"t": rnd(t0), "to": "open" if g else "closed"})
            if len(switches) > 50:
                raise RecordError("event replay switches more than 50 times")
        else:
            break
    T = np.concatenate(ts)
    Y = np.concatenate(ys, axis=1)
    if T.size != grid.size or np.max(np.abs(T - grid)) > 0:
        raise RecordError("event replay grid differs from the kernel grid")
    return {"E": Y[:n], "switches": switches}


def _div(a: Any, b: Any) -> dict[str, float]:
    import numpy as np
    return {"node_E": rnd(np.max(np.abs(a - b))), "mean_E": rnd(np.max(np.abs(a.mean(axis=0) - b.mean(axis=0))))}


def _summ(x: Any) -> dict[str, float]:
    import numpy as np
    x = np.asarray(x, dtype=float)
    return {"initial": rnd(x[0]), "final": rnd(x[-1]), "min": rnd(np.min(x)), "max": rnd(np.max(x))}


def measure_start(cp: Any, start: str, consts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Gate timing of one kernel run: integrator gate, replayed gate, crossing and gap."""
    run = _instrumented(cp, start, consts)
    integ = _gate_reading(run["integ"].calls, run["open_at_start"])
    rep = _gate_reading(run["replay"].calls, run["open_at_start"]) if run["replay"] is not None else None
    event_t = rnd(run["events"][0]) if run["events"] else None
    res = run["res"]
    grid_t = _grid_crossing(res["t"], res["global_E"], cp.GATE_ON)
    return {"open_at_start": run["open_at_start"], "integrator": integ,
            "replayed_gate": {"first_open_t": rep["first_open_flip_t"] if rep else None,
                              "close_flips": rep["close_flips"] if rep else None},
            "crossing": {"event_t": event_t, "grid_t": rnd_or_none(grid_t)},
            "gap": gap_of(integ["earliest_open_evaluation_t"], event_t),
            "_run": run}


def measure_gap(kernel: Any, start: str = "colder") -> dict[str, Any]:
    """Acceptance check for this kernel or a rewritten one.

    Takes a kernel module that exposes run, y0_<start>, HysteresisGate (the
    first instance created by run is the integrator's gate), GATE_ON, N and a
    module-level solve_ivp with the upcross event first in its events. Returns
    the crossing time, the earliest open-gate evaluation and their gap. A
    kernel that switches the gate only at located crossings gives a gap within
    the stored time floor.
    """
    m = measure_start(kernel, start)
    cross = m["crossing"]["event_t"] if m["crossing"]["event_t"] is not None else m["crossing"]["grid_t"]
    if cross is None:
        raise RecordError("%s: mean(E) does not cross GATE_ON" % start)
    open_t = m["integrator"]["earliest_open_evaluation_t"]
    return {"start": start, "crossing_t": cross, "earliest_open_evaluation_t": open_t,
            "first_open_flip_t": m["integrator"]["first_open_flip_t"], "gap": gap_of(open_t, cross)}


def _probe_consts(cp: Any, method: str, rtol: float | None, atol: float | None) -> dict[str, Any]:
    return {"METHOD": method, "RTOL": cp.RTOL if rtol is None else rtol, "ATOL": cp.ATOL if atol is None else atol}


def build_start(cp: Any, start: str, liveness_floor: dict[str, float]) -> dict[str, Any]:
    base = measure_start(cp, start)
    run = base.pop("_run")
    rbase = event_replay(cp, start)
    div = _div(rbase["E"], run["E"])
    ladder = []
    for method, rtol, atol in FLOOR_PROBES:
        m = measure_start(cp, start, _probe_consts(cp, method, rtol, atol))
        pr = m.pop("_run")
        rp = event_replay(cp, start, method, rtol, atol)
        ladder.append({"method": method, "rtol": rtol, "atol": atol,
                       "event_t": m["crossing"]["event_t"],
                       "earliest_open_evaluation_t": m["integrator"]["earliest_open_evaluation_t"],
                       "first_open_flip_t": m["integrator"]["first_open_flip_t"],
                       "integrator_close_flips": m["integrator"]["close_flips"],
                       "gap": m["gap"],
                       "replay_switches": [s["t"] for s in rp["switches"]],
                       "replay_delta": _div(rp["E"], rbase["E"]),
                       "kernel_vs_replay": _div(pr["E"], rbase["E"])})
    res = run["res"]
    import numpy as np
    gate_idx = [i for i, v in enumerate(np.asarray(res["gate_strength"]).tolist()) if v >= 0.5]
    floors = derive_floors(base["crossing"]["event_t"], ladder, liveness_floor)
    block = {
        "y0_mean": rnd(res["y0_mean"]),
        "open_at_start": base["open_at_start"],
        "integrator": base["integrator"],
        "replayed_gate": base["replayed_gate"],
        "crossing": base["crossing"],
        "gap": base["gap"],
        "event_replay": {"switches": rbase["switches"]},
        "divergence": div,
        "floors": floors,
        "close_branch": {"GATE_OFF": float(cp.GATE_OFF),
                         "integrator_close_flips": base["integrator"]["close_flips"],
                         "replayed_gate_close_flips": base["replayed_gate"]["close_flips"],
                         "event_replay_close_switches": sum(s["to"] == "closed" for s in rbase["switches"]),
                         "min_mean_E_after_first_open": rnd(float(np.min(res["global_E"][gate_idx[0]:]))) if gate_idx else None},
        "readouts": {"conv": _summ(res["conv"]), "pol": _summ(res["pol"])},
        "ladder": ladder,
    }
    block["flags"] = derive_flags(block)
    return block


def derive_floors(event_t: float | None, ladder: list[dict[str, Any]], liveness_floor: dict[str, float]) -> dict[str, Any]:
    times = [r["event_t"] for r in ladder]
    if event_t is None:
        if any(t is not None for t in times):
            raise RecordError("a probe crosses where the kernel run does not")
        tf = None
    else:
        if any(t is None for t in times):
            raise RecordError("a probe does not cross where the kernel run does")
        tf = rnd(max(abs(float(t) - float(event_t)) for t in times))
    return {"time": tf,
            "replay_node_E": max(float(r["replay_delta"]["node_E"]) for r in ladder),
            "replay_mean_E": max(float(r["replay_delta"]["mean_E"]) for r in ladder),
            "liveness_node_E": float(liveness_floor["node_E"]),
            "liveness_mean_E": float(liveness_floor["mean_E"])}


def derive_flags(b: dict[str, Any]) -> dict[str, Any]:
    f = b["floors"]
    d = b["divergence"]
    cb = b["close_branch"]
    return {
        "gap_outside_time_floor": None if b["gap"] is None else abs(float(b["gap"])) > float(f["time"]),
        "divergence_above_replay_floor": float(d["node_E"]) > float(f["replay_node_E"]),
        "divergence_above_liveness_floor": float(d["node_E"]) > float(f["liveness_node_E"]),
        "close_branch_fired": (cb["integrator_close_flips"] + cb["replayed_gate_close_flips"]
                               + cb["event_replay_close_switches"]) > 0,
        "close_branch_fired_in_probes": [r["method"] + ("" if r["rtol"] is None else " rtol %g" % r["rtol"])
                                         for r in b["ladder"] if r["integrator_close_flips"] > 0],
        "kernel_vs_replay_min_over_probes": min(float(r["kernel_vs_replay"]["node_E"]) for r in b["ladder"]),
        "conv": "grows" if b["readouts"]["conv"]["final"] > b["readouts"]["conv"]["initial"] else "does not grow",
        "pol": "grows" if b["readouts"]["pol"]["final"] > b["readouts"]["pol"]["initial"] else "contracts",
    }


def load_liveness_floors(path: Path = LIVENESS) -> tuple[dict[str, dict[str, float]], str]:
    rec = load_record(path)
    if not isinstance(rec, dict) or rec.get("format") != LIVENESS_FORMAT:
        raise RecordError("kernel liveness record format differs")
    return {s: rec["starts"][s]["floor"] for s in STARTS}, rec["kernel"]["sha256"]


def build_record() -> dict[str, Any]:
    import numpy as np
    import scipy
    cp = _load_kernel()
    src = KERNEL.read_text(encoding="utf-8")
    consts = klr.kernel_constants(src)
    gs = read_gate_state(src)
    lf, lsha = load_liveness_floors()
    rec = {
        "format": FORMAT,
        "kernel": {"path": "coherence_pump.py", "sha256": sha256_file(KERNEL),
                   "RTOL": consts["RTOL"], "ATOL": consts["ATOL"], "GATE_ON": consts["GATE_ON"],
                   "GATE_OFF": consts["GATE_OFF"], "N": int(consts["N"])},
        "environment": {"python": "%d.%d" % sys.version_info[:2], "numpy": np.__version__, "scipy": scipy.__version__},
        "rule": {"starts": list(STARTS), "floor_probes": [list(x) for x in FLOOR_PROBES],
                 "liveness_record": {"path": "pack_side/kernel_liveness_record.json", "format": LIVENESS_FORMAT,
                                     "kernel_sha256": lsha},
                 "statement": "gap = earliest integrator right-hand-side evaluation with the gate open minus the kernel's upcross event time; time floor = largest change of the event time across the floor probes; replay floors = largest change of the event replay across the floor probes; liveness floors are read from the kernel liveness record; a value at or below its floor is not read as an effect"},
        "gate_state": gs,
        "gate_state_statements": gate_state_statements(gs),
        "starts": {s: build_start(cp, s, lf[s]) for s in STARTS},
        "readouts_note": "conv and pol are named as the kernel source names them; they are pack-side readouts, not receipt keys",
        "uncovered_stages": list(UNCOVERED_STAGES),
        "rows_closed": 0, "bound": 100000,
    }
    rec["summary"] = summarize(rec)
    return rec


# ---------------------------------------------------------------- checking (stdlib)

def summarize(rec: dict[str, Any]) -> dict[str, Any]:
    st = rec["starts"]
    return {
        "crossing_starts": [s for s in STARTS if st[s]["crossing"]["event_t"] is not None],
        "open_at_start": [s for s in STARTS if st[s]["open_at_start"]],
        "gap": {s: st[s]["gap"] for s in STARTS if st[s]["gap"] is not None},
        "gap_outside_time_floor": [s for s in STARTS if st[s]["flags"]["gap_outside_time_floor"]],
        "first_open_flip_on_rejected_step": [s for s in STARTS if st[s]["integrator"]["first_open_flip_on_rejected_step"]],
        "divergence_above_replay_floor": [s for s in STARTS if st[s]["flags"]["divergence_above_replay_floor"]],
        "divergence_above_liveness_floor": [s for s in STARTS if st[s]["flags"]["divergence_above_liveness_floor"]],
        "close_branch_fired": [s for s in STARTS if st[s]["flags"]["close_branch_fired"]],
        "gate_state_statements": [g["id"] for g in rec["gate_state_statements"]],
    }


def canonical(rec: dict[str, Any]) -> str:
    return json.dumps(rec, indent=1, sort_keys=True, allow_nan=False) + "\n"


def load_record(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecordError("record cannot be read: %s" % exc)


def check_record(rec: Any, src: str, kernel_sha: str, liveness: Any = None) -> list[str]:
    p: list[str] = []
    if not isinstance(rec, dict) or rec.get("format") != FORMAT:
        return ["format is not %s" % FORMAT]
    k = rec.get("kernel") or {}
    if k.get("sha256") != kernel_sha:
        p.append("kernel sha256 differs from the record; the stored runs are stale")
    consts = klr.kernel_constants(src)
    for key in ("RTOL", "ATOL", "GATE_ON", "GATE_OFF"):
        if k.get(key) != consts.get(key):
            p.append("kernel constant %s differs from the record" % key)
    rule = rec.get("rule") or {}
    if rule.get("starts") != list(STARTS) or rule.get("floor_probes") != [list(x) for x in FLOOR_PROBES]:
        p.append("declared rule differs from this script")
    try:
        gs = read_gate_state(src)
    except (RecordError, SyntaxError) as exc:
        return p + [str(exc)]
    if rec.get("gate_state") != gs:
        p.append("gate state reading differs from the kernel source")
    if rec.get("gate_state_statements") != gate_state_statements(gs):
        p.append("gate state statements differ from the kernel source")
    if liveness is None:
        try:
            liveness = load_record(LIVENESS)
        except RecordError as exc:
            return p + [str(exc)]
    if not isinstance(liveness, dict) or liveness.get("format") != LIVENESS_FORMAT:
        return p + ["kernel liveness record format differs"]
    if (rule.get("liveness_record") or {}).get("kernel_sha256") != liveness.get("kernel", {}).get("sha256") \
            or liveness.get("kernel", {}).get("sha256") != kernel_sha:
        p.append("kernel liveness record is for a different kernel")
    starts = rec.get("starts")
    if not isinstance(starts, dict) or sorted(starts) != sorted(STARTS):
        return p + ["starts differ from the declared starts"]
    for s in STARTS:
        b = starts[s]
        try:
            ladder = b["ladder"]
            if [[r["method"], r["rtol"], r["atol"]] for r in ladder] != [list(x) for x in FLOOR_PROBES]:
                p.append("%s: floor probes differ" % s)
                continue
            lf = liveness["starts"][s]["floor"]
            want = derive_floors(b["crossing"]["event_t"], ladder, lf)
            if b["floors"] != want:
                p.append("%s: floors differ from the ladder or the liveness record" % s)
            if b["gap"] != gap_of(b["integrator"]["earliest_open_evaluation_t"], b["crossing"]["event_t"]):
                p.append("%s: gap is not open time minus crossing time" % s)
            for r in ladder:
                if r["gap"] != gap_of(r["earliest_open_evaluation_t"], r["event_t"]):
                    p.append("%s/%s: probe gap is not open time minus crossing time" % (s, r["method"]))
            integ = b["integrator"]
            if integ["open_flips"] != sum(f["to"] == "open" for f in integ["flips"]) and len(integ["flips"]) < 8:
                p.append("%s: open flips differ from the listed flips" % s)
            first = next((f for f in integ["flips"] if f["to"] == "open"), None)
            if (first["t"] if first else None) != integ["first_open_flip_t"] \
                    or (first["later_call_at_earlier_time"] if first else None) != integ["first_open_flip_on_rejected_step"]:
                p.append("%s: first open flip differs from the listed flips" % s)
            if b["open_at_start"] != (float(b["y0_mean"]) >= float(consts["GATE_ON"])):
                p.append("%s: open at start differs from the start mean" % s)
            cb = b["close_branch"]
            if cb["integrator_close_flips"] != integ["close_flips"] \
                    or cb["replayed_gate_close_flips"] != b["replayed_gate"]["close_flips"] \
                    or cb["event_replay_close_switches"] != sum(x["to"] == "closed" for x in b["event_replay"]["switches"]) \
                    or cb["GATE_OFF"] != consts["GATE_OFF"]:
                p.append("%s: close branch counts differ" % s)
            for o in OBSERVABLES:
                r = b["readouts"][o]
                if not (r["min"] <= r["initial"] <= r["max"] and r["min"] <= r["final"] <= r["max"]):
                    p.append("%s: %s summary is not ordered" % (s, o))
            if b["flags"] != derive_flags(b):
                p.append("%s: flags differ from the stored values and floors" % s)
        except (KeyError, TypeError, ValueError, RecordError) as exc:
            p.append("%s: %s" % (s, exc))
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


def _t(x: Any) -> str:
    return "none" if x is None else "%.4f" % float(x)


def report(rec: dict[str, Any]) -> list[str]:
    out = ["gate timing record (%s)" % FORMAT,
           "kernel: coherence_pump.py sha256 %s" % rec["kernel"]["sha256"][:12],
           "gate state statements: %s" % ", ".join(rec["summary"]["gate_state_statements"])]
    for s in STARTS:
        b = rec["starts"][s]
        i = b["integrator"]
        out.append("%s: open at start %s  crossing %s  earliest open-gate evaluation %s  gap %s  time floor %s" % (
            s, b["open_at_start"], _t(b["crossing"]["event_t"]), _t(i["earliest_open_evaluation_t"]),
            _t(b["gap"]), "none" if b["floors"]["time"] is None else "%.2e" % b["floors"]["time"]))
        if i["first_open_flip_t"] is not None:
            out.append("%s: integrator gate flips open at trial stage t=%s, on a rejected step: %s; replayed gate opens at %s" % (
                s, _t(i["first_open_flip_t"]), i["first_open_flip_on_rejected_step"], _t(b["replayed_gate"]["first_open_t"])))
        f = b["floors"]
        d = b["divergence"]
        out.append("%s divergence: node_E %.2e  replay floor %.2e  liveness floor %.2e  above replay floor %s  above liveness floor %s" % (
            s, d["node_E"], f["replay_node_E"], f["liveness_node_E"], b["flags"]["divergence_above_replay_floor"],
            b["flags"]["divergence_above_liveness_floor"]))
    out.append("close branch (GATE_OFF %.2f) fired: %s" % (
        rec["kernel"]["GATE_OFF"], "  ".join("%s %s" % (s, rec["starts"][s]["flags"]["close_branch_fired"]) for s in STARTS)))
    for o in OBSERVABLES:
        out.append("%s (pack-side readout, not a receipt key): %s" % (o, "  ".join(
            "%s %.3f -> %.3f" % (s, rec["starts"][s]["readouts"][o]["initial"], rec["starts"][s]["readouts"][o]["final"])
            for s in STARTS)))
    out.append("rows closed: 0  bound: 100000")
    out.append("uncovered stages (%d):" % len(UNCOVERED_STAGES))
    for u in UNCOVERED_STAGES:
        out.append("  - " + u.split(":")[0])
    return out


# ---------------------------------------------------------------- spot rerun (numpy and scipy)

# Spot set: the colder gate timing (crossing, earliest open-gate evaluation,
# first open flip, gap), the colder divergence cell (node_E and mean_E), one
# ladder-probe row and the cold divergence cell. The ladder-probe row is fixed
# by a declared rule: the first floor probe in declared order, from colder,
# the one start whose mean(E) crosses GATE_ON.
SPOT_LADDER_PROBE = ("colder", 0)
SPOT_SET = (("colder", "timing"), ("colder", "divergence"), ("colder", "ladder probe 0"), ("cold", "divergence"))


def spot_rerun(rec: dict[str, Any]) -> tuple[list[str], list[str]]:
    cp = _load_kernel()
    problems: list[str] = []
    lines: list[str] = []
    b = rec["starts"]["colder"]
    f = b["floors"]
    m = measure_start(cp, "colder")
    run = m.pop("_run")
    tf = float(f["time"])
    for name, stored, fresh in (("crossing", b["crossing"]["event_t"], m["crossing"]["event_t"]),
                                ("earliest open-gate evaluation", b["integrator"]["earliest_open_evaluation_t"],
                                 m["integrator"]["earliest_open_evaluation_t"]),
                                ("first open flip", b["integrator"]["first_open_flip_t"], m["integrator"]["first_open_flip_t"]),
                                ("gap", b["gap"], m["gap"])):
        if stored is None or fresh is None:
            problems.append("colder %s: stored %s, rerun %s" % (name, stored, fresh))
            continue
        g = abs(float(stored) - float(fresh))
        if g > tf:
            problems.append("colder %s: stored %.6e, rerun %.6e, gap %.3e above time floor %.3e" % (name, stored, fresh, g, tf))
    lines.append("spot colder timing: stored gap %s  rerun gap %s  time floor %.2e" % (_t(b["gap"]), _t(m["gap"]), tf))
    rbase = event_replay(cp, "colder")
    d = _div(rbase["E"], run["E"])
    for o, fl in (("node_E", f["replay_node_E"]), ("mean_E", f["replay_mean_E"])):
        g = abs(float(d[o]) - float(b["divergence"][o]))
        if g > float(fl):
            problems.append("colder divergence %s: stored %.6e, rerun %.6e, gap %.3e above replay floor %.3e" % (
                o, b["divergence"][o], d[o], g, fl))
    lines.append("spot colder divergence: stored node_E %.2e  rerun node_E %.2e  replay floor %.2e" % (
        b["divergence"]["node_E"], d["node_E"], f["replay_node_E"]))
    problems += _spot_ladder_probe(cp, rec, rbase, lines)
    problems += _spot_cold_divergence(cp, rec, lines)
    return problems, lines


def _spot_ladder_probe(cp: Any, rec: dict[str, Any], rbase: dict[str, Any], lines: list[str]) -> list[str]:
    """Rerun the declared ladder-probe row and compare it within the stored floors of its start."""
    start, k = SPOT_LADDER_PROBE
    b = rec["starts"][start]
    f = b["floors"]
    row = b["ladder"][k]
    method, rtol, atol = FLOOR_PROBES[k]
    label = "%s ladder probe %d" % (start, k)
    problems: list[str] = []
    if (row["method"], row["rtol"], row["atol"]) != (method, rtol, atol):
        return ["%s: stored probe %s differs from the declared probe %s" % (
            label, (row["method"], row["rtol"], row["atol"]), (method, rtol, atol))]
    m = measure_start(cp, start, _probe_consts(cp, method, rtol, atol))
    pr = m.pop("_run")
    rp = event_replay(cp, start, method, rtol, atol)
    tf = float(f["time"])
    for name, stored, fresh in (("crossing", row["event_t"], m["crossing"]["event_t"]),
                                ("earliest open-gate evaluation", row["earliest_open_evaluation_t"],
                                 m["integrator"]["earliest_open_evaluation_t"]),
                                ("first open flip", row["first_open_flip_t"], m["integrator"]["first_open_flip_t"]),
                                ("gap", row["gap"], m["gap"])):
        if stored is None or fresh is None:
            problems.append("%s %s: stored %s, rerun %s" % (label, name, stored, fresh))
            continue
        g = abs(float(stored) - float(fresh))
        if g > tf:
            problems.append("%s %s: stored %.6e, rerun %.6e, gap %.3e above time floor %.3e" % (
                label, name, stored, fresh, g, tf))
    if int(row["integrator_close_flips"]) != int(m["integrator"]["close_flips"]):
        problems.append("%s integrator close flips: stored %s, rerun %s" % (
            label, row["integrator_close_flips"], m["integrator"]["close_flips"]))
    fs = [s["t"] for s in rp["switches"]]
    if len(fs) != len(row["replay_switches"]) or any(
            abs(float(a) - float(c)) > tf for a, c in zip(fs, row["replay_switches"])):
        problems.append("%s replay switches: stored %s, rerun %s" % (label, row["replay_switches"], fs))
    for key, fresh in (("replay_delta", _div(rp["E"], rbase["E"])), ("kernel_vs_replay", _div(pr["E"], rbase["E"]))):
        for o, fl in (("node_E", f["replay_node_E"]), ("mean_E", f["replay_mean_E"])):
            g = abs(float(fresh[o]) - float(row[key][o]))
            if g > float(fl):
                problems.append("%s %s %s: stored %.6e, rerun %.6e, gap %.3e above replay floor %.3e" % (
                    label, key, o, row[key][o], fresh[o], g, fl))
    lines.append("spot %s (%s rtol %s): stored gap %s  rerun gap %s  time floor %.2e" % (
        label, method, rtol, _t(row["gap"]), _t(m["gap"]), tf))
    return problems


def _spot_cold_divergence(cp: Any, rec: dict[str, Any], lines: list[str]) -> list[str]:
    """Rerun the cold divergence cell and compare it within the cold replay floors."""
    b = rec["starts"]["cold"]
    f = b["floors"]
    m = measure_start(cp, "cold")
    run = m.pop("_run")
    d = _div(event_replay(cp, "cold")["E"], run["E"])
    problems: list[str] = []
    for o, fl in (("node_E", f["replay_node_E"]), ("mean_E", f["replay_mean_E"])):
        g = abs(float(d[o]) - float(b["divergence"][o]))
        if g > float(fl):
            problems.append("cold divergence %s: stored %.6e, rerun %.6e, gap %.3e above replay floor %.3e" % (
                o, b["divergence"][o], d[o], g, fl))
    lines.append("spot cold divergence: stored node_E %.2e  rerun node_E %.2e  replay floor %.2e" % (
        b["divergence"]["node_E"], d["node_E"], f["replay_node_E"]))
    return problems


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
            print("spot rerun: FAILED - stored values differ from the kernel rerun beyond the floor")
            return 1
        print("spot rerun: colder timing, colder divergence, colder ladder probe 0 and cold divergence rerun on the kernel and within the stored floors")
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
