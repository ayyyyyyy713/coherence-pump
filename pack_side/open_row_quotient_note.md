# Open-row quotient note (pack-side only)

Pack-side utility and commentary: `pack_side/open_row_quotient.py`, with tests in `pack_side/test_open_row_quotient.py`. It is a utility, not a neighbor. It partitions the rows of `harness/136/ledger.csv` left open by `ledger_136_rules(100000)`. Open perturbed-suffix rows are grouped by prefix-only baseline charge only when their fallback charge equals the recorded prefix-only baseline charge in `pack_side/prefix_baseline_attribution.py`. Every other open row is a singleton in a named residual. This is grouping by prefix-only baseline charge, not formula equivalence.

**Scope.** Input: the 136 ledger and three of the six recorded prefix-only baseline charges. Output: a deterministic record (format label `pack-side.open-row-quotient.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. `--verify` checks the partition against the counts below. The record carries SHA-256 digests of the residual input columns, excluding wall-clock timing, and of the partition.

**Cut.** Every row in the partition stays open. The record closes no open row, changes neither the rule set nor the declared bound (100000), and reruns no solver. Closed is never certified.

**Result.** The ledger has 97 rows: 41 closed, 0 held, and 56 open. The 56 open rows form 41 groups: 3 prefix charge classes covering 18 rows, and 38 singleton groups.

| Prefix charge class | Recorded charge | Open rows | Charge sum over members |
|---|---|---|---|
| prefix-only-n20-ov0 | 167659 | 6 | 1005954 |
| prefix-only-n30-ov0 | 156292 | 6 | 937752 |
| prefix-only-n40-ov0 | 441800 | 6 | 2650800 |

Each prefix charge class holds two flip-literal rows, two drop-clause rows, and two rename-to-fresh rows. Three equal-charge pairs among the open rows were deliberately left as singletons: 993091 (`suffix-flip-n30-ov4-0`, `suffix-flip-n30-ov4-1`), 983105 (`suffix-drop-n30-ov4-1`, `suffix-rename-n30-ov4-1`), and 3746963 (`suffix-drop-n40-ov4-0`, `suffix-rename-n40-ov4-0`).

**Named residual.** The 38 rows left outside the prefix charge classes:

| Named residual | Open rows | SAT | UNSAT | Charge sum |
|---|---|---|---|---|
| ov4 excess-charge suffix rows | 12 | 0 | 12 | 28362454 |
| random3sat/4.26 | 22 | 10 | 12 | 205908526 |
| mod3-tseitin/unbalanced | 4 | 0 | 4 | 2033110 |

The 12 ov4 excess-charge suffix rows are 6 n30-ov4 and 6 n40-ov4. The full set of 56 open rows carries charge sum 240898596, and every one of them appears in exactly one group.

**Fail closed.** The script exits 1 with no partial report if the ledger is missing or malformed, if an open row cannot be placed in a group, or if the groups are not a partition of the open rows. With `--verify`, it also exits 1 if the counts, prefix classes, named residual, or random3sat/4.26 verdicts differ from those stated here. The negative-control record `pack_side/negative_control_record.json` also declares a control for C29: it sets the fallback charge of `suffix-flip-n20-ov0-0` to 1 in a temporary copy, and `open_row_quotient.py --verify` exits 1. The separate verifier changes the charge of `suffix-flip-n20-ov0-0` by 1 in a temporary copy and requires `--verify` to reject that copy with no output on stdout.

**Verdict.** Open rows are partitioned by prefix-only baseline charge; this is grouping by prefix-only baseline charge, not formula equivalence. Every row in the partition stays open; closed is never certified.

**Uncovered stages.** Listed beside the verdict (5):

| Stage | Why it is not covered |
|---|---|
| formula_equivalence | equal recorded charges do not show that two formulas are equivalent |
| prefix_baseline_measurement | the prefix-only baseline charges are taken as recorded; no solver is rerun |
| residual_structure | the remaining 38 open rows are named residual singletons and are not further grouped |
| other_bounds | the partition is computed only for the declared bound 100000 |
| report_rendering | the text and JSON rendering of this record is not compared by this script |

**Separate check.** `pack_side/verify_pack_computations.py` recomputes the quotient from `harness/136/ledger.csv`, its own copy of the ledger rule-set spec, and its own copy of the recorded baselines, and compares the result with the JSON printed by `open_row_quotient.py` (section `open-row-quotient`, claim C29). It imports none of the target scripts. Agreement is internal consistency.

**Re-check.** From `pack_side/`, run `python -m unittest test_open_row_quotient`, `python3 open_row_quotient.py`, `python3 open_row_quotient.py --json`, `python3 open_row_quotient.py --verify`, and `python3 verify_pack_computations.py --open-row-quotient`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
