# Negative-control record note (pack-side only)

Pack-side utility and commentary: `pack_side/negative_control_record.py`, with the declared controls in `pack_side/negative_control_record.json` and tests in `pack_side/test_negative_control_record.py`. It is a utility, not a neighbor. For every executable audit row it runs the row once with unchanged input and once with one deliberately broken input, and records whether the row's check rejected the broken input. The comparisons use the expectations fixed in `pack_side/preregistered_checks.json`. The split-record controls extend the tamper cases already used by the tests of `pack_side/verify_split_record.py`. All changes are made in temporary copies. It closes no open row, changes neither the rule set nor the declared bound (100000), modifies no tracked input or receipt, and reruns no solver. Closed is never certified.

**Scope.** Input: the 24 executable audit rows C01-C10 and C20-C33, the declared negative controls, the pre-registered expectations, the 136 ledger, and the six recorded receipts. The 9 commentary-only rows have no command and no negative control. Output: a deterministic record (format label `pack-side.negative-control-record.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. `--verify` also states the result of the check. `--check-controls` checks only that every executable audit row has a negative control.

**Cut.** The record does not close open rows, change the rule set or bound, or certify uncovered stages. Closed is never certified. Audit integrity is not theorem truth.

**Result.** There are 24/24 unchanged baselines accepted and 24/24 negative controls rejected. For 18 controls, at least one command exits with a code different from the pre-registered exit code. For 6 controls (C01, C05, C06, C21, C22, C23), the commands keep their pre-registered exit codes, but the row's check rejects the output because an expected marker is missing. C21 itself expects exit 1 because its ledger split record does not match the anchored receipt digests; its negative control is rejected because the printed derivation digest changes. The table lists every control. Each declared control carries a SHA-256 digest, and each run records the SHA-256 of the unchanged input and of the broken input.

| Row | Negative control in a temporary copy | Target | Control exit codes | Outcome |
|---|---|---|---|---|
| C01 | change the starting configuration of the first orbit example from (6,) to (5,) | `pack_side/residual_dual_order.py` | 0 | rejected |
| C02 | remove the fallback_charge column from the ledger | `harness/136/ledger.csv` | 1 | rejected |
| C03 | duplicate the first ledger row | `harness/136/ledger.csv` | 1 | rejected |
| C04 | replace a ledger fallback charge with a non-integer | `harness/136/ledger.csv` | 1 | rejected |
| C05 | remove the first recorded receipt | `pack_side/receipts_v0_recorded.jsonl` | 0 | rejected |
| C06 | invert the success value of the first recorded receipt | `pack_side/receipts_v0_recorded.jsonl` | 0 | rejected |
| C07 | change the first digit of the emitted split record's derivation digest | `SPLIT.json` | 0, 1 | rejected |
| C08 | change the first digit of the emitted split record's input digest | `SPLIT.json` | 0, 1 | rejected |
| C09 | change the first digit of the emitted split record's spec digest | `SPLIT.json` | 0, 1 | rejected |
| C10 | increase the recorded closed-row count in the emitted split record | `SPLIT.json` | 0, 1 | rejected |
| C20 | replace the first recorded receipt with malformed JSON | `pack_side/receipts_v0_recorded.jsonl` | 1 | rejected |
| C21 | change the first digit of the emitted split record's input digest | `SPLIT.json` | 0, 1 | rejected |
| C22 | invert the agreement value of the first ledger row | `harness/136/ledger.csv` | 0 | rejected |
| C23 | change the fallback charge of an open suffix row to 1 | `harness/136/ledger.csv` | 0 | rejected |
| C24 | duplicate the first ledger row | `harness/136/ledger.csv` | 1 | rejected |
| C25 | remove the first recorded receipt | `pack_side/receipts_v0_recorded.jsonl` | 1 | rejected |
| C26 | change the fallback charge of an open suffix row to 1 | `harness/136/ledger.csv` | 1 | rejected |
| C27 | change the first digit of the first stored expectation digest | `pack_side/preregistered_checks.json` | 1 | rejected |
| C28 | remove the negative control declared for C01 | `pack_side/negative_control_record.json` | 1 | rejected |
| C29 | change the fallback charge of an open prefix-attributed suffix row to 1 | `harness/136/ledger.csv` | 1 | rejected |
| C30 | replace the first vertex block of an open unbalanced mod3-tseitin CNF with the preceding charge, balancing the instance | `harness/136/instances/tseitin3-N8-s2-unbalanced.cnf` | 1 | rejected |
| C31 | swap the recorded independence labels of C01 and C02 by changing which of them records the ledger as a shared input | `pack_side/dual_checker_agreement.py` | 1 | rejected |
| C32 | relabel a below-floor cell (colder, theta_mid_shift, node_E) from noise to LIVE in the stored kernel liveness record | `pack_side/kernel_liveness_record.json` | 1 | rejected |
| C33 | set the stored colder gap to 0 in the gate timing record | `pack_side/gate_timing_record.json` | 1 | rejected |

**C28.** The negative control for C28 removes the control declared for C01 and runs `negative_control_record.py --verify`, which fails closed before any row runs. Its unchanged baseline uses `--check-controls --verify`, because rerunning the whole negative-control record would recurse.

**C31.** The negative control for C31 and its unchanged baseline run `dual_checker_agreement.py --control-row --verify`, which applies the agreement procedure to C01 and C02 only. C31 covers C28, so running the whole agreement record from C28 would recurse. The audit row C31 runs the whole agreement record.

**Limit of a marker check.** The split-record verifier `pack_side/verify_split_record.py` itself reports a changed derivation digest as a failure. C21's audit row, however, checks only the exit code and its listed markers; changing only the derivation digest leaves those markers present, so that particular broken input does not make the C21 audit row fail. The recorded C21 control therefore changes the input digest. The recorded expectation of C21 is unchanged.

**Fail closed.** Before any row runs, the record fails closed with no partial record if an executable audit row has no negative control, if a control is duplicated or names a non-executable row, if a control digest differs, if a live expectation differs from its pre-registered expectation, or if an input file is missing or malformed. The record exits 1 if an unchanged baseline is rejected, if a negative control is accepted, if a control run does not finish or ends with an unhandled error, or if the source files changed during the run. An unfinished control is not counted as rejected.

**Verdict.** Every executable audit row rejected its negative control in a temporary copy, and the source files are unchanged. Audit integrity is not theorem truth.

**Separate check.** `pack_side/verify_pack_computations.py` reads the claim registry with its own standard-library AST reader, replays every negative control with its own mutations in another temporary copy, and compares the result with the JSON printed by `negative_control_record.py` (section `negative-control`, claim C28). It imports none of the target scripts. Agreement is internal consistency.

**Uncovered stages.** Listed beside the verdict (9):

| Stage | Why it is not covered |
|---|---|
| control_representativeness | each executable row is tried with one broken input; whether that input is representative of other broken inputs is not checked |
| mutation_coverage | no systematic mutation coverage of the checker scripts is measured |
| commentary_only_rows | commentary-only audit rows have no command and are not given negative controls |
| self_control_baseline | the unchanged baseline of the negative-control record itself checks control coverage only, to avoid a recursive run |
| temporary_copy_creation | the temporary copies are created before the runs; only the recorded inputs and the source files hashed here are compared |
| upstream_solver_execution | the solver that produced the ledger rows is not rerun or checked here |
| theorem_truth | audit integrity is not theorem truth; rejection of a broken input does not prove the statement behind a row |
| python_runtime_and_stdlib | the evaluation runs on the Python interpreter and standard library |
| report_rendering | the text and JSON rendering of this record is not compared |

**Re-check.** From `pack_side/`, run `python -m unittest test_negative_control_record`, `python3 negative_control_record.py`, `python3 negative_control_record.py --json`, `python3 negative_control_record.py --verify`, and `python3 verify_pack_computations.py --negative-control`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
