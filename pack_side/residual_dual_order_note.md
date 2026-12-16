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
