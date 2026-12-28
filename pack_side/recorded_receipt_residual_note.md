# Recorded-receipt residual note (pack-side only)

Pack-side utility and commentary: `pack_side/recorded_receipt_residual.py`, with tests in `pack_side/test_recorded_receipt_residual.py`. It is a utility, not a neighbor. On the six recorded receipts in `pack_side/receipts_v0_recorded.jsonl`, three clauses of the declared receipt rule set `receipt_v0_rules()` never match: `hold-run-not-successful`, `close-pump-live`, and `hold-load-above-soft-threshold`. For every receipt and each of those clauses, the record lists the fields the clause needs, whether each field is named in `mbcad.receipt.v0`, whether it is present, the recorded value, and the atom value. It writes nothing. It closes no open row, changes neither the rule set nor the bound, modifies no receipt, changes no schema, and reruns no solver. Closed is never certified.

**Scope.** Input: the six recorded receipts and the declared receipt rule set. Output: a deterministic record (format label `pack-side.recorded-receipt-residual.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. `--verify` also checks the recorded counts, the gap counts, and that `uncovered_stages` is present. A missing or malformed input fails closed with exit 1 and no partial record.

**Cut.** Commentary record only; no schema change. The report does not close open rows, change the rule set or bound, or certify uncovered stages. Closed is never certified.

**Receipts.** The six receipts are `cold-live`, `cold-deferred`, `colder-live`, `colder-deferred`, `hot-live`, and `hot-deferred` (receipts sha256 `710ebd2c58e51743a79b8b17ef31aad67fe57329174bf2c89a3f378d945665e0`). All six are closed: `close-deferred-holonomy-withheld` closes 3 and `close-live-empty-sink` closes 3; held 0, open 0. The unmatched clauses are exactly the three named above. `close-native-event-record` is true on 2 receipts but is shadowed by an earlier clause, so it is not unmatched.

**Fields needed.**

| Clause | Atom | Field needed | In schema | Present on receipts |
|---|---|---|---|---|
| hold-run-not-successful | `success == false` | success | yes | 6/6 |
| close-pump-live | `pump_live == true` | pump_live | yes | 6/6 |
| hold-load-above-soft-threshold | `load_final > 0.15` | load_final | yes | 6/6 |

**Per receipt.** On every receipt, `success` is `true` and `pump_live` is `false`, so the first two clauses are false. `load_final` is below 0.15 on every receipt:

| Receipt | closed by | load_final | three clauses |
|---|---|---|---|
| cold-live | close-live-empty-sink | 0.0706879949780541 | false, false, false |
| cold-deferred | close-deferred-holonomy-withheld | 4.076437607852745e-07 | false, false, false |
| colder-live | close-live-empty-sink | 0.05340416642384789 | false, false, false |
| colder-deferred | close-deferred-holonomy-withheld | 1.0603498735118574e-07 | false, false, false |
| hot-live | close-live-empty-sink | 0.06619776848539959 | false, false, false |
| hot-deferred | close-deferred-holonomy-withheld | 3.438217225808067e-07 | false, false, false |

**Gap classification.** Across 18 clause-receipt pairs (3 clauses on 6 receipts), 18/18 are decidable and 18/18 are false. Schema gaps: 0. Recording gaps: 0. Pairs with no absence: 18. The three clauses are unmatched because the recorded values do not satisfy them, not because a needed field is absent. The non-match is neither a schema gap nor a recording gap.

`Qstar` and `center` are schema keys absent on 6/6 recorded receipts. Neither is needed by any of the three clauses, so that absence does not bear on why the three clauses never match. Whether their absence is itself a recording gap is outside this record.

**Verdict.** The three unmatched clauses are decidable on every recorded receipt and false because the recorded values do not satisfy them; no needed field is absent, so the non-match is neither a schema gap nor a recording gap.

**Separate check.** `pack_side/verify_pack_computations.py` recomputes the same record from the receipts with its own standard-library implementation and compares it with the JSON printed by `recorded_receipt_residual.py` (section `recorded-receipt-residual`, claim C25). It imports none of the target scripts. Agreement is internal consistency.

**Uncovered stages.** Listed beside the verdict (7):

| Stage | Why it is not covered |
|---|---|
| receipt_file_reading | the recorded receipts are read as JSON lines before any clause is evaluated |
| receipt_transcription | each recorded receipt is a transcription of a printed kernel receipt, which is not rechecked |
| rule_table_parsing | the receipt rule set is restated here as a declared table |
| schema_text_reading | the schema key list is restated here from receipt.schema.md and the schema text is not parsed |
| python_runtime_and_stdlib | the evaluation runs on the Python interpreter and standard library |
| report_rendering | the text and JSON rendering of this record is not compared |
| upstream_solver_execution | the kernel runs that printed the receipts are not rerun or checked here |

**Re-check.** From `pack_side/`, run `python -m unittest test_recorded_receipt_residual`, `python3 recorded_receipt_residual.py`, `python3 recorded_receipt_residual.py --json`, `python3 recorded_receipt_residual.py --verify`, and `python3 verify_pack_computations.py --recorded-receipt-residual`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
