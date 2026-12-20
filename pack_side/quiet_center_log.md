# Quiet-center log (pack-side only)

Append-only. One line per entry, in the format:

`[YYYY-MM-DD] residual: <one line>`

Entries are facts about residuals already recovered. This log creates no operator expansion and no faces. It does not write \(\dot{E}\). Schema remains `mbcad.receipt.v0`.

[2026-12-06] residual: dual-order utility added in pack_side/residual_dual_order.py; it returns the computed (preperiod, period) of a declared rule and start, or closed=False when max_steps is hit.
[2026-12-06] residual: residual-ledger reader added in pack_side/residual_ledger.py; it summarizes the 136 harness ledger per family (agreement, path, fallback charge, detectors) and compares two ledgers ignoring solver_ms; residual_state is executable-slice, mismatch, or absent, never certified.
[2026-12-17] residual: dual-specialization utility added in pack_side/residual_dual_specialize.py; on the 136 ledger with the declared rule set and bound 100000 it closes 41/97 and leaves 56 open (residual sha256 d63919452f20), with two detector clauses shadowed and three clauses unmatched; closed is never certified.
[2026-12-17] residual: receipt specialization added to pack_side/residual_dual_specialize.py; on the six recorded receipts of the kernel command-line scenarios with the declared receipt rule set it closes 6/6 (residual sha256 4f53cda18c2b), and with thesis dynamic it leaves 6 open with residual programs (residual sha256 e86c80d4e8c2); closed is never certified.
[2026-12-18] residual: hashed spec and split derivation added to pack_side/residual_dual_specialize.py; the split record of the six recorded receipts with the declared receipt rule set has spec sha256 8ba86b36b2bd, input sha256 214f241b748b and derivation sha256 71ec6117d24e, and deterministic replay in --verify passes all seven checks (internal consistency only).
[2026-12-18] residual: claim-to-recheck-command audit added in pack_side/claim_recheck_audit.md and pack_side/claim_recheck_audit.py; 19 claims, 10 executable-recheck claims rerun and passed, 9 commentary-only rows skipped and unverified; audit sha256 112010018ce5 (internal consistency only).
[2026-12-19] residual: trusted base and known holes, and a human_reviewed yes/no field, added to the claim-to-recheck-command audit in pack_side/claim_recheck_audit.md and pack_side/claim_recheck_audit.py; 19 claims, 10 executable-recheck claims rerun and passed, 9 commentary-only rows skipped and unverified, human-reviewed 0/19; explicit trusted-base and known-holes block in the audit record; audit sha256 6250e6efd936 (internal consistency only).
