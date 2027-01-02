# Gate timing record note (pack-side only)

Pack-side utility and commentary: `pack_side/gate_timing_record.py`, with the stored record `pack_side/gate_timing_record.json` and tests in `pack_side/test_gate_timing_record.py`. It is a utility, not a neighbor. It imports and runs the published kernel `coherence_pump.py` read-only and records when the kernel's gate opens against when mean(E) actually crosses GATE_ON. The kernel file is never edited.

How the kernel is driven, disclosed in full:
- For one run at a time the solver method and tolerances (METHOD, RTOL, ATOL) are set on the imported module object in memory and restored in a `finally` block.
- `HysteresisGate` is replaced for that run by a subclass that calls the kernel's own `__call__` and records the time and the resulting state of every call. It changes no value the kernel sees.
- The module's `solve_ivp` name is wrapped for that run so that the solution object is kept for readout. The call and its arguments are the kernel's own.
- The event replay calls the kernel's own `combined_dynamics` and `face_fn`. No kernel dynamics are copied. No second kernel.

**Scope.** Input: `coherence_pump.py` (sha256 `16720d493722`), its three published starts `cold`, `colder` and `hot`, and the floors of `pack_side/kernel_liveness_record.json`. Output: a deterministic record (format label `pack-side.gate-timing-record.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`).
- `--write` runs the kernel (numpy and scipy) and writes the record. Two writes on the same build are byte-identical. A write takes about 8 seconds.
- `--recompute` runs the kernel again and requires the fresh record to equal the stored one, apart from the environment block. It exits 2, which is not a pass, when numpy or scipy is missing.
- `--verify` uses the standard library only. It checks the stored record against the kernel source, the stored kernel liveness record and the declared rule, and it fails closed. The stored record names the numpy (2.5.5), scipy (1.18.1) and Python (3.13) versions it was written with.
- `--spot-rerun` reruns the colder gate timing, the colder divergence cell, one colder ladder-probe row and the cold divergence cell on the kernel (see Separate check).

**Cut.** Every row stays open. The record closes no open row and changes neither the rule sets nor the declared bound (100000). It adds no receipt key and writes nothing into the kernel. The gate semantics and any kernel rewrite are owner calls. Closed is never certified.

**Where the gate state lives.** Read from the kernel source with `ast`:

| Id | Statement | Reason |
|---|---|---|
| G1 | the gate state is the attribute open of a HysteresisGate instance; the solver state vector holds E and theta only (sizes N and N + 3) | HysteresisGate.__call__ assigns self.open; slice_y accepts sizes N and N + 3 and returns E, theta and a LIVE or DEFERRED label set by the vector size |
| G2 | the solver's right-hand side is a lambda closure over the first gate instance of run; every right-hand-side call, trial and rejected stages included, calls the gate and can switch it | run passes fun=lambda t, y: combined_dynamics(t, y, graph, gate_fn, face_fn); combined_dynamics calls gate_fn |
| G3 | the upcross event is non-terminal: it locates the crossing on accepted steps but neither restarts the solve nor switches the gate | _gate_upcross_event.terminal = False; solve_ivp is called with events=_gate_upcross_event and dense_output=False |
| G4 | pack() replays a second HysteresisGate instance in time order on the output grid; the replayed gate fraction reads that replay, not the integrator's gate | run creates gate_fn and pack_gate; pack receives pack_gate |
| G5 | pack() computes conv and pol; receipt() and detroit_receipt() read neither | pack assigns conv and pol; no 'conv' or 'pol' key appears in receipt or detroit_receipt |

So a stage evaluated on a trial step that is later rejected can open the gate, and the solver then redoes the step with the gate already open.

**Three times and the gap.** For each start the record holds:
- the crossing: the time at which the accepted-step trajectory's mean(E) first crosses GATE_ON = 0.55, which is the kernel's own upcross event located on its dense step interpolant (the gate reads mean(E) itself, not its EMA). A linear interpolation on the 800-sample grid is kept beside it as a coarse cross-check.
- the first open flip: the time of the right-hand-side call at which the integrator's gate switches open, and whether a later call has an earlier time, which marks that call as part of a rejected step.
- the earliest open-gate evaluation: the earliest time at which the integrator evaluates the right-hand side with the gate open.
- the gap: the earliest open-gate evaluation minus the crossing. A negative gap means the integrator used the open gate before mean(E) reached GATE_ON on its own accepted trajectory.

**Floor.** Each floor is measured over the 8 floor probes of the kernel liveness record (RK45 at rtol 2e-5, 5e-6, 1e-6, 1e-7 and 1e-8; DOP853, Radau and LSODA at the kernel's own RTOL and ATOL):
- the time floor is the largest change of the crossing time across the probes. From `colder` it is 3.40e-03.
- the replay floors are the largest change of the event replay across the probes: from `colder` 1.14e-04 in per-node energy and 2.94e-06 in mean(E).
- the liveness floors are read from the stored kernel liveness record: from `colder` 1.44e-01 in per-node energy and 6.80e-04 in mean(E).

The liveness floor from `colder` is itself dominated by the gate timing measured here: each probe opens the integrator's gate at a different time, so the kernel's own runs spread by up to 1.44e-01. Comparing the divergence against that floor is therefore circular, because the floor is made of the same artifact the divergence measures. The replay floor has no such spread, because the replay switches only at located crossings, so the replay floor is the relevant comparison. The liveness floors stay recorded for continuity only. A value at or below its floor is not read as an effect.

**Result.**

| Start | Start mean | Open at start | Crossing | First open flip | Earliest open-gate evaluation | Gap | Time floor |
|---|---|---|---|---|---|---|---|
| cold | 0.5587 | yes | none | none | 0 | none | none |
| colder | 0.2805 | no | 11.7034 | 14.3410 (rejected step) | 9.8635 | -1.8399 | 3.40e-03 |
| hot | 0.9046 | yes | none | none | 0 | none | none |

From `colder` the three gate times are 11.7034 (crossing, the kernel's upcross event), 12.0150 (the replayed gate, the first grid sample at or above GATE_ON) and 14.3410 (the integrator's gate). The integrator's gate switches open at call 29, a stage at t=14.3410 whose largest earlier call time is 11.5003. That step is rejected: the solver goes back and redoes it with the gate already open, and the earliest open-gate evaluation is 9.8635, 1.8399 before the crossing. So the gate the integrator uses opens early on its accepted trajectory, although the switching call itself lies 2.6376 after the crossing. `cold` and `hot` start above GATE_ON with the gate open, mean(E) never falls to GATE_OFF, and there is no crossing.

The gap depends on the solver settings, and it is outside the time floor at every probe from `colder`:

| Probe | Crossing | First open flip | Earliest open-gate evaluation | Gap | Integrator close flips | Kernel against event replay (node_E) |
|---|---|---|---|---|---|---|
| RK45 rtol 2e-5 | 11.70578 | 12.68794 | 11.46519 | -0.24059 | 0 | 1.37e-02 |
| RK45 rtol 5e-6 | 11.69998 | 12.32503 | 8.484887 | -3.215093 | 0 | 1.17e-01 |
| RK45 rtol 1e-6 | 11.70217 | 12.22607 | 9.313146 | -2.389024 | 0 | 9.29e-02 |
| RK45 rtol 1e-7 | 11.70367 | 11.86254 | 9.95578 | -1.74789 | 0 | 7.14e-02 |
| RK45 rtol 1e-8 | 11.70522 | 12.0266 | 10.8133 | -0.89192 | 0 | 3.86e-02 |
| DOP853 | 11.70518 | 12.9321 | 10.7896 | -0.91558 | 2 | 3.96e-02 |
| Radau | 11.70587 | 12.6221 | 10.3761 | -1.32977 | 0 | 7.03e-02 |
| LSODA | 11.70448 | 12.43034 | 10.34978 | -1.3547 | 0 | 5.69e-02 |

**Energy divergence.** The event replay holds the gate constant between crossings located by terminal `solve_ivp` events and restarts the solve at each crossing, so the gate follows the accepted trajectory only. From `colder` it switches open once, at 11.70585. Against the kernel's own run:
- `colder`: per-node energy differs by up to 7.59e-02 and mean(E) by up to 3.51e-04. Both are above the replay floors (1.14e-04 and 2.94e-06), which are the relevant comparison. They are below the liveness floors (1.44e-01 and 6.80e-04), but that comparison is circular (see Floor) and is not read as an absence of effect. At every probe the kernel differs from the event replay by at least 1.37e-02 in per-node energy.
- `cold` and `hot`: the gate never switches, and the kernel and the replay agree exactly (0).

**Close branch.** With the kernel's own settings the close branch (GATE_OFF = 0.42) fires from no start: 0 close flips of the integrator's gate, the replayed gate and the event replay. After the gate first opens, the smallest mean(E) on the grid is 0.5552673 from `colder`, 0.5586958 from `cold` and 0.9046378 from `hot`. Under the DOP853 probe from `colder` the integrator's gate closes twice at right-hand-side calls; that is recorded as probe data only.

**conv and pol.** The kernel's `pack()` computes two readouts it never prints, named in its source `conv` (the spread of the unwrapped clock angles) and `pol` (the spread of the clock rates). They are recorded here as pack-side readouts. They are not receipt keys, and adding them to a receipt would be a new schema version, an owner call.

| Start | conv initial | conv final | conv max | pol initial | pol final | pol min | pol max |
|---|---|---|---|---|---|---|---|
| cold | 0.300 | 27.426 | 27.426 | 0.104 | 0.044 | 0.028 | 0.243 |
| colder | 0.300 | 26.614 | 26.614 | 0.061 | 0.093 | 0.028 | 0.245 |
| hot | 0.300 | 28.509 | 28.509 | 0.159 | 0.080 | 0.039 | 0.245 |

conv grows from every start: the clocks spread apart. pol contracts from `cold` and `hot` and grows from `colder`.

**Colder regression check.** `measure_gap(kernel, start)` takes a kernel module and returns the crossing, the earliest open-gate evaluation, the first open flip and the gap. The test `ColderRegressionTest` asserts that on the current kernel the colder gap is outside the time floor and matches the stored record within it. It is an ordinary test that passes today; it is not marked as expected to fail. A rewritten kernel can use the same function as its acceptance check: a kernel that switches the gate only at located crossings should drive the colder gap to within the time floor (3.40e-03). The function needs a module that exposes `run`, `y0_colder`, `HysteresisGate` (the first instance created by `run` is the integrator's gate), `GATE_ON`, `N` and a module-level `solve_ivp` with the upcross event first.

**Fail closed.** `--verify` exits 1 in each of these cases:
- the record is unreadable or not canonical, or its kernel sha256 or kernel constants differ from `coherence_pump.py`
- the declared starts or floor probes differ
- the gate state reading or its statements differ from a fresh reading of the kernel source
- the kernel liveness record is for a different kernel, or a stored liveness floor differs from it
- a floor is not the largest probe change, or a gap is not the open time minus the crossing time
- a flag, a close-branch count, the summary or the uncovered stages differ
- a row is closed or the bound differs from 100000

The negative-control record `pack_side/negative_control_record.json` declares a control for C33. It sets the stored colder gap to 0 in a temporary copy, and `gate_timing_record.py --verify` exits 1.

**Separate check.** `pack_side/verify_pack_computations.py --gate-timing` reads the kernel source as text (it never imports it) for G1-G5, recomputes the floors, gaps, flags and summary from the stored values and the stored kernel liveness record, requires the record to be canonical and the target's printed lines to match, and requires both itself and the target to reject the zeroed-gap control.

It also runs `gate_timing_record.py --spot-rerun`, which reruns the kernel for the spot set: the colder gate timing (crossing, earliest open-gate evaluation, first open flip and gap, each compared within the time floor), the colder divergence cell (per-node energy and mean(E), each compared within its replay floor), one ladder-probe row and the `cold` divergence cell. The ladder-probe row is fixed by a rule declared in the script: the first floor probe in declared order (RK45 at rtol 2e-5) from `colder`, the one start that crosses GATE_ON. Its crossing, earliest open-gate evaluation, first open flip, gap and event-replay switch times are compared within the time floor, its integrator close flips exactly, and its replay change and kernel-against-replay divergence within the replay floors of `colder`. The `cold` divergence cell (stored 0 in per-node energy and mean(E)) is compared within the replay floors of `cold`. A hand edit to one of those values by more than its floor, even with the flags and summary updated to match, is caught here; the tests edit each spot value in turn and require the spot rerun to fail. Values outside the spot set, such as the other probe rows of the ladder, the other `cold` values, the `hot` values, or the conv and pol readouts, are not rerun: they are caught only by `--recompute`, and by the stored stdout markers of C33 only where they change a printed line. The spot rerun of `pack_side/verify_pack_computations.py` is not independent: it runs `gate_timing_record.py --spot-rerun` as a subprocess, so the kernel driver is shared. It still drives the real kernel, and any change to that script shows in the diff. Without numpy or scipy the spot rerun exits 2 and is reported as unavailable, not as a pass.

**Kernel spot rerun in the claim audit.** After its own checks, `pack_side/claim_recheck_audit.py` runs `gate_timing_record.py --spot-rerun` for C33, as it runs the liveness spot rerun for C32.
- Exit 0 with `spot rerun: ok`: the spot rerun passed, and C33 keeps the status of its other checks.
- Exit 1, or any other result: C33 is failed and falsified.
- Exit 2 with the unavailable marker, which is what happens under a Python without numpy or scipy: C33 is reported as `unavailable` with kill status `not-checked`, never as passed. With C32 also unavailable, the audit summary then counts passed 22, unavailable 2 and not-checked 11, instead of passed 24 and not-checked 9. The audit stays ok because no row failed, and the unavailable rows are listed separately and are not counted as passed.

**Observation, not a change.** From `colder` the gate the integrator uses opens 1.8399 before the crossing on its accepted trajectory, the per-node energy path differs from a run that switches at the located crossing by 7.59e-02, and the replayed gate fraction of the receipt reads a time-ordered replay that opens at 12.0150 rather than the integrator's gate. That is recorded here as an observation only. Whether the gate should switch at located crossings, and any kernel change to make it do so, are owner calls. The kernel is never edited in place: if the owner calls for a change, it is a full rewrite with the present kernel archived unchanged, as was done with `archive/v1.7.3-broken/`, and that rewrite can be checked against `measure_gap`, which should bring the gap within the floor. This record changes nothing in the kernel.

**Verdict.** From `colder` the integrator's gate opens on a rejected trial step and is in use 1.8399 before the crossing, outside the time floor at every probe. From `cold` and `hot` there is no crossing. The close branch fires from no start with the kernel's own settings. Every row stays open; closed is never certified.

**Uncovered stages.** Listed beside the verdict (9):

| Stage | Why it is not covered |
|---|---|
| kernel_runs_not_repeated_by_verify | --verify reads the stored times and divergences; repeating the runs needs numpy and scipy (--recompute) |
| float_reproducibility_across_builds | values are recorded with the numpy and scipy versions named in the record; other builds may differ in late digits |
| rejected_steps_inferred | a step is read as rejected when a later right-hand-side call has an earlier time; the solver's own accepted-step list is not read |
| crossing_location | the crossing is the kernel's own non-terminal upcross event on its dense step interpolant; the grid interpolation is a coarse cross-check only |
| event_replay_reference | the event replay calls the kernel's combined_dynamics and face_fn with the gate held between located crossings; it is a reference readout, not a second kernel |
| floor_probe_coverage | the floors are the spread over the declared tolerance ladder and three other methods only |
| published_starts_only | cold, colder and hot from the kernel's own start functions; other starts are not tried |
| default_graph_only | the default cycle graph; --graph stays UNREPLAYED |
| receipt_keys | conv and pol are pack-side readouts, not receipt keys; no receipt key is added or read beyond mbcad.receipt.v0 readouts |

**Re-check.** From `pack_side/`, run `python -m unittest test_gate_timing_record`, `python3 gate_timing_record.py --verify`, `python3 verify_pack_computations.py --gate-timing` and `python3 gate_timing_record.py --spot-rerun`. With numpy and scipy, `python3 gate_timing_record.py --recompute` repeats the runs. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
