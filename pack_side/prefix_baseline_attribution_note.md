# Prefix-baseline attribution note (pack-side only)

Pack-side utility and commentary: `pack_side/prefix_baseline_attribution.py`, with tests in `pack_side/test_prefix_baseline_attribution.py`. It is a utility, not a neighbor. It reads `harness/136/ledger.csv` through `residual_ledger.load_ledger`, takes the open/closed classification of `residual_dual_specialize.specialize_ledger` with the declared rule set `ledger_136_rules(100000)` (the same classification as the open-row residual structure report), sets each perturbed-suffix row beside the recorded fallback charge of its prefix alone, and writes nothing. It closes no row, and it changes neither the rule set nor the declared bound. "open" means the declared rule set does not settle the row. Closed is never certified.

**Scope.** Input: the 136 ledger and the six prefix-only baseline runs recorded on 2026-12-08 at zizorobotics/pvsnp @ 070b971, embedded in the script. Output: a deterministic record (format label `pack-side.prefix-baseline-attribution.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. A missing or malformed ledger, or a suffix row with no baseline, fails closed with exit 1 and no partial report.

**Cut.** The baseline numbers are taken as recorded; no solver was rerun. The report does not close rows, change the rule set or bound, or rerun the solver. The attribution is a reading of recorded charges against recorded baselines, not a measurement of what the solver did inside a run.

**Empirical sheet (observations only).** Computed on `harness/136/ledger.csv`: 97 rows, 41 closed, 0 held, 56 open. The perturbed-suffix rows are the families suffix/flip-literal, suffix/drop-clause and suffix/rename-to-fresh: 36 rows, 30 open and 6 closed. The 30 open suffix rows are part of the 56 open rows.

Prefix-only baselines (recorded 2026-12-08, zizorobotics/pvsnp @ 070b971; taken as recorded):

| Baseline | clauses | oracle | solver | fallback_charge |
|---|---|---|---|---|
| prefix-only-n20-ov0 | 85 | UNSAT | UNSAT | 167659 |
| prefix-only-n20-ov4 | 85 | UNSAT | UNSAT | 54033 |
| prefix-only-n30-ov0 | 128 | SAT | SAT | 156292 |
| prefix-only-n30-ov4 | 128 | UNSAT | UNSAT | 669141 |
| prefix-only-n40-ov0 | 170 | SAT | SAT | 441800 |
| prefix-only-n40-ov4 | 170 | UNSAT | UNSAT | 2771003 |

For each perturbed-suffix row: `diff = row_charge - prefix_baseline_charge`, `ratio = row_charge / prefix_baseline_charge`. Attribution: `prefix_attributed` when the row is open and `diff == 0`; `prefix_plus_suffix_excess` when the row is open and `diff > 0`; `closed` when the row is closed.

| Instance | Group | prefix_baseline_charge | row_charge | diff | ratio | open_or_closed | attribution |
|---|---|---|---|---|---|---|---|
| suffix-flip-n20-ov0-0 | n20-ov0 | 167659 | 167659 | 0 | 1/1 | open | prefix_attributed |
| suffix-drop-n20-ov0-0 | n20-ov0 | 167659 | 167659 | 0 | 1/1 | open | prefix_attributed |
| suffix-rename-n20-ov0-0 | n20-ov0 | 167659 | 167659 | 0 | 1/1 | open | prefix_attributed |
| suffix-flip-n20-ov0-1 | n20-ov0 | 167659 | 167659 | 0 | 1/1 | open | prefix_attributed |
| suffix-drop-n20-ov0-1 | n20-ov0 | 167659 | 167659 | 0 | 1/1 | open | prefix_attributed |
| suffix-rename-n20-ov0-1 | n20-ov0 | 167659 | 167659 | 0 | 1/1 | open | prefix_attributed |
| suffix-flip-n20-ov4-0 | n20-ov4 | 54033 | 92815 | 38782 | 92815/54033 | closed | closed |
| suffix-drop-n20-ov4-0 | n20-ov4 | 54033 | 86487 | 32454 | 28829/18011 | closed | closed |
| suffix-rename-n20-ov4-0 | n20-ov4 | 54033 | 91601 | 37568 | 91601/54033 | closed | closed |
| suffix-flip-n20-ov4-1 | n20-ov4 | 54033 | 92815 | 38782 | 92815/54033 | closed | closed |
| suffix-drop-n20-ov4-1 | n20-ov4 | 54033 | 91601 | 37568 | 91601/54033 | closed | closed |
| suffix-rename-n20-ov4-1 | n20-ov4 | 54033 | 93891 | 39858 | 4471/2573 | closed | closed |
| suffix-flip-n30-ov0-0 | n30-ov0 | 156292 | 156292 | 0 | 1/1 | open | prefix_attributed |
| suffix-drop-n30-ov0-0 | n30-ov0 | 156292 | 156292 | 0 | 1/1 | open | prefix_attributed |
| suffix-rename-n30-ov0-0 | n30-ov0 | 156292 | 156292 | 0 | 1/1 | open | prefix_attributed |
| suffix-flip-n30-ov0-1 | n30-ov0 | 156292 | 156292 | 0 | 1/1 | open | prefix_attributed |
| suffix-drop-n30-ov0-1 | n30-ov0 | 156292 | 156292 | 0 | 1/1 | open | prefix_attributed |
| suffix-rename-n30-ov0-1 | n30-ov0 | 156292 | 156292 | 0 | 1/1 | open | prefix_attributed |
| suffix-flip-n30-ov4-0 | n30-ov4 | 669141 | 993091 | 323950 | 90281/60831 | open | prefix_plus_suffix_excess |
| suffix-drop-n30-ov4-0 | n30-ov4 | 669141 | 941709 | 272568 | 313903/223047 | open | prefix_plus_suffix_excess |
| suffix-rename-n30-ov4-0 | n30-ov4 | 669141 | 902423 | 233282 | 902423/669141 | open | prefix_plus_suffix_excess |
| suffix-flip-n30-ov4-1 | n30-ov4 | 669141 | 993091 | 323950 | 90281/60831 | open | prefix_plus_suffix_excess |
| suffix-drop-n30-ov4-1 | n30-ov4 | 669141 | 983105 | 313964 | 983105/669141 | open | prefix_plus_suffix_excess |
| suffix-rename-n30-ov4-1 | n30-ov4 | 669141 | 983105 | 313964 | 983105/669141 | open | prefix_plus_suffix_excess |
| suffix-flip-n40-ov0-0 | n40-ov0 | 441800 | 441800 | 0 | 1/1 | open | prefix_attributed |
| suffix-drop-n40-ov0-0 | n40-ov0 | 441800 | 441800 | 0 | 1/1 | open | prefix_attributed |
| suffix-rename-n40-ov0-0 | n40-ov0 | 441800 | 441800 | 0 | 1/1 | open | prefix_attributed |
| suffix-flip-n40-ov0-1 | n40-ov0 | 441800 | 441800 | 0 | 1/1 | open | prefix_attributed |
| suffix-drop-n40-ov0-1 | n40-ov0 | 441800 | 441800 | 0 | 1/1 | open | prefix_attributed |
| suffix-rename-n40-ov0-1 | n40-ov0 | 441800 | 441800 | 0 | 1/1 | open | prefix_attributed |
| suffix-flip-n40-ov4-0 | n40-ov4 | 2771003 | 3779221 | 1008218 | 3779221/2771003 | open | prefix_plus_suffix_excess |
| suffix-drop-n40-ov4-0 | n40-ov4 | 2771003 | 3746963 | 975960 | 3746963/2771003 | open | prefix_plus_suffix_excess |
| suffix-rename-n40-ov4-0 | n40-ov4 | 2771003 | 3746963 | 975960 | 3746963/2771003 | open | prefix_plus_suffix_excess |
| suffix-flip-n40-ov4-1 | n40-ov4 | 2771003 | 3779737 | 1008734 | 3779737/2771003 | open | prefix_plus_suffix_excess |
| suffix-drop-n40-ov4-1 | n40-ov4 | 2771003 | 3763043 | 992040 | 3763043/2771003 | open | prefix_plus_suffix_excess |
| suffix-rename-n40-ov4-1 | n40-ov4 | 2771003 | 3750003 | 979000 | 3750003/2771003 | open | prefix_plus_suffix_excess |

**Split of the 30 open suffix rows.** 18 prefix_attributed and 12 prefix_plus_suffix_excess, plus 6 closed suffix rows, 36 in all.

| Group | baseline | rows | open | closed | prefix_attributed | prefix_plus_suffix_excess | diff min | diff max | identical across flip / drop / rename |
|---|---|---|---|---|---|---|---|---|---|
| n20-ov0 | 167659 | 6 | 6 | 0 | 6 | 0 | 0 | 0 | yes |
| n20-ov4 | 54033 | 6 | 0 | 6 | 0 | 0 | 32454 | 39858 | no |
| n30-ov0 | 156292 | 6 | 6 | 0 | 6 | 0 | 0 | 0 | yes |
| n30-ov4 | 669141 | 6 | 6 | 0 | 0 | 6 | 233282 | 323950 | no |
| n40-ov0 | 441800 | 6 | 6 | 0 | 6 | 0 | 0 | 0 | yes |
| n40-ov4 | 2771003 | 6 | 6 | 0 | 0 | 6 | 975960 | 1008734 | no |

The 18 prefix-attributed rows are all ov0: n20-ov0, n30-ov0 and n40-ov0, six each. On each of them the row charge equals the prefix-only charge exactly (diff 0, ratio 1/1), identical across flip, drop and rename, so their open charge is attributable to the prefix, not the suffix edit. The 12 prefix-plus-suffix-excess rows are n30-ov4 and n40-ov4, six each. They sit above the prefix-only charge by a recorded excess of 233282 to 323950 (n30-ov4) and 975960 to 1008734 (n40-ov4), and their ratios run from 902423/669141 (about 1.349) to 90281/60831 (about 1.484). The 6 closed suffix rows are all n20-ov4; their charges (86487 to 93891) are above the n20-ov4 baseline 54033 but within the declared bound 100000, so they are closed and not attributed.

This matches the caveat in `harness/136/README.md`: suffix-family fallback charge is dominated by the prefix when the tail is disjoint (identical charge across perturbations). It holds for the ov0 groups here; the ov4 groups vary with the edit.

**Separate check.** `pack_side/verify_pack_computations.py` recomputes this record from `harness/136/ledger.csv`, its own copy of the ledger rule-set spec, and its own copy of the six recorded baselines, without importing `prefix_baseline_attribution.py`, and compares it with the printed JSON and table (section `prefix-baseline`, claim C23). Agreement is internal consistency.

**Re-check.** From `pack_side/`, run `python -m unittest test_prefix_baseline_attribution`, `python3 prefix_baseline_attribution.py`, `python3 prefix_baseline_attribution.py --json`, and `python3 verify_pack_computations.py --prefix-baseline`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
