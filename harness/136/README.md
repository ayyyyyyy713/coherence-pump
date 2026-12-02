# 136 harness, first slice (pack-side; measurement of a solver on generated instances, nothing about P vs NP)
- Solver: zizorobotics/pvsnp-lean @ b97c975 (2026-11-30), Lean 4.31.0, built in pvsnp-lean-build (copy; the read-only clone pvsnp-lean-ro is untouched).
- Driver.lean = harness-side ledger driver added to the COPY's lakefile as exe `ledger-driver`; calls public `Unrestricted.decideBranchCounted`.
- Run: `python3 harness.py` -> ledger.csv (97 rows), instances/*.cnf. Seed 136.
- fallback_charge = reserved clause-list scans charged by the exact branching fallback (0 = pre-branch/frontier exit). It is NOT a node count.
- Caveats: random prefixes at ratio 4.26 can themselves be hard, so suffix-family fallback charge is dominated by the prefix when the tail is disjoint (identical charge across perturbations). Tseitin graphs are random cubic bipartite (3 random perfect matchings), expansion not verified; "balanced" only means both side charge-sums are 0 mod 3 (necessary, not sufficient). Oracle = small Python DPLL. n <= 60 vars.
