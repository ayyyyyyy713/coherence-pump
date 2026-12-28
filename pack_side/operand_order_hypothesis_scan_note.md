# Operand-order / unstated-hypothesis scan note (pack-side only)

Pack-side utility and commentary: `pack_side/operand_order_hypothesis_scan.py`, with tests in `pack_side/test_operand_order_hypothesis_scan.py`. It is a utility, not a neighbor. It lists the declared parameters each pack-side residual record depends on (bound, dynamic columns, rule order, recorded prefix baselines, step limit) next to the record, and recomputes the record under probe values so a hidden dependency is visible. The open-row family partition of the 136 ledger changes with the declared bound, so the scan is not vacuous. It writes nothing. It closes no open row, changes neither the rule set nor the declared bound (100000), modifies no receipt, and reruns no solver. Closed is never certified.

**Scope.** Input: the 136 ledger, the six recorded receipts, and the declared rule sets. Output: a deterministic record (format label `pack-side.operand-order-hypothesis-scan.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. `--verify` also checks the scan findings and that `uncovered_stages` is present. A missing or malformed input fails closed with exit 1 and no partial record. Probe values are scan inputs, not new declared parameters.

**Cut.** The scan does not close open rows, change the rule set or bound, or certify uncovered stages. Closed is never certified.

**Declared parameters by record.**

| Record | Declared parameters |
|---|---|
| residual_ledger.py | (none) |
| residual_dual_order.py | step limit |
| residual_dual_specialize.py (ledger) | bound, dynamic columns, rule order |
| residual_dual_specialize.py (receipts) | dynamic columns, rule order |
| open_row_residual_structure.py | bound, rule order |
| prefix_baseline_attribution.py | bound, rule order, recorded prefix baselines |
| second_pass_specialization.py | bound, rule order |
| recorded_receipt_residual.py | rule order, soft threshold 0.15 |

**Bound probes.** At the declared bound 100000 the ledger has 41 closed and 56 open. The open-row family partition changes with the bound:

| Bound | closed | open | open by family |
|---|---|---|---|
| 50000 | 34 | 63 | mod3-tseitin/unbalanced 4, random3sat/4.26 23, suffix/drop-clause 12, suffix/flip-literal 12, suffix/rename-to-fresh 12 |
| 100000 | 41 | 56 | mod3-tseitin/unbalanced 4, random3sat/4.26 22, suffix/drop-clause 10, suffix/flip-literal 10, suffix/rename-to-fresh 10 |
| 200000 | 60 | 37 | mod3-tseitin/unbalanced 1, random3sat/4.26 18, suffix/drop-clause 6, suffix/flip-literal 6, suffix/rename-to-fresh 6 |
| 1000000 | 75 | 22 | mod3-tseitin/unbalanced 1, random3sat/4.26 15, suffix/drop-clause 2, suffix/flip-literal 2, suffix/rename-to-fresh 2 |

Prefix-baseline attribution of the 36 perturbed-suffix rows also changes with the bound: at 100000, prefix_attributed 18, prefix_plus_suffix_excess 12, closed 6; at 50000, 18 / 18 / 0; at 200000, 6 / 12 / 18; at 1000000, 0 / 6 / 30.

**Dynamic-column probes.** Treating one ledger column as unknown: agree, status, path, or fallback_charge leaves 0 closed and 97 open; det_resolution, det_binary, or det_local leaves 25 closed and 72 open; family leaves the declared partition, 41 closed and 56 open. On the receipts, thesis, SINK, or success leaves 0 closed and 6 open; pump_live, load_final, or R_event_gate leaves 6 closed.

**Rule-order probes.** Rule order is the operand-order analogue: clauses are tried in declared order, and first match decides. All 5040 orders of the 7 ledger clauses give the same closed set (1 distinct closed set), but 4 distinct closed-by attributions, and 3360 orders credit a different clause on at least one row. All 720 orders of the 6 receipt clauses give the same closed set, 4 distinct closed-by attributions, and 480 orders credit a different clause on at least one row. The closed set does not depend on rule order here; which clause is credited can.

**Verdict.** The open-row partition depends on the declared bound and on dynamic columns; rule order leaves the closed set unchanged on both rule sets but can change which clause is credited with closing a row.

**Separate check.** `pack_side/verify_pack_computations.py` recomputes the same scan from the ledger and the receipts with its own standard-library implementation and compares it with the JSON printed by `operand_order_hypothesis_scan.py` (section `operand-order`, claim C26). It imports none of the target scripts. Agreement is internal consistency.

**Uncovered stages.** Listed beside the verdict (8):

| Stage | Why it is not covered |
|---|---|
| ledger_csv_reading | the ledger CSV is read before any record is recomputed |
| receipt_file_reading | the recorded receipts are read as JSON lines before any record is recomputed |
| rule_table_parsing | both rule sets are restated here as declared tables |
| probe_selection | only the listed bound, dynamic-column, and rule-order probes are tried |
| orbit_step_limit_record | the step-limit parameter of residual_dual_order.py is listed but not probed here |
| python_runtime_and_stdlib | the evaluation runs on the Python interpreter and standard library |
| report_rendering | the text and JSON rendering of this record is not compared |
| upstream_solver_execution | the solver that produced the ledger rows is not rerun or checked here |

**Re-check.** From `pack_side/`, run `python -m unittest test_operand_order_hypothesis_scan`, `python3 operand_order_hypothesis_scan.py`, `python3 operand_order_hypothesis_scan.py --json`, `python3 operand_order_hypothesis_scan.py --verify`, and `python3 verify_pack_computations.py --operand-order`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
