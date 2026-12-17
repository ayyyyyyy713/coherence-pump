# Quiet-center log (pack-side only)

Append-only. One line per entry, in the format:

`[YYYY-MM-DD] residual: <one line>`

Entries are facts about residuals already recovered. This log creates no operator expansion and no faces. It does not write \(\dot{E}\). Schema remains `mbcad.receipt.v0`.

[2026-12-06] residual: dual-order utility added in pack_side/residual_dual_order.py; it returns the computed (preperiod, period) of a declared rule and start, or closed=False when max_steps is hit.
[2026-12-06] residual: residual-ledger reader added in pack_side/residual_ledger.py; it summarizes the 136 harness ledger per family (agreement, path, fallback charge, detectors) and compares two ledgers ignoring solver_ms; residual_state is executable-slice, mismatch, or absent, never certified.
[2026-12-17] residual: dual-specialization utility added in pack_side/residual_dual_specialize.py; on the 136 ledger with the declared rule set and bound 100000 it closes 41/97 and leaves 56 open (residual sha256 d63919452f20), with two detector clauses shadowed and three clauses unmatched; closed is never certified.
