# Residual dual-order note (pack-side only)

Pack-side utility and commentary: `pack_side/residual_dual_order.py`, with tests in `pack_side/test_residual_dual_order.py`. It is a utility, not a neighbor.

**Empirical sheet (observations only).** Input: a finite configuration and a documented deterministic step rule. Output: the exact tail length \(\mu\) (preperiod), the minimal cycle length \(\lambda\) (period), the cycle states (or their count when large), and an optional dual reading supplied by the caller. If `max_steps` rule applications do not reach a repeated state, the result is `closed=False` with `period=None`. It never guesses. It does not import the kernel or the stepper.

**Cut.** The executable orbit of a declared rule from a declared start is cut from any narrative reading of the cycle. The orbit is computed. A story told about the cycle is not.

**Residual that remains.** The computed pair \((\mu, \lambda)\) for the declared rule and start, nothing more. A dual reading (factorization of \(\lambda\), the split of steps into tail and cycle, or the word of observable labels per step) follows from the orbit by an exact rewrite. It is arithmetic by construction (L6) and carries no independent residual.

Worked examples (computed by running the module; re-checked by the tests):

| Rule and start | \(\mu\) | \(\lambda\) |
|---|---|---|
| Bulgarian solitaire, n=6, start (6) (fixed point (3,2,1)) | 3 | 1 |
| Bulgarian solitaire, n=7, start (7) | 3 | 4 |
| \(x \mapsto 2x \bmod 243\), start 1 | 0 | 162 |
| Five-arm rotation, arm \(\mapsto\) arm + 1 mod 5 (72° per step) | 0 | 5 |
| Ducci map on (1, 2, 3, 4) (reaches (0, 0, 0, 0)) | 5 | 1 |

**Overlay quarantine.** Dual readings beyond arithmetic, such as labor-hour or holographic, stay overlay and are not computed here. The 243 = 3^5 example shares a number family with the owner's diagram stub. That is a coincidence of labels (L5), not an adjacency, and a property recorded on one side is not read onto the other. The five-arm example shares the count 5 with the diagram sheets and is the same kind of label tie.

**Re-check.** From `pack_side/`, run `python -m unittest test_residual_dual_order` and `python residual_dual_order.py`. Every stated value must reproduce.

**Adjacency (L4).** None named. `neighbors.md` at 966b122 has no entry on finite orbits, snapback or periods of a deterministic map; entries that mention orbits, cycles or returns concern other objects (for example optical return, limit cycles in open quantum systems, loops in semantic frames, synchronizing automata).

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.

**Budget status.** When `max_steps` rule applications do not reach a repeated state, the result keeps `closed=False` with `period=None`, and also carries `status="not_closed_within_budget"`, `budget_exhausted=True`, `steps_taken` (the number of rule applications performed, the same value as `steps`), and `max_steps` (the limit the run was given). A closed result carries `status="closed"`, `budget_exhausted=False`, and the same two counts. `not_closed_within_budget` says only that no repeat was observed within the step limit. It is not a statement that the orbit does not close. The status `"not_closed"` is reserved for a structural non-closure result and is never returned, because a finite step limit cannot show that an orbit never repeats. The existing fields keep their meaning, so callers that read `closed` are unchanged. The fail-closed demo line now ends with `status=not_closed_within_budget`.

**Step-limit independence record.** From `pack_side/`, `python3 residual_dual_order.py --step-limit-independence` (add `--json` for the record) checks every worked example. The record carries the format label `pack-side.step-limit-independence.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`. For each example the record gives the smallest step limit at which the orbit closes, `min_closing_steps`, which equals preperiod + period because the first repeat is observed on application number preperiod + period. It checks that `max_steps = min_closing_steps - 1` returns `closed=False`, `budget_exhausted=True`, and `status="not_closed_within_budget"`, and that `max_steps = min_closing_steps` closes. It then re-runs at `min_closing_steps`, `2 * min_closing_steps`, `max(16, 4 * min_closing_steps)`, and `1000`, and checks that (preperiod, period) and the SHA-256 of the closure orbit (the distinct states in visit order, tail first, then one cycle) are the same at every one of those limits.

| Rule and start | \(\mu\) | \(\lambda\) | `min_closing_steps` | `min_closing_steps - 1` | Limits re-run | Invariant | Closure orbit sha256 |
|---|---|---|---|---|---|---|---|
| Bulgarian solitaire, n=6, start (6) | 3 | 1 | 4 | `not_closed_within_budget` | 4, 8, 16, 1000 | yes | 1daa80a40c65 |
| Bulgarian solitaire, n=7, start (7) | 3 | 4 | 7 | `not_closed_within_budget` | 7, 14, 28, 1000 | yes | 640925fae62b |
| \(x \mapsto 2x \bmod 243\), start 1 | 0 | 162 | 162 | `not_closed_within_budget` | 162, 324, 648, 1000 | yes | a90d3db87c97 |
| Five-arm rotation, arm \(\mapsto\) arm + 1 mod 5 | 0 | 5 | 5 | `not_closed_within_budget` | 5, 10, 20, 1000 | yes | 7f2c5f390b0c |
| Ducci map on (1, 2, 3, 4) | 5 | 1 | 6 | `not_closed_within_budget` | 6, 12, 24, 1000 | yes | 42b6c6b1756c |

**Predicted closing bound.** The record extends C01: before any worked example runs, `residual_dual_order.py --step-limit-independence` derives `predicted_closing_bound`, an upper bound on preperiod + period, from each example's declared rule and start. The same declaration runs the example. The bound is the number of states in a finite set that contains the start and that the declared rule maps into itself; every reachable state lies in that set. If the declared rule names a tighter bound, the size of that invariant subset is used instead. No bound is read from a caller: the command accepts no bound argument. Each row prints its declared rule, start, predicted bound, and derivation, so a reader who never sees the stepper can recount the bound and compare it with the recorded `min_closing_steps`.

| Rule and start | Predicted closing bound | Derivation before the run | `min_closing_steps` | Prediction |
|---|---:|---|---:|---|
| Bulgarian solitaire, n=6, start (6) | 11 | p(6) = 11 integer partitions of 6 | 4 | not-yet-falsified |
| Bulgarian solitaire, n=7, start (7) | 15 | p(7) = 15 integer partitions of 7 | 7 | not-yet-falsified |
| \(x \mapsto 2x \bmod 243\), start 1 | 243 | 243 residues modulo 243 | 162 | not-yet-falsified |
| Five-arm rotation, arm \(\mapsto\) arm + 1 mod 5 | 5 | 5 residues modulo 5 | 5 | not-yet-falsified |
| Ducci map on (1, 2, 3, 4) | 625 | (4 + 1)^4 = 625 tuples with entries in 0..4 | 6 | not-yet-falsified |

A declared rule may name a tighter bound: `gcd-class` for modular multiplication by a multiplier coprime to the modulus (residues with the same gcd as the start), `additive-subgroup` for modular addition (modulus / gcd of the increment and the modulus), and `difference-range` for the Ducci map (every entry after the first step is at most the difference between the largest and smallest starting entries, with the start itself counted once). The five worked examples use the finite state space and name no tighter bound.

After the run, each row checks `min_closing_steps` ≤ `predicted_closing_bound`. Equality is within the bound. If the observed value is larger, or if no bound or no closure was obtained, the row is `falsified`, its `ok` and the record's `ok` are false, and the command exits 1. Otherwise the row is `not-yet-falsified`. The current record gives 5/5 not-yet-falsified, 0 falsified. An observation within the bound does not end the check: closed is never certified. This bound is on the orbit itself; it gives no bound on a dual reading, which remains exact arithmetic with no independent residual. This extension is a digest-linked spec change of C01 in `pack_side/preregistered_checks.json`. The recorded C01 negative control changes the first start from (6,) to (5,) in a temporary copy; that orbit gives (preperiod, period) (2, 3) with predicted closing bound 7, both commands still exit 0, and the check rejects the copy because expected markers are missing. Replacing each derived bound by 0 is a unit test in `pack_side/test_step_limit_independence.py`, where every row must be falsified and the record rejected.

The separate verifier `pack_side/verify_pack_computations.py` recomputes this record with its own Floyd tortoise-and-hare cycle detection and recomputes each predicted closing bound with its own standard library counting, then compares them with the printed JSON, as part of its orbit section (C01). The tests for the record are in `pack_side/test_step_limit_independence.py`. Invariance across these limits is a property of the five worked examples under the limits listed; it is not a statement about other rules or starts. Internal consistency only.
