# Mod3-Tseitin GF(3) check note (pack-side only)

Pack-side utility and commentary: `pack_side/mod3_tseitin_gf3.py`, with tests in `pack_side/test_mod3_tseitin_gf3.py`. It is a utility, not a neighbor. It decodes the 24 mod3-tseitin CNFs stored in `harness/136/instances/` and compares their vertex-side sums modulo 3.

**Commentary beside neighbor 170.** This note complements neighbor 170 of `neighbors.md` and does not extend it. Neighbor 170 concerns resolution, with a width lower bound for the Tseitin contradiction over \(K_{3,3}\) and checks on \(K_{3,4}\) and \(K_{4,4}\). This check uses a different calculus on different graphs: it sums vertex charges over GF(3) on the stored CNFs of cubic bipartite graphs generated from perfect matchings (expansion not verified). It gives no resolution width bound, and no result of neighbor 170 is transferred to these graphs.

**Scope.** Input: `harness/136/ledger.csv` and the 24 stored CNFs, read only. Output: a deterministic record (format label `pack-side.mod3-tseitin-gf3.v0`, a format label only, not a schema; schema remains `mbcad.receipt.v0`). `--json` prints the record; without it the script prints a summary. Each vertex block has four clauses on three binary edge variables. The decoder enumerates the eight assignments of the block and requires the allowed assignments to be exactly those whose sum modulo 3 is one charge in {0, 1, 2}. The first half of the blocks is the left side and the second half is the right side; every edge must occur once on each side.

**Cut.** The record closes no open row, changes neither the rule set nor the declared bound (100000), and reruns no solver. Closed is never certified.

**Result.** 24/24 CNFs decode: 12 unbalanced with vertex-side sums (1,0), and 12 balanced with vertex-side sums (0,0). If a binary assignment satisfied every vertex constraint, summing the left-side charges and summing the right-side charges would each give the sum of all edge values modulo 3. Different side sums therefore rule out every assignment. Balanced side sums are necessary, not sufficient, for satisfiability: 6 of the 12 balanced instances are recorded UNSAT.

Four of the 12 unbalanced rows are open under `ledger_136_rules(100000)` and are flagged as carrying an immediate GF(3) imbalance obstruction: `tseitin3-N8-s2-unbalanced`, `tseitin3-N10-s0-unbalanced`, `tseitin3-N10-s2-unbalanced`, and `tseitin3-N12-s2-unbalanced`. All four stay open.

| Instance | Left vertices | Right vertices | Vertex-side sums mod 3 | Ledger state | Recorded oracle | Flag |
|---|---:|---:|---|---|---|---|
| `tseitin3-N6-s0-balanced` | 6 | 6 | (0,0) | closed | SAT | none |
| `tseitin3-N6-s0-unbalanced` | 6 | 6 | (1,0) | closed | UNSAT | none |
| `tseitin3-N6-s1-balanced` | 6 | 6 | (0,0) | closed | SAT | none |
| `tseitin3-N6-s1-unbalanced` | 6 | 6 | (1,0) | closed | UNSAT | none |
| `tseitin3-N6-s2-balanced` | 6 | 6 | (0,0) | closed | SAT | none |
| `tseitin3-N6-s2-unbalanced` | 6 | 6 | (1,0) | closed | UNSAT | none |
| `tseitin3-N8-s0-balanced` | 8 | 8 | (0,0) | closed | UNSAT | none |
| `tseitin3-N8-s0-unbalanced` | 8 | 8 | (1,0) | closed | UNSAT | none |
| `tseitin3-N8-s1-balanced` | 8 | 8 | (0,0) | closed | SAT | none |
| `tseitin3-N8-s1-unbalanced` | 8 | 8 | (1,0) | closed | UNSAT | none |
| `tseitin3-N8-s2-balanced` | 8 | 8 | (0,0) | closed | SAT | none |
| `tseitin3-N8-s2-unbalanced` | 8 | 8 | (1,0) | open | UNSAT | immediate GF(3) imbalance obstruction |
| `tseitin3-N10-s0-balanced` | 10 | 10 | (0,0) | closed | SAT | none |
| `tseitin3-N10-s0-unbalanced` | 10 | 10 | (1,0) | open | UNSAT | immediate GF(3) imbalance obstruction |
| `tseitin3-N10-s1-balanced` | 10 | 10 | (0,0) | closed | UNSAT | none |
| `tseitin3-N10-s1-unbalanced` | 10 | 10 | (1,0) | closed | UNSAT | none |
| `tseitin3-N10-s2-balanced` | 10 | 10 | (0,0) | closed | UNSAT | none |
| `tseitin3-N10-s2-unbalanced` | 10 | 10 | (1,0) | open | UNSAT | immediate GF(3) imbalance obstruction |
| `tseitin3-N12-s0-balanced` | 12 | 12 | (0,0) | closed | UNSAT | none |
| `tseitin3-N12-s0-unbalanced` | 12 | 12 | (1,0) | closed | UNSAT | none |
| `tseitin3-N12-s1-balanced` | 12 | 12 | (0,0) | closed | UNSAT | none |
| `tseitin3-N12-s1-unbalanced` | 12 | 12 | (1,0) | closed | UNSAT | none |
| `tseitin3-N12-s2-balanced` | 12 | 12 | (0,0) | closed | UNSAT | none |
| `tseitin3-N12-s2-unbalanced` | 12 | 12 | (1,0) | open | UNSAT | immediate GF(3) imbalance obstruction |

**Upstream det_affine.** The ledger column `det_affine` records `Unrestricted.hasAffineConflict` of zizorobotics/pvsnp at pinned commit `ca3791673e311a33091645383ea382ae830201b2`. In that source, `Affine.preprocess` extracts parity equations and combines them by XOR, which is addition over GF(2). It recognizes parity over GF(2) only. None of the three charge values in this encoding is itself a parity constraint over all three edge variables: charge 0 allows two assignments (000 and 111, of different parity), charge 1 allows the three weight-one assignments, and charge 2 allows the three weight-two assignments. The recorded silence of `det_affine` on 24/24 of these CNFs is expected by construction. This statement concerns `det_affine` only; other upstream detectors may still refute some of the same CNFs, and the ledger records that 7 unbalanced instances exit before branching.

**N09.** `pack_side/checked_negative_results.md` records N09: on the 56 open rows, the five recorded detector columns are 0 in 280/280 cells, and 0/7 rules of `ledger_136_rules(100000)` read `det_pair` or `det_affine`. C30 folds this recheck into the same command; `--n09 --verify` rechecks N09 alone and compares it with the recorded row.

**Fail closed.** The script exits 1 with no partial report if the ledger or a CNF is missing or malformed, if a stored set differs from the 24 ledger rows, if a vertex block does not decode to one GF(3) charge, if the edge incidence differs, or if decoded sums differ from the recorded family. With `--verify`, it also exits 1 if the counts, flagged rows, or N09 differ from those stated here, or if the N09 row does not match its recheck. The negative-control record `pack_side/negative_control_record.json` declares a control for C30: in a temporary copy of `tseitin3-N8-s2-unbalanced`, it replaces the first vertex block by the encoding of the preceding charge, which balances that instance, and `mod3_tseitin_gf3.py --verify` exits 1.

**Verdict.** Stored mod3-tseitin CNFs are decoded over GF(3); four open rows carry an immediate GF(3) imbalance obstruction and stay open; closed is never certified.

**Uncovered stages.** Listed beside the verdict (5):

| Stage | Why it is not covered |
|---|---|
| upstream_execution | the upstream detector and solver are not rerun; the statement about det_affine describes the pinned upstream source, and the ledger values are read as recorded |
| balanced_instances | equal side sums are necessary but not sufficient for satisfiability; a balanced instance may still be UNSAT |
| other_encodings | only the stored 136 mod3-tseitin encoding in four-clause vertex blocks is decoded |
| other_bounds | ledger states are computed only for the declared bound 100000 |
| report_rendering | the text and JSON rendering of this record is not compared by this script |

**Separate check.** `pack_side/verify_pack_computations.py` recomputes the decoding and N09 from `harness/136/` and its own copy of the ledger rule-set spec, and compares the result with the JSON printed by `mod3_tseitin_gf3.py` (section `mod3-tseitin-gf3`, claim C30). It imports none of the target scripts. Agreement is internal consistency.

**Re-check.** From `pack_side/`, run `python -m unittest test_mod3_tseitin_gf3 test_checked_negative_results`, `python3 mod3_tseitin_gf3.py --json --verify`, `python3 mod3_tseitin_gf3.py --n09 --verify`, and `python3 verify_pack_computations.py --mod3-tseitin-gf3`. Every stated value must reproduce.

**Status.** Pack-side utility and commentary. Not a production in the auditor. Does not write \(\dot{E}\). Does not become a face. Schema remains `mbcad.receipt.v0`.
