# Quiet-center log (pack-side only)

Append-only. One line per entry, in the format:

`[YYYY-MM-DD] residual: <one line>`

Entries are facts about residuals already recovered. This log creates no operator expansion and no faces. It does not write \(\dot{E}\). Schema remains `mbcad.receipt.v0`.

[2026-12-06] residual: dual-order utility added in pack_side/residual_dual_order.py; it returns the computed (preperiod, period) of a declared rule and start, or closed=False when max_steps is hit.
