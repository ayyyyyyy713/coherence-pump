# Residual dual-specialization note (pack-side only)

Pack-side utility and commentary: `pack_side/residual_dual_specialize.py`, with tests in `pack_side/test_residual_dual_specialize.py`. It is a utility, not a neighbor. It reads a recorded ledger (through `residual_ledger.load_ledger`) or `mbcad.receipt.v0` receipt dictionaries, and writes nothing. "closed" means the declared rule set settles the row from its known fields. It is never "certified". Neighbor 136 has no certificates.

**Empirical sheet (observations only).** Input: an ordered rule set (named clauses, each a conjunction of atoms `field op value` with verdict `close` or `hold`), a set of records, and a set of fields declared dynamic. Output: two deterministic records with SHA-256 digests over canonical JSON (sorted keys, no spaces, ASCII). (a) The specialized residual: rows closed, held and open, which clause closed or held each, and for every undecided row its residual program (the clauses it still waits on, then the clause that decides it once those are false). (b) The specializer's own residual: clauses that decided no row, split into shadowed (true on some row alone, but an earlier clause always took the row or left it pending) and unmatched (true on no row), clauses left pending with their counts, and clauses on keys outside `mbcad.receipt.v0` (receipt runs only; never evaluated). Atoms are three-valued; a dynamic or absent field is unknown. `solver_ms` is refused as a clause field and as a dynamic field, and never enters a digest. Specializing the residual again with the same known fields returns the same residual; `closure` computes that orbit with `residual_dual_order`. Fail-closed on unknown operators, duplicate or empty clauses, type mismatches, receipts without `thesis`, `y_shape`, `SINK`, `R_event` or with `R_event` other than `DIRTY`. It does not import the kernel or the stepper.

**Cut.** The split a declared rule set makes on recorded fields is cut from any claim about the instances. The rule set and its fallback-charge bound are declared parameters of the run. The bound is not a finding.

**Residual that remains.** Computed by this module on `harness/136/ledger.csv` at dc4020a with `ledger_136_rules(100000)` (seven clauses, rules sha256 `9e570901b6bd…`; input sha256 `077ab07ebdf9…`):

| Run | closed | held | open | residual sha256 | specializer remainder |
|---|---|---|---|---|---|
| all residual columns known | 41 / 97 (close-pre-branch-exit 25, close-charge-within-bound 16) | 0 | 56 | `d63919452f20…` | shadowed: close-resolution-detector, close-binary-detector; unmatched: hold-oracle-disagreement, hold-status-not-ok, close-local-detector; undecidable: none |
| `fallback_charge` dynamic | 0 / 97 | 0 | 97 | `5ae940daaddd…` | undecidable: close-pre-branch-exit 25, close-charge-within-bound 72; shadowed and unmatched as above |

In the first run the 56 open rows are exponential-fallback rows with charge above the bound, and each has an empty residual program (no clause pending, none true). The two detector clauses are shadowed because every detector hit is on a pre-branch row already closed by the clause before them. The two hold clauses are unmatched because agreement is 97/97 and status is `ok` on all rows. Closure: preperiod 1, period 1 (first run); preperiod 0, period 1 (second run); idempotent in both.

Dual reading of the first run (L6: arithmetic by construction on the same split, no independent residual; charge is a count of reserved clause-list scans, not a node count): closed fraction 41/97, residual fraction 56/97; charge on closed rows 760372, on residual rows 240898596, residual share 240898596/241658968.

| Family | closed (charge) | residual (charge) |
|---|---|---|
| suffix/intact | 6 (0) | 0 (0) |
| suffix/flip-literal | 2 (185630) | 10 (11076642) |
| suffix/drop-clause | 2 (178088) | 10 (10966322) |
| suffix/rename-to-fresh | 2 (185492) | 10 (10913996) |
| suffix/not-at-end | 6 (0) | 0 (0) |
| random3sat/4.26 | 3 (145933) | 22 (205908526) |
| mod3-tseitin/balanced | 12 (55698) | 0 (0) |
| mod3-tseitin/unbalanced | 8 (9531) | 4 (2033110) |

**Overlay quarantine.** No rule set for receipts is declared here; receipt specialization is exercised only on auditor-shaped test dictionaries and makes no claim about any receipt. The split does not close the 136 residual and does not speak past the 97 recorded instances. The format label `pack-side.residual-specialize.v0` names this module's output only. It is not a schema.

**Re-check.** From `pack_side/`, run `python -m unittest test_residual_dual_specialize`, then `python3 residual_dual_specialize.py` and `python3 residual_dual_specialize.py --dynamic fallback_charge` (add `--json` for the full JSON records). Every stated value and digest must reproduce. A residual-identical re-pin of the ledger (only `solver_ms` differs) leaves every digest unchanged.

**Adjacency (L4).** Neighbor 136 only, through its ledger at `harness/136/ledger.csv`.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
