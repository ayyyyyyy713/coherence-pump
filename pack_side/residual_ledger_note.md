# Residual-ledger note (pack-side only)

Pack-side utility and commentary: `pack_side/residual_ledger.py`, with tests in `pack_side/test_residual_ledger.py`. It is a utility, not a neighbor. It is a reader of a recorded ledger, not a certificate. Neighbor 136 has no certificates. `residual_state` is never "certified".

**Empirical sheet (observations only).** Input: a `harness/136/ledger.csv` with the documented header (`instance`, `family`, `vars`, `clauses`, `oracle`, `solver`, `agree`, `path`, `fallback_charge`, `det_binary`, `det_local`, `det_pair`, `det_affine`, `det_resolution`, `solver_ms`, `status`). Output: a frozen summary of agreement (mismatch count and instance names), per-family row counts, path counts, fallback-charge stats (count of rows with charge > 0, and min, max and sum over all rows in the family), detector hit counts, and status counts; a `residual_state` of `executable-slice`, `mismatch`, or `absent`; and a compare of two ledgers on every column except `solver_ms`. `solver_ms` is wall-clock time. It is reported separately, marked non-residual, and never folded into residual statistics. An unknown or missing column fails closed with no partial result. The reader does not import the kernel or the stepper.

**Cut.** The recorded ledger (97 generated instances of at most 60 variables, seed 136, solver path and fallback charge on each, agreement with an independent DPLL oracle) is cut from the preprint's overlay claim about the procedure at large. The ledger is a present-day measurement of those instances. The overlay claim is not evidence and is not used here.

**Residual that remains.** Per-family fallback counts and charges on the 97 recorded instances only, and no claim beyond them. Computed by this reader on the ledger at 966b122 (the residual columns are identical to the pre-re-pin ledger at 6bcb562; only `solver_ms` differs, on 68 of 97 rows). Agreement is 97/97. `residual_state` is `executable-slice`. Charge is a count of reserved clause-list scans, not a node count. Status is `ok` on all 97 rows.

| Family | n | paths | fallback charge > 0 | charge min / max / sum | detector hits |
|---|---|---|---|---|---|
| suffix/intact | 6 | polynomial/pre-branch 6 | 0 | 0 / 0 / 0 | det_resolution 6 |
| suffix/flip-literal | 12 | exponential-fallback 12 | 12 | 92815 / 3779737 / 11262272 | none |
| suffix/drop-clause | 12 | exponential-fallback 12 | 12 | 86487 / 3763043 / 11144410 | none |
| suffix/rename-to-fresh | 12 | exponential-fallback 12 | 12 | 91601 / 3750003 / 11099488 | none |
| suffix/not-at-end | 6 | polynomial/pre-branch 6 | 0 | 0 / 0 / 0 | det_resolution 6 |
| random3sat/4.26 | 25 | exponential-fallback 25 | 25 | 23507 / 102030113 / 206054459 | none |
| mod3-tseitin/balanced | 12 | exponential-fallback 6, polynomial/pre-branch 6 | 6 | 0 / 23879 / 55698 | det_binary 6 |
| mod3-tseitin/unbalanced | 12 | polynomial/pre-branch 7, exponential-fallback 5 | 5 | 0 / 1593607 / 2042641 | det_binary 7 |

Totals: fallback charge > 0 on 72 of 97 rows; charge min 0, max 102030113, sum 241658968. Paths: polynomial/pre-branch 25, exponential-fallback 72. Detector hits: det_binary 13, det_resolution 12, the other three 0. Of the 24 MOD3-Tseitin rows, 13 took the pre-branch path and 11 the exponential fallback.

**Overlay quarantine.** The preprint's title-level claim about the procedure stays overlay and is not cited as evidence. This reader does not write certificates, does not close the 136 residual, and does not speak past the 97 recorded instances.

**Re-check.** Rerun the harness (`python3 harness.py` in `harness/136/`), then rerun this reader: from `pack_side/`, `python -m unittest test_residual_ledger` and `python3 residual_ledger.py [--compare other.csv]`. A residual-identical re-pin differs only in `solver_ms`.

**Adjacency (L4).** Neighbor 136 only. It is present in `neighbors.md` at 966b122, and this reads its ledger at `harness/136/ledger.csv`.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
