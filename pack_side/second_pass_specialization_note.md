# Second-pass specialization note (pack-side only)

Pack-side utility and commentary: `pack_side/second_pass_specialization.py`, with tests in `pack_side/test_second_pass_specialization.py`. It is a utility, not a neighbor. It applies the specializer of `residual_dual_specialize.py` to its own ordered first-match rule sets: `ledger_136_rules(100000)` on `harness/136/ledger.csv` and `receipt_v0_rules()` on `receipts_v0_recorded.jsonl`. It writes nothing. It closes no open row, changes neither rule set nor the declared bound, modifies no receipt, and reruns no solver. "open" means the declared rule set does not settle the row. Closed is never certified.

**Scope.** Input: the 136 ledger, the six recorded receipts, and the two declared rule sets. Output: a deterministic record (format label `pack-side.second-pass-specialization.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. `--verify` also checks the fixpoint, the equivalence records, and that `uncovered_stages` is present. A missing or malformed input fails closed with exit 1 and no partial report.

**Cut.** The report does not close open rows, change the rule set or bound, or certify uncovered stages. Closed is never certified. The equivalence records compare two rule sets on the recorded inputs only.

**Second-pass self-application.** Pass 1 specializes each original rule set on its data and reads the specializer's own residual. The specialized residual rule set keeps the clauses that decided at least one row (active) and drops the shadowed and unmatched clauses, in the original order. Pass 2 specializes that residual rule set on the same data.

| Rule set | original clauses | pass 1 active | pass 1 shadowed | pass 1 unmatched | specialized residual rule set | pass 2 active | pass 2 shadowed | pass 2 unmatched | fixpoint |
|---|---|---|---|---|---|---|---|---|---|
| ledger_136_rules(100000) | 7 | 2 (close-pre-branch-exit, close-charge-within-bound) | 2 (close-resolution-detector, close-binary-detector) | 3 (hold-oracle-disagreement, hold-status-not-ok, close-local-detector) | 2 | 2 | 0 | 0 | yes |
| receipt_v0_rules() | 6 | 2 (close-deferred-holonomy-withheld, close-live-empty-sink) | 1 (close-native-event-record) | 3 (hold-run-not-successful, close-pump-live, hold-load-above-soft-threshold) | 2 | 2 | 0 | 0 | yes |

Pass 2 changes nothing: on both rule sets the pass-2 residual rule set equals the pass-1 residual rule set, and the pass-2 usage residual (shadowed, unmatched) is empty. The second pass is a fixpoint. The pass-1 usage residual is the same as the existing specializer-residual record (ledger: shadowed close-resolution-detector, close-binary-detector; unmatched hold-oracle-disagreement, hold-status-not-ok, close-local-detector; receipts: shadowed close-native-event-record; unmatched hold-run-not-successful, close-pump-live, hold-load-above-soft-threshold).

**Equivalence records.** The original rule set and the specialized residual rule set are compared on every row.

| Input | rows | equivalent | mismatches | counts original | counts specialized | byte-identical classification |
|---|---|---|---|---|---|---|
| harness/136/ledger.csv | 97 | 97/97 | 0 | closed 41, held 0, open 56 | closed 41, held 0, open 56 | yes |
| receipts_v0_recorded.jsonl | 6 | 6/6 | 0 | closed 6, held 0, open 0 | closed 6, held 0, open 0 | yes |

On every row the outcome, the deciding clause (or the empty residual program), and the per-row classification are identical, and the closed/held/open counts are identical. Mismatches: 0.

**Lockstep independent check.** `pack_side/verify_pack_computations.py` re-specializes both rule sets from its own standalone standard-library implementation, checks the pass-1 to pass-2 fixpoint and the row-by-row equivalence on all 97 ledger rows and 6 recorded receipts, and compares its derivation step by step with the JSON printed by `second_pass_specialization.py` (section `second-pass`, claim C24). It imports none of the target scripts. Agreement is internal consistency.

**Uncovered stages.** Listed beside the equivalence verdict (6):

| Stage | Why it is not covered |
|---|---|
| ledger_csv_reading | the ledger CSV is read by residual_ledger.load_ledger before either rule set runs |
| receipt_file_reading | the recorded receipts are read by residual_dual_specialize.load_receipts |
| rule_table_parsing | both rule sets are built in Python by ledger_136_rules and receipt_v0_rules |
| python_runtime_and_stdlib | both evaluations run on the same Python interpreter and standard library |
| report_rendering | the text and JSON rendering of this record is not compared |
| upstream_solver_execution | the solver that produced the ledger rows is not rerun or checked here |

**Re-check.** From `pack_side/`, run `python -m unittest test_second_pass_specialization`, `python3 second_pass_specialization.py`, `python3 second_pass_specialization.py --json`, `python3 second_pass_specialization.py --verify`, and `python3 verify_pack_computations.py --second-pass`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
