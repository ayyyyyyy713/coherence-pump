# Kernel switch liveness record note (pack-side only)

Pack-side utility and commentary: `pack_side/kernel_liveness_record.py`, with the stored record `pack_side/kernel_liveness_record.json` and tests in `pack_side/test_kernel_liveness_record.py`. It is a utility, not a neighbor. It imports and runs the published kernel `coherence_pump.py` read-only. For one run at a time it sets a kernel constant, a start value or the gate on the imported module object in memory, and it restores it right after. The kernel file is never edited. For each switch it compares the run with the switch off against the unchanged run. Each change is classified against a noise floor that is measured, not assumed.

**Scope.** Input: `coherence_pump.py` (sha256 `16720d493722`) and its three published starts `cold`, `colder` and `hot`. Output: a deterministic record (format label `pack-side.kernel-liveness-record.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`).
- `--write` runs the kernel (numpy and scipy) and writes the record. Two writes on the same build are byte-identical. A write takes about 12 seconds.
- `--recompute` runs the kernel again and requires the fresh record to equal the stored one, apart from the environment block. It exits 2, which is not a pass, when numpy or scipy is missing.
- `--verify` uses the standard library only. It checks the stored record against the kernel source and the declared rule, and it fails closed. The stored record names the numpy (2.5.5), scipy (1.18.1) and Python (3.13) versions it was written with.

**Cut.** Every row stays open. The record closes no open row and changes neither the rule sets nor the declared bound (100000). It adds no receipt key and writes nothing into the kernel. The kernel constants and the gate semantics are owner calls. Closed is never certified.

**Observables.** Each run is compared on the 800-sample time grid of the kernel:
- `node_E`: max over nodes and samples of the change in per-node energy
- `mean_E`: the change in mean(E)
- `ema`: the change in the EMA of mean(E)
- `load_E`: the change in the load-node mean
- `contain_E`: the change in the seed-node mean
- replayed gate fraction: the change in the fraction of grid samples on which the kernel's time-ordered replay has the gate on

The replayed gate fraction is the kernel's time-ordered replay of its gate on the grid. It is not the gate the integrator used at its own steps.

**Floor.** The floor of each start and observable is the largest change across 8 declared floor probes:
- the kernel's own method RK45 at rtol 2e-5, 5e-6, 1e-6, 1e-7 and 1e-8, with atol one tenth of rtol except 1e-10 at the tightest
- DOP853, Radau and LSODA at the kernel's own RTOL and ATOL

| Start | node_E | mean_E | ema | load_E | contain_E | replayed gate fraction |
|---|---|---|---|---|---|---|
| cold | 1.01e-04 | 1.92e-06 | 1.60e-06 | 5.57e-05 | 1.12e-05 | 0.00e+00 |
| colder | 1.44e-01 | 6.80e-04 | 6.48e-04 | 3.80e-02 | 1.61e-02 | 0.00e+00 |
| hot | 1.60e-04 | 2.68e-06 | 2.00e-06 | 5.52e-05 | 1.53e-05 | 0.00e+00 |

The `colder` start crosses the gate during the run. The integrator's gate state can switch at trial steps, so its per-node floor is three orders of magnitude above the other two starts. Its classes are therefore conservative, and no gate-timing difference is read as a switch effect. From `colder`, the floor can label a real effect as noise: an effect the size of the `cold` and `hot` ones can fall below it, as theta[1] +0.5 does with a node_E change of 6.84e-02 against the 1.44e-01 floor, and the held-open gate does with 1.09e-01. Gate timing itself is left to a separate record.

**Rule.** Declared before any run:
- `zero` if the change is exactly 0
- `noise` (indistinguishable from noise) if the change is at or below the floor
- `WEAK` if the change is above the floor and at most max(LIVE_WEAK, 10 × floor), where LIVE_WEAK = 1e-4 is read from the kernel
- `LIVE` above that

A cell covered by a structural zero is reported as `structural-zero`, whatever it measures, and its measured class is kept beside it. A noise or structural-zero cell is never promoted to WEAK or LIVE.

**Switches.** 13 switches, each compared off versus on from each start: holonomy (KAPPA_H 0), clock coupling (KAPPA_TH 0), ness (KAPPA_N and GAMMA_N 0), the nonlinear ness term (GAMMA_N 0), seed (KAPPA_S 0), load (KAPPA_L 0), theta[0] start +0.5, theta[1] start +0.5, theta[2] start +2.0, the gate close branch (GATE_OFF -inf), a gate held open, a gate held closed, and DEFERRED instead of LIVE. One auxiliary pair, `holonomy_linear_uniform`, compares holonomy off versus on on a base with GAMMA_N 0 and empty load and seed masks.

**Result.** 13 switches × 3 starts × 6 observables = 234 cells: zero 53, noise 10, WEAK 34, LIVE 119, structural-zero 18.

| Switch | Start | node_E | mean_E | replayed gate fraction |
|---|---|---|---|---|
| holonomy | cold | 5.02e-01 LIVE | 3.94e-03 LIVE | 0.00e+00 zero |
| holonomy | colder | 5.02e-01 WEAK | 3.94e-03 WEAK | 0.00e+00 zero |
| holonomy | hot | 5.02e-01 LIVE | 3.94e-03 LIVE | 0.00e+00 zero |
| clock_coupling | cold | 8.60e-01 LIVE | 5.07e-03 LIVE | 0.00e+00 zero |
| clock_coupling | colder | 8.20e-01 WEAK | 4.74e-03 WEAK | 0.00e+00 zero |
| clock_coupling | hot | 8.90e-01 LIVE | 5.38e-03 LIVE | 0.00e+00 zero |
| ness | cold | 1.19e+00 LIVE | 3.07e-01 LIVE | 0.00e+00 zero |
| ness | colder | 8.78e-01 WEAK | 5.00e-01 LIVE | 9.60e-01 LIVE |
| ness | hot | 1.06e+00 LIVE | 6.55e-02 LIVE | 0.00e+00 zero |
| ness_nonlinear | cold | 3.04e-01 LIVE | 1.09e-02 LIVE | 0.00e+00 zero |
| ness_nonlinear | colder | 3.06e-01 WEAK | 1.09e-02 LIVE | 1.25e-03 LIVE |
| ness_nonlinear | hot | 3.19e-01 LIVE | 1.09e-02 LIVE | 0.00e+00 zero |
| seed | cold | 4.47e-01 LIVE | 2.49e-02 LIVE | 0.00e+00 zero |
| seed | colder | 4.96e-01 WEAK | 3.49e-02 LIVE | 6.25e-03 LIVE |
| seed | hot | 3.74e-01 LIVE | 9.88e-03 LIVE | 0.00e+00 zero |
| load | cold | 1.23e+00 LIVE | 6.47e-02 LIVE | 0.00e+00 zero |
| load | colder | 1.21e+00 WEAK | 5.00e-02 LIVE | 2.50e-03 LIVE |
| load | hot | 1.24e+00 LIVE | 8.00e-02 LIVE | 0.00e+00 zero |
| theta_fast_shift | cold | 1.86e-01 LIVE | 9.41e-04 LIVE | 0.00e+00 zero |
| theta_fast_shift | colder | 2.20e-01 WEAK | 1.40e-03 WEAK | 0.00e+00 zero |
| theta_fast_shift | hot | 1.83e-01 LIVE | 7.24e-04 LIVE | 0.00e+00 zero |
| theta_mid_shift | cold | 4.64e-02 LIVE | 1.33e-04 LIVE | 0.00e+00 zero |
| theta_mid_shift | colder | 6.84e-02 noise | 2.16e-04 noise | 0.00e+00 zero |
| theta_mid_shift | hot | 3.86e-02 LIVE | 1.87e-04 LIVE | 0.00e+00 zero |
| theta_slow_shift | cold | 6.03e-05 structural-zero | 7.82e-07 structural-zero | 0.00e+00 structural-zero |
| theta_slow_shift | colder | 3.05e-03 structural-zero | 1.35e-05 structural-zero | 0.00e+00 structural-zero |
| theta_slow_shift | hot | 6.04e-05 structural-zero | 6.75e-07 structural-zero | 0.00e+00 structural-zero |
| gate_close_branch | cold | 0.00e+00 zero | 0.00e+00 zero | 0.00e+00 zero |
| gate_close_branch | colder | 0.00e+00 zero | 0.00e+00 zero | 0.00e+00 zero |
| gate_close_branch | hot | 0.00e+00 zero | 0.00e+00 zero | 0.00e+00 zero |
| gate_held_open | cold | 0.00e+00 zero | 0.00e+00 zero | 0.00e+00 zero |
| gate_held_open | colder | 1.09e-01 noise | 5.35e-04 noise | 4.00e-02 LIVE |
| gate_held_open | hot | 0.00e+00 zero | 0.00e+00 zero | 0.00e+00 zero |
| gate_held_closed | cold | 5.02e-01 LIVE | 3.94e-03 LIVE | 1.00e+00 LIVE |
| gate_held_closed | colder | 5.02e-01 WEAK | 3.94e-03 WEAK | 9.60e-01 LIVE |
| gate_held_closed | hot | 5.02e-01 LIVE | 3.94e-03 LIVE | 1.00e+00 LIVE |
| thesis_deferred | cold | 5.02e-01 LIVE | 3.94e-03 LIVE | 0.00e+00 zero |
| thesis_deferred | colder | 5.02e-01 WEAK | 3.94e-03 WEAK | 0.00e+00 zero |
| thesis_deferred | hot | 5.02e-01 LIVE | 3.94e-03 LIVE | 0.00e+00 zero |
| holonomy_linear_uniform | cold | 1.39e-01 LIVE | 2.11e-07 structural-zero (measured WEAK) | 0.00e+00 structural-zero |
| holonomy_linear_uniform | colder | 7.90e-02 WEAK | 3.67e-07 structural-zero (measured noise) | 0.00e+00 structural-zero |
| holonomy_linear_uniform | hot | 7.24e-02 LIVE | 4.44e-09 structural-zero (measured noise) | 0.00e+00 structural-zero |

**Holonomy: per-node energy and mean(E) are separate results.**
- With holonomy off, per-node energy moves by 5.02e-01: LIVE from `cold` and `hot`, WEAK from `colder`, whose floor is 1.44e-01. The clocks reach the energy sheet through holonomy.
- The direct holonomy term moves mean(E) by exactly 0 at every instant (Z2). Measured along each run, the largest mean of the holonomy term is cold 9.91e-19, colder 1.24e-18, hot 1.12e-18.
- The gate reads only mean(E), so it is blind to the direct holonomy term (Z3).
- The change of mean(E) along a run with holonomy off, 3.94e-03, is indirect. Holonomy redistributes energy across nodes, and the nonlinear ness term and the load and seed masks turn that redistribution into a change of mean(E).
- With the nonlinear ness term off and empty masks, that route is closed as well (Z4), and the auxiliary pair moves only per-node energy. Its mean(E) change, a step-path difference, is reported as `structural-zero`. From `cold` that difference measures above the floor (WEAK in mean_E and ema), and it is not promoted.
- The replayed gate fraction does not change with holonomy off from any start. That is a measured zero, not a structural one.

**Read/drive map.** Derived from the kernel source.

| Term | Reads | Drives |
|---|---|---|
| ness | E | E |
| seed | E | E |
| load | E | E |
| holonomy | E, gate, theta[1] | E |
| clock_rate_0 | E | theta[0] |
| clock_rate_1 | E, theta[0], theta[1] | theta[1] |
| clock_rate_2 | E, theta[1], theta[2] | theta[2] |
| gate | mean(E) | gate |

**Exact zeros.** Listed with their reasons:

| Id | Statement | Reason |
|---|---|---|
| Z1 | theta[2] is read only by its own rate; no energy term and no other clock reads it | read/drive map: readers of theta[2] = clock_rate_2 only |
| Z2 | the holonomy term adds exactly 0 to d mean(E)/dt at every instant | K = (A - A^T)/2 of the default cycle has column sums exactly 0 (56/56), so sum_i (K E)_i = 0 |
| Z3 | the gate reads only mean(E), and the holonomy term moves mean(E) by exactly 0 directly; while the gate is closed the holonomy term is multiplied by 0 | HysteresisGate.__call__ reads E only through np.mean(E); dE_dt multiplies holonomy by the gate value; Z2 |
| Z4 | with GAMMA_N 0 and empty load and seed masks, d mean(E)/dt = KAPPA_N (E_STAR - mean(E)) + mean(holonomy) and mean(holonomy) = 0, so holonomy cannot move mean(E), ema or the gate by any route | face_ness, face_seed and face_load source; Z2 |

Z1 also explains the `theta_slow_shift` row. Shifting theta[2] by 2.0 changes per-node energy only through the integrator's step sizes, at or below the floor from every start (6.03e-05, 3.05e-03, 6.04e-05).

**Observation, not a change.** The kernel's fixed RTOL is 1e-05. From `colder`, the measured floor of the EMA is 6.48e-04 across all probes and 1.66e-04 from RK45 at rtol 1e-8 alone, both above RTOL and above LIVE_WEAK. The receipt tolerances use RTOL as their floor. That is recorded here as an observation only. The constants and the gate semantics are owner calls.

**Fail closed.** `--verify` exits 1 in each of these cases:
- the record is unreadable or not canonical, or its kernel sha256 or kernel constants differ from `coherence_pump.py`
- the declared starts, floor probes, margin, observables or switch list differ
- a floor is not the largest probe change
- a recorded class differs from the rule, or a structural-zero cell is not reported as `structural-zero`
- the read/drive map or the structural zeros differ from a fresh reading of the kernel source
- the direct holonomy mean rate is not zero to rounding
- the observation, summary or uncovered stages differ
- a row is closed or the bound differs from 100000

The negative-control record `pack_side/negative_control_record.json` declares a control for C32. It relabels a below-floor cell (`colder`, `theta_mid_shift`, `node_E`, change 6.84e-02 at floor 1.44e-01) from noise to LIVE in a temporary copy, and `kernel_liveness_record.py --verify` exits 1.

**Verdict.** Every switch is classified against a measured floor. No below-floor change and no structural zero is promoted to WEAK or LIVE. Every row stays open; closed is never certified.

**Uncovered stages.** Listed beside the verdict (8):

| Stage | Why it is not covered |
|---|---|
| kernel_runs_not_repeated_by_verify | --verify reads the stored deltas; repeating the runs needs numpy and scipy (--recompute) |
| float_reproducibility_across_builds | values are recorded with the numpy and scipy versions named in the record; other builds may differ in late digits |
| integrator_gate_timing | the gate the integrator uses can switch at trial steps; the replayed gate fraction is the time-ordered replay readout; gate timing is left to a separate record |
| floor_probe_coverage | the floor is the spread over the declared tolerance ladder and three other methods only; a structural zero can still measure above it |
| published_starts_only | cold, colder and hot from the kernel's own start functions; other starts are not tried |
| default_graph_only | the default cycle graph; --graph stays UNREPLAYED |
| switch_magnitudes | each switch is set to zero or shifted once; no sweep |
| receipt_keys | no receipt key is added or read beyond mbcad.receipt.v0 readouts |

**Separate check.** `pack_side/verify_pack_computations.py` (section `kernel-liveness`, claim C32) does the following:
- It recomputes every floor, measured class, final class and summary count from the stored changes with its own code.
- It reads the kernel source as text, without importing it, and derives the structural zeros itself. Those are where theta[2] is read, which index holonomy reads, that the gate reads only np.mean(E), that the skew part of the default cycle has column sums exactly 0 (in integers), and the ness formula and masks.
- It requires the record to be canonical and the target's printed counts to match.
- It relabels a below-floor cell and requires both itself and the target to reject the copy.

It also runs `kernel_liveness_record.py --spot-rerun`, which reruns the kernel for a spot set chosen by a fixed rule declared in the script. For each start, and for each class that is not empty from that start, taken in the order LIVE, WEAK, noise, zero and structural-zero, the spot cell is the first cell of that class in canonical order: switches in the declared order of the Switches list, then observables in the order node_E, mean_E, ema, load_E, contain_E and replayed gate fraction. Only the 234 switch cells are in the rule; the auxiliary pair is not. The earlier spot cells are kept: the holonomy cells from `cold`, `colder` and `hot`, theta[2] +2.0 from `cold` and clock coupling off from `cold`. The rule gives 11 class cells:

| Start | LIVE | WEAK | noise | zero | structural-zero |
|---|---|---|---|---|---|
| cold | holonomy, node_E | none | none | holonomy, replayed gate fraction | theta_slow_shift, node_E |
| colder | ness, mean_E | holonomy, node_E | theta_mid_shift, node_E | holonomy, replayed gate fraction | theta_slow_shift, node_E |
| hot | holonomy, node_E | none | none | holonomy, replayed gate fraction | theta_slow_shift, node_E |

The switch of each spot cell is rerun from its start, so 9 switch runs cover the spot set: holonomy, clock coupling and theta_slow_shift from `cold`; holonomy, ness, theta_mid_shift and theta_slow_shift from `colder`; holonomy and theta_slow_shift from `hot`. Each fresh change is compared with the stored delta of every observable of that switch, and the cell fails if the gap is above the stored floor of that start and observable. A stored delta of one of those 9 rerun switches that was moved by hand by more than its floor, even with its classes and summary updated to match, is caught here. The tests move the stored delta of the spot cells of each class in turn and require the spot rerun to fail. Cells outside the spot set are caught only by `--recompute`, and so is an edit that stays within the floor of its start and observable. The spot rerun of `pack_side/verify_pack_computations.py` is not independent: it runs `kernel_liveness_record.py --spot-rerun` as a subprocess, so the kernel driver is shared. It still drives the real kernel, and any change to that script shows in the diff. Without numpy or scipy the spot rerun exits 2 and is reported as unavailable, not as a pass.

**Kernel spot rerun in the claim audit.** After its own checks, `pack_side/claim_recheck_audit.py` runs `kernel_liveness_record.py --spot-rerun` for C32.
- Exit 0 with `spot rerun: ok`: the spot rerun passed, and C32 keeps the status of its other checks.
- Exit 1, or any other result: C32 is failed and falsified.
- Exit 2 with the unavailable marker, which is what happens under a Python without numpy or scipy: C32 is reported as `unavailable` with kill status `not-checked`, never as passed. The audit summary then counts passed 22, unavailable 1 and not-checked 10, instead of passed 23 and not-checked 9. The audit stays ok because no row failed, and the unavailable row is listed separately and is not counted as passed. With numpy and scipy the counts are unchanged: passed 23, unavailable 0, not-checked 9.

The stored stdout markers of C32 include the printed cold holonomy line and the printed summary counts, so the doctored cold holonomy delta is already rejected by the marker comparison once its class and counts are updated. The spot rerun adds a check that does not depend on those markers: it compares the stored deltas themselves with fresh kernel runs, for the colder and hot holonomy cells as well.

**Re-check.** From `pack_side/`, run `python -m unittest test_kernel_liveness_record`, `python3 kernel_liveness_record.py --verify` and `python3 verify_pack_computations.py --kernel-liveness` and `python3 kernel_liveness_record.py --spot-rerun`. With numpy and scipy, `python3 kernel_liveness_record.py --recompute` repeats the runs. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
