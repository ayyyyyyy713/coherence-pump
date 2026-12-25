# Open-row residual structure note (pack-side only)

Pack-side utility and commentary: `pack_side/open_row_residual_structure.py`, with tests in `pack_side/test_open_row_residual_structure.py`. It is a utility, not a neighbor. It reads `harness/136/ledger.csv` through `residual_ledger.load_ledger`, takes the rows left open by `residual_dual_specialize.specialize_ledger` with the declared rule set `ledger_136_rules(100000)`, and writes nothing. It closes no row, and it changes neither the rule set nor the declared bound. "open" means the declared rule set does not settle the row. Closed is never certified.

**Empirical sheet (observations only).** Input: the 136 ledger. Output: a deterministic record (format label `pack-side.open-row-residual-structure.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`) with the open rows partitioned by family, the value of every clause of the rule set on every open row, and the open rows grouped by that tuple of clause values (the reachability signature). `--json` prints the record; without it the script prints a table. A missing or malformed ledger fails closed with exit 1 and no partial report.

Computed on `harness/136/ledger.csv`: 97 rows, 41 closed, 0 held, 56 open. The 56 open rows carry fallback charge 240898596 in total.

| Family | open rows | charge min | charge median | charge max | charge sum | min / bound | max / bound | oracle | path, status, agree, detectors |
|---|---|---|---|---|---|---|---|---|---|
| mod3-tseitin/unbalanced | 4 | 127981 | 155761 | 1593607 | 2033110 | 127981/100000 | 1593607/100000 | UNSAT 4 | exponential-fallback, ok, 1, none |
| random3sat/4.26 | 22 | 102905 | 2751055.5 | 102030113 | 205908526 | 20581/20000 | 102030113/100000 | SAT 10, UNSAT 12 | exponential-fallback, ok, 1, none |
| suffix/drop-clause | 10 | 156292 | 441800 | 3763043 | 10966322 | 39073/25000 | 3763043/100000 | SAT 4, UNSAT 6 | exponential-fallback, ok, 1, none |
| suffix/flip-literal | 10 | 156292 | 441800 | 3779737 | 11076642 | 39073/25000 | 3779737/100000 | SAT 4, UNSAT 6 | exponential-fallback, ok, 1, none |
| suffix/rename-to-fresh | 10 | 156292 | 441800 | 3750003 | 10913996 | 39073/25000 | 3750003/100000 | SAT 4, UNSAT 6 | exponential-fallback, ok, 1, none |

The three suffix families have the same count (10), the same minimum (156292) and the same median (441800); their maxima differ.

**Clause reachability.** On every one of the 56 open rows, every clause of the declared rule set is false:

| Clause | Specializer residual | On the 56 open rows |
|---|---|---|
| hold-oracle-disagreement | unmatched | false 56 |
| hold-status-not-ok | unmatched | false 56 |
| close-pre-branch-exit | decides other rows | false 56 |
| close-resolution-detector | shadowed | false 56 |
| close-binary-detector | shadowed | false 56 |
| close-local-detector | unmatched | false 56 |
| close-charge-within-bound | decides other rows | false 56 |

No unmatched or shadowed clause would have matched on any open row: each stays false there. The residual program of an open row is empty because no clause is true and no clause is unknown (every residual column is known), so there is nothing pending and nothing to decide later. All 56 open rows share one reachability signature, all seven clauses false. The recorded fields that are the same on every open row are `path` = exponential-fallback, `status` = ok, `agree` = 1, and all five detectors zero; the fallback charge is above the declared bound 100000 on every open row (102905 to 102030113). Within this signature the open rows are separated by family and by fallback charge. The two shadowed detector clauses are shadowed elsewhere: their hits are on pre-branch rows already closed by close-pre-branch-exit.

**Separate check.** `pack_side/verify_pack_computations.py` recomputes this record from `harness/136/ledger.csv` and its own copy of the ledger rule-set spec, without importing `open_row_residual_structure.py`, and compares it with the printed JSON and table (section `open-rows`, claim C22). Agreement is internal consistency.

**Re-check.** From `pack_side/`, run `python -m unittest test_open_row_residual_structure`, `python3 open_row_residual_structure.py`, `python3 open_row_residual_structure.py --json`, and `python3 verify_pack_computations.py --open-rows`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
