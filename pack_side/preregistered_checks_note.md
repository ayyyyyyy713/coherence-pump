# Pre-registered checks note (pack-side only)

Pack-side utility and commentary: `pack_side/preregistered_checks.py`, with the stored expectations in `pack_side/preregistered_checks.json` and tests in `pack_side/test_preregistered_checks.py`. It is a utility, not a neighbor. Each executable audit row declares an expected exit code and expected stdout markers. This check stores that expectation with a SHA-256 digest of the expectation, fixed before the row command is run, and compares the live expectation in the claim registry with the stored expectation before any row command is run. The stored expectation is not produced by running the row command. It writes nothing. It closes no open row, changes neither the rule set nor the declared bound (100000), modifies no receipt, and reruns no solver. Closed is never certified.

**Scope.** Input: `pack_side/preregistered_checks.json` and the claim registry in `pack_side/claim_recheck_audit.py`. Output: a deterministic record (format label `pack-side.preregistered-checks.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a table. `--verify` also checks the stored expectations. A missing or malformed input fails closed with exit 1 and no partial record.

**Cut.** The check does not rerun the executable row commands, close open rows, change the rule set or bound, or certify uncovered stages. Closed is never certified.

**Stored expectations.** There are 24 executable audit rows: C01-C10 and C20-C33. Each stored row holds the claim id, the expected steps (arguments, exit code, stdout markers, and any declared stdout or file digest), any declared file checks, the SHA-256 of that expectation, `goal_fixed_before_run: true`, and `generator_independent: true`. The digest is the SHA-256 of the canonical JSON of the expectation. The stored file records 15 spec changes: adding C28 changed the counts in C27's own expectation, adding C29 and then C30 changed the counts in the expectations of C27 and C28, extending C01 with predicted closing bounds added a second command to C01, that extension changed the count of spec changes in C27's own expectation, adding C31 changed the counts in the expectations of C27 and C28, adding C32 changed the counts in the expectations of C27, C28 and C31, and adding C33 changed them again. Each stored expectation was updated from the previous digest named in its spec change to the new digest.

| Item | Count |
|---|---|
| executable audit rows | 24 |
| stored rows | 24 |
| matched rows | 24 |
| recorded spec changes | 15 |
| goal fixed before run | 24/24 |

C21 expects exit 0 on the emit step and exit 1 on the verify step. Every other executable row expects exit 0. C05 also stores the declared file digest of the six recorded receipts.

**Fail closed.** The check fails closed if the stored expectation digest does not match the stored expectation, if an executable row has no stored expectation, if a stored row is not an executable audit row, if `goal_fixed_before_run` is not true, or if the live expectation changed and no recorded spec change names both the stored digest and the new digest. A recorded spec change is accepted only when it names the claim id, the previous digest, the new digest, and a non-empty note. The stored file records the fifteen spec changes for C01, C27, C28 and C31 described above; because the stored expectations already hold the new digests, those changes are not needed again at run time.

**Verdict.** All 24 executable audit rows have a stored expected exit code and markers with a digest of that expectation. The live expectation matches the stored expectation on 24/24 rows, and each row records that the checked goal was fixed before the run.

**Separate check.** `pack_side/verify_pack_computations.py` reads the claim registry with its own standard-library AST reader, recomputes each expectation digest, and compares the result with the JSON printed by `preregistered_checks.py` (section `preregistered`, claim C27). It imports none of the target scripts. Agreement is internal consistency.

**Uncovered stages.** Listed beside the verdict (7):

| Stage | Why it is not covered |
|---|---|
| claim_command_execution | the executable row commands are not rerun here; only the stored expectation is compared with the claim registry |
| expectation_authorship | who wrote each expectation, and whether it was chosen before any earlier run, is not dated beyond the stored record |
| spec_change_justification | a recorded spec change is checked for digest linkage, not for whether the change was justified |
| statement_fidelity | whether the stored expectation matches the prose of the source note is not checked |
| git_history_ordering | git history is not read to prove that the stored digest was committed before the row command ran |
| python_runtime_and_stdlib | the comparison runs on the Python interpreter and standard library |
| report_rendering | the text and JSON rendering of this record is not compared |

**Re-check.** From `pack_side/`, run `python -m unittest test_preregistered_checks`, `python3 preregistered_checks.py`, `python3 preregistered_checks.py --json`, `python3 preregistered_checks.py --verify`, and `python3 verify_pack_computations.py --preregistered`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
