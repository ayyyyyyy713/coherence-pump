# Dual-checker agreement record note (pack-side only)

Pack-side utility and commentary: `pack_side/dual_checker_agreement.py`, with tests in `pack_side/test_dual_checker_agreement.py`. It is a utility, not a neighbor. For each audit row it records the verdict of the row's own recheck command and, where `pack_side/verify_pack_computations.py` covers the same row, the verdict of that second separate verifier.

**Scope.** Input: the claim registry and the separate-verifier mapping read from `pack_side/claim_recheck_audit.py` as syntax trees, and the commands those rows run. Output: a deterministic JSON record (format label `pack-side.dual-checker-agreement.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. The record covers C01-C30. C31 runs this record, is listed separately as excluded, and is not counted as an agreement.

**Cut.** The record closes no open row, changes neither the rule set nor the declared bound (100000), and writes no file in the repository. Closed is never certified.

**Disagreement.** Both verdicts are recorded as observed. If the two verdicts differ, the row is a failed disagreement. If both checkers fail, the row is also failed. Nothing is repaired: no verdict is replaced by the other, and no checker is chosen over the other. Without `--verify`, a disagreement still exits 1; the JSON or text record keeps both observed verdicts. With `--verify`, any failure exits 1 and prints no partial record. `--record FILE` compares a saved JSON record with the recomputed record and rejects any difference.

**Sharing.** Each pair's code is the transitive closure of local imports found by AST analysis, together with the local modules executed during the same run. Function bodies of at least 40 syntax-tree nodes are also compared across the two sides, ignoring docstrings and function names. Each pair's inputs are the repository files opened for reading during that run, plus the files declared for digest checks by the audit row. A file that one checker reads as input and the other uses as code is also a shared input. The first checker's trace includes its child processes. The second checker's trace covers the second separate verifier itself; the subprocesses it starts to read the first checker's output are listed separately as comparison subprocesses, and the record states for every pair whether the second checker compares its recomputation with the first checker's output.

When both checkers pass and they share code or inputs, the agreement is a consistency check only. Only an agreement with neither shared code nor shared inputs is counted as independent, and that means independent with respect to the code and input files analyzed here. A row that the audit does not pair with `pack_side/verify_pack_computations.py` is listed as single-checker and is not counted as an agreement. C20 has one recheck command. C21 emits a split record and then checks that `verify_split_record.py` rejects that split; together these steps give one registered verdict.

**Result.** Over C01-C30, C32 and C33, 21 two-checker rows agree with both checkers passing: 20 are consistency checks only and 1 is independent only in code files and input files. There are 0 disagreements. 3 pairs share code (C26, C27, C28): C26 has identical function bodies, and C27 and C28 have code dependencies on `pack_side/verify_pack_computations.py`. 20 pairs share inputs. C01 is independent only in code files and input files: the two checkers use different code files and neither opens a data file. C01's second checker runs `residual_dual_order.py` and compares its recomputation against that output (`second_checker_compares_with_first_output = true`), and both C01 checkers hold their own copies of the same examples. 2 single-checker rows (C20, C21) are not counted as agreements. The 9 commentary-only rows C11-C19 have no checker.

| Row | Checkers and verdicts | Agree | Shared code | Shared inputs | Counted as independent only in code files and input files | Status |
|---|---|---|---|---|---|---|
| C01 | `residual_dual_order.py` = passed; `verify_pack_computations.py` = passed | yes | no | no | yes | independent-agreement |
| C02 | `residual_ledger.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C03 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C04 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C05 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C06 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C07 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C08 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C09 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C10 | `residual_dual_specialize.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C20 | `verify_split_record.py` = passed | not applicable | not applicable | not applicable | no | single-checker |
| C21 | `residual_dual_specialize.py`, `verify_split_record.py` = passed | not applicable | not applicable | not applicable | no | single-checker |
| C22 | `open_row_residual_structure.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C23 | `prefix_baseline_attribution.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C24 | `second_pass_specialization.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C25 | `recorded_receipt_residual.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C26 | `operand_order_hypothesis_scan.py` = passed; `verify_pack_computations.py` = passed | yes | yes | yes | no | consistency-check |
| C27 | `preregistered_checks.py` = passed; `verify_pack_computations.py` = passed | yes | yes | yes | no | consistency-check |
| C28 | `negative_control_record.py` = passed; `verify_pack_computations.py` = passed | yes | yes | yes | no | consistency-check |
| C29 | `open_row_quotient.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C30 | `mod3_tseitin_gf3.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C32 | `kernel_liveness_record.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |
| C33 | `gate_timing_record.py` = passed; `verify_pack_computations.py` = passed | yes | no | yes | no | consistency-check |

**Fail closed.** The script exits 1 with no partial record if the audit registry cannot be read, if an execution trace is missing, incomplete, or malformed, if the trace hook encounters an error, if recorded sharing or labels differ from sharing recomputed from the recorded analysis or from the traced execution, if the second checker returns no usable record or omits a mapped row, if a saved record is missing or malformed, or if a full run is started recursively inside another agreement run.

**Negative control.** `pack_side/negative_control_record.json` declares a control for C31: in a temporary copy, it swaps the recorded independence labels of C01 and C02. It changes both rows' recorded inputs, and recomputes their recorded sharing, so that C01 is recorded as a consistency check and C02 as independent only in code files and input files; the counts remain unchanged. The C31 control and its unchanged baseline run `dual_checker_agreement.py --control-row --verify`, which applies the same procedure to C01 and C02 only and labels its output as control rows, because C31 covers C28 and rerunning the whole agreement record from C28 would recurse. The unchanged baseline is accepted. The swapped labels are rejected and `--verify` exits 1. A separate unit test flips the second checker's verdict on C01 and checks that the disagreement is recorded without repair and rejected by `--verify`.

**Verdict.** Every two-checker row agrees with both checkers passing; shared code or inputs give a consistency check only; agreement is not theorem truth; closed is never certified.

**Uncovered stages.** Listed beside the verdict (8):

| Stage | Why it is not covered |
|---|---|
| python_runtime_and_host | all checkers run on the same Python standard library and host; this common runtime is not counted separately |
| embedded_declarations | two checkers may each hold their own written copy of the same declared examples or rule parameters; only identical function bodies and shared files are compared |
| output_comparison | the second checker runs the first checker as a separate process and compares its recomputation with the first checker's output; this dependency is recorded per pair and is not counted as a shared code file or a shared input file |
| verifier_section_inputs | the inputs of the second checker are those opened by the whole verifier section that covers the row, which can include inputs used by another row of that section |
| unexecuted_paths | runtime input tracing covers the paths executed in this run; static imports are added to the code analysis |
| statement_anchors | the audit's statement-anchor check is not a second computation of the row and is not counted as a checker |
| stray_files | the negative-control checkers of C28 read every file under pack_side/ to snapshot and compare the source files; any extra or untracked file there is recorded as a C28 input and changes the record and its record_sha256 |
| repository_state_outside_run | the record describes this run only; agreement is not theorem truth |

**Separate check.** `pack_side/verify_pack_computations.py` reads the claim registry with its own AST reader and reruns both checkers of every covered row under its own standard-library trace, recording the files each checker opens and the modules each executes. It derives each row's analysis from that trace and recomputes sharing, labels, and counts from its own derivation. It compares these with the recorded analysis, verdicts, sharing, and labels for every row. In the audit, the recorded output is the JSON printed by the C31 command in the same audit; when run on its own, this section runs `dual_checker_agreement.py --json --verify`. It also reruns the swapped-label control in a temporary copy (section `dual-checker-agreement`, claim C31). It imports none of the target scripts.

The script's own `--verify` trusts its own trace, and the separate trace in `pack_side/verify_pack_computations.py` is what guards the independence labels.

**Re-check.** From `pack_side/`, run `python -m unittest test_dual_checker_agreement`, `python3 dual_checker_agreement.py --json --verify`, and `python3 verify_pack_computations.py --dual-checker-agreement`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
