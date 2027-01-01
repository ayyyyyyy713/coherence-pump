"""Statement-vs-source-note anchor check (pack-side only).

Keep each audit claim's statement anchored to the source note it summarizes.
For every claim in pack_side/claim_recheck_audit.py this module holds:

* the statement anchors of the claim summary: the counts, ratios, digest
  prefixes, and key identifiers the summary states, written as they appear in
  the source note;
* the SHA-256 of the source note as recorded when the claim was written.

For each claim it checks, read-only:

1. the source note exists and can be read;
2. the source note's SHA-256 equals the recorded SHA-256 (drift fails);
3. every listed statement anchor occurs in the source note;
4. every anchor-like token of the claim summary (a 12-hex digest prefix, a
   ratio such as 41/97, a number of three or more digits, closed=False,
   period=None) is covered by a listed anchor, so an anchor added to or
   changed in a summary cannot go unchecked.

Matching ignores backticks and treats "a / b" and "a/b" as the same ratio.
Nothing is repaired: a failed check is reported with its reason.

Scope
-----
* Pack-side utility. Standard library only. Reads files, writes nothing.
* Anchoring a statement to its source note checks that the text agrees and
  has not changed. It does not rerun anything and does not review the
  statement. Internal consistency only. Schema remains mbcad.receipt.v0.

Run
---
python3 statement_anchor_check.py [--json]
Exit 0 when every claim's statement is anchored, 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

FORMAT = "pack-side.statement-anchor-check.v0"
HERE = Path(__file__).resolve().parent
REPO = HERE.parent


@dataclass(frozen=True)
class StatementAnchor:
    claim_id: str
    source: str
    source_sha256: str
    anchors: tuple[str, ...]


STATEMENTS: tuple[StatementAnchor, ...] = (
    StatementAnchor(
        "C01", "pack_side/residual_dual_order_note.md",
        "0b65ca8f772ec8e2a3192c8c7b4bfa9f075ff8783a22945ccdc3ace4ef2fcea9",
        ("(3,2,1)", "| 3 | 1 |", "| 3 | 4 |", "| 0 | 162 |", "| 0 | 5 |", "| 5 | 1 |",
         "closed=False", "period=None", "243", "625", "5/5 not-yet-falsified, 0 falsified"),
    ),
    StatementAnchor(
        "C02", "pack_side/residual_ledger_note.md",
        "4b302f2d36e7d75cfc2e1318d86cf1c44221ac96f2ca11c151414a99839cda34",
        ("harness/136/ledger.csv", "97 rows", "97/97", "executable-slice", "72 of 97", "102030113",
         "241658968", "polynomial/pre-branch 25", "exponential-fallback 72",
         "det_binary 13", "det_resolution 12"),
    ),
    StatementAnchor(
        "C03", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("136 ledger", "ledger_136_rules(100000)", "41 / 97", "56",
         "shadowed: close-resolution-detector, close-binary-detector",
         "unmatched: hold-oracle-disagreement, hold-status-not-ok, close-local-detector",
         "preperiod 1, period 1"),
    ),
    StatementAnchor(
        "C04", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("136 ledger", "fallback_charge", "0 / 97", "close-pre-branch-exit 25",
         "close-charge-within-bound 72", "preperiod 0, period 1"),
    ),
    StatementAnchor(
        "C05", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("six receipts", "6 / 6", "close-native-event-record", "Qstar", "center"),
    ),
    StatementAnchor(
        "C06", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("thesis", "0 / 6", "close-deferred-holonomy-withheld 3",
         "close-live-empty-sink 3"),
    ),
    StatementAnchor(
        "C07", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("8ba86b36b2bd", "214f241b748b", "71ec6117d24e", "seven checks"),
    ),
    StatementAnchor(
        "C08", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("6a2075af8fd4",),
    ),
    StatementAnchor(
        "C09", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("136 ledger", "0087f84d3859", "077ab07ebdf9", "b4dc1c7b1154"),
    ),
    StatementAnchor(
        "C10", "pack_side/residual_dual_specialize_note.md",
        "be6ff683a6158a2701a62d299c7450f76581310c115957c563965274135ce628",
        ("136 ledger", "caf7688ae1f3"),
    ),
    StatementAnchor(
        "C11", "pack_side/ris13_residuals.md",
        "690d5cfdd663c67aafd08e5c31aaaf6873ccc9006f519f9d1c7bf738c82d2ffd",
        ("RIS-13", "commentary only"),
    ),
    StatementAnchor(
        "C12", "pack_side/address_first_companion_records.md",
        "c9477900ab9ea1eae5bd73e83b6618a2291811ae7b6212584854958ec8861b80",
        ("Address-first", "Self-Return", "Nothing here was rerun, rebuilt, or measured"),
    ),
    StatementAnchor(
        "C13", "pack_side/language_companion_references.md",
        "576ea50f0817849af1409f94e34d6d888f87ba91ee1e98477913c069a502b755",
        ("commentary only", "Nothing here was rerun"),
    ),
    StatementAnchor(
        "C14", "pack_side/lean_derivation_scope_note.md",
        "7d334e3dad8f1dc89897c8366a3666f91c24a77c08b47d953897860e90dcfcc9",
        ("as reported by", "not re-run for this note"),
    ),
    StatementAnchor(
        "C15", "pack_side/second_checker_note.md",
        "1c9ac8396cf605a21a37213bbe17f84307efae1a82a4212e8c197ecdc68ea782",
        ("Second checker note", "exit status", "Negative corpus"),
    ),
    StatementAnchor(
        "C16", "pack_side/spookyprimes_lean_skeleton.md",
        "b55ac4322787e0db1e598a3c0242c6a86bbd70df5eb2c30120a11728505a0624",
        ("SpookyPrimes", "reports numerical"),
    ),
    StatementAnchor(
        "C17", "pack_side/closed_structure_shared_residual.md",
        "1b071723b063c0e0bc4ede115bb6d29f4f3f45847febc1c39f65085132ae611a",
        ("Closed-structure shared residual", "Named adjacency only"),
    ),
    StatementAnchor(
        "C18", "pack_side/mnet_residual_note.md",
        "3ba4ba7dd16cd7884f6e27fcba6fbf00dd40b58b0a0bb991cc920f7092469de7",
        ("Mnet residual note", "standalone invariant record"),
    ),
    StatementAnchor(
        "C19", "pack_side/residual_packing_note.md",
        "aa3531abce99621b670519532d09cd912648dd370ffd6fde02ad85c9bd1b3108",
        ("Residual-control packing",),
    ),
    StatementAnchor(
        "C20", "pack_side/quiet_center_log.md",
        "a8145ea9fbdd238fce9f3c5638bdba649bb083bf5e73a9c032a49001f97d1771",
        ("verify_split_record.py", "residual_dual_specialize.py", "six recorded receipts",
         "8ba86b36b2bd", "214f241b748b", "71ec6117d24e"),
    ),
    StatementAnchor(
        "C21", "pack_side/checked_negative_results.md",
        "99423280322bec4657a1fbdc4df6494b05071977ac3dbe0dab00f736212d97d2",
        ("N01", "136 ledger", "0087f84d3859", "077ab07ebdf9", "b4dc1c7b1154", "8ba86b36b2bd",
         "214f241b748b", "71ec6117d24e", "anchor: FAILED", "verify_split_record.py",
         "exit 1"),
    ),
    StatementAnchor(
        "C22", "pack_side/open_row_residual_structure_note.md",
        "6a28ae2092005ac0e0f00b8f2fd758b7d398a1e981e9fb42e3e3d61a471168b7",
        ("136 ledger", "97 rows", "41 closed", "56 open", "240898596",
         "mod3-tseitin/unbalanced | 4", "random3sat/4.26 | 22", "suffix/drop-clause | 10",
         "suffix/flip-literal | 10", "suffix/rename-to-fresh | 10"),
    ),
    StatementAnchor(
        "C23", "pack_side/prefix_baseline_attribution_note.md",
        "10a5eefe2ee35ecb2c041c8ee6668397cfc25e8e9329cbcd6c39a7751b1c8197",
        ("136 ledger", "97 rows", "41 closed", "56 open", "36 rows, 30 open and 6 closed",
         "18 prefix_attributed and 12 prefix_plus_suffix_excess", "902423/669141",
         "90281/60831", "taken as recorded"),
    ),
    StatementAnchor(
        "C24", "pack_side/second_pass_specialization_note.md",
        "6158bac2bbf0a466af113526e4ec0f2a04f8b3228ca5b3e1c325a66794956458",
        ("136 ledger", "97/97", "6/6", "Mismatches: 0", "fixpoint", "uncovered stages",
         "ledger_csv_reading", "upstream_solver_execution"),
    ),
    StatementAnchor(
        "C25", "pack_side/recorded_receipt_residual_note.md",
        "89ba015db097ba7bf9e64e9ec68f374ee8f3bb3ab499e17e054ec0a0dfc06635",
        ("six recorded receipts", "6/6", "18/18", "Schema gaps: 0", "Recording gaps: 0",
         "neither a schema gap nor a recording gap", "uncovered stages",
         "receipt_transcription", "upstream_solver_execution"),
    ),
    StatementAnchor(
        "C26", "pack_side/operand_order_hypothesis_scan_note.md",
        "aced1369c215f179fbbff2dafa96323328487535366b2ba6e3661fa5c3498e9f",
        ("declared parameters", "50000", "100000", "200000", "1000000", "5040", "720", "3360", "480", "uncovered stages",
         "probe_selection", "upstream_solver_execution"),
    ),
    StatementAnchor(
        "C27", "pack_side/preregistered_checks_note.md",
        "69c230d7edf1598f234df0ddace80de07c2677be34f1f02bf5d6d5b6394b4d04",
        ("executable audit rows", "24/24", "uncovered stages",
         "claim_command_execution", "git_history_ordering"),
    ),
    StatementAnchor(
        "C28", "pack_side/negative_control_record_note.md",
        "81ad14aa8e6dbd46b26491a3e2900c89fd58e4daab262eecc5c75583ae9fc089",
        ('executable audit rows', '24/24', 'audit integrity is not theorem truth', 'uncovered stages', 'control_representativeness', 'mutation_coverage'),
    ),
    StatementAnchor(
        "C29", "pack_side/open_row_quotient_note.md",
        "02d460c3584abbcf41a116fb5697236d416fe28eb2875414897d4b8db27b7f16",
        ('56 open rows', '41 groups', 'grouping by prefix-only baseline charge, not formula equivalence', 'named residual', '100000'),
    ),
    StatementAnchor(
        "C30", "pack_side/mod3_tseitin_gf3_note.md",
        "eaaddf59782be32ba25428efe0af3a330117accff3e4287f2994603721c8b648",
        ('24/24 CNFs decode', '(1,0)', '(0,0)', 'immediate GF(3) imbalance obstruction', 'ca37916', 'N09', '280/280', '0/7'),
    ),
    StatementAnchor(
        "C31", "pack_side/dual_checker_agreement_note.md",
        "66928c55f662e6b5300447074a761d7160931ff1715cd713ca8b0379631f3c37",
        ('21 two-checker rows', '20 are consistency checks only', '1 is independent only in code files and input files', 'C01 is independent only in code files and input files', 'compares its recomputation against that output', 'second_checker_compares_with_first_output = true', 'both C01 checkers hold their own copies of the same examples', '2 single-checker rows', '9 commentary-only rows', 'Nothing is repaired'),
    ),
    StatementAnchor(
        "C32", "pack_side/kernel_liveness_record_note.md",
        "fb9b7ba7f12461aac5ece4bf65de366552d81fb4776aa9e21c5a743e67a7cd26",
        ('1.44e-01', '6.80e-04', '234', 'zero 53', 'noise 10', 'WEAK 34', 'LIVE 119', 'structural-zero 18', '5.02e-01', 'exactly 0', 'Z1', 'Z4', 'observation only', 'uncovered stages'),
    ),
    StatementAnchor(
        "C33", "pack_side/gate_timing_record_note.md",
        "380575e9fbf6390c3135fb98c050d7b06dd4176d2290541d6030ed696e703387",
        ('11.7034', '14.3410', '9.8635', '-1.8399', '3.40e-03', '7.59e-02', '1.14e-04', '1.44e-01', 'G1', 'G5', 'rejected', 'not receipt keys', 'uncovered stages'),
    ),
)

SUMMARY_TOKEN = re.compile(
    r"(?<![0-9A-Za-z])[0-9a-f]{12}(?![0-9A-Za-z])"
    r"|\b\d+\s*/\s*\d+\b"
    r"|\b\d{3,}\b"
    r"|closed=False"
    r"|period=None"
)


class StatementError(ValueError):
    """Fail-closed registry error for the statement registry."""


def normalize(text: str) -> str:
    text = text.replace(chr(96), "")
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"(\d)\s*/\s*(\d)", r"\1/\2", text)


def summary_tokens(summary: str) -> list[str]:
    return [normalize(m.group(0)) for m in SUMMARY_TOKEN.finditer(summary)]


def check_statement_registry(
    statements: Sequence[StatementAnchor], claims: Sequence[Any]
) -> None:
    ids = [s.claim_id for s in statements]
    if len(ids) != len(set(ids)):
        raise StatementError("duplicate statement claim ID. No partial result.")
    claim_ids = [c.claim_id for c in claims]
    missing = sorted(set(claim_ids) - set(ids))
    extra = sorted(set(ids) - set(claim_ids))
    if missing or extra:
        raise StatementError(
            "statement registry does not match the claim registry: missing %s, extra %s. "
            "No partial result." % (missing, extra)
        )
    by_claim = {c.claim_id: c for c in claims}
    for s in statements:
        if s.source != by_claim[s.claim_id].source:
            raise StatementError(
                "%s: statement source %s differs from claim source %s. No partial result."
                % (s.claim_id, s.source, by_claim[s.claim_id].source)
            )
        if not re.fullmatch(r"[0-9a-f]{64}", s.source_sha256):
            raise StatementError("%s: recorded source sha256 is not 64 hex digits. No partial result." % s.claim_id)
        if not s.anchors or not all(isinstance(a, str) and a.strip() for a in s.anchors):
            raise StatementError("%s: statement anchors must be non-empty strings. No partial result." % s.claim_id)


def check_statement(s: StatementAnchor, summary: str, repo: Path = REPO) -> dict[str, Any]:
    problems: list[str] = []
    path = repo / s.source
    row: dict[str, Any] = {
        "claim_id": s.claim_id,
        "source": s.source,
        "recorded_source_sha256": s.source_sha256,
        "source_sha256": None,
        "anchors": list(s.anchors),
    }
    text = None
    if not path.is_file():
        problems.append("source note %s not found" % s.source)
    else:
        data = path.read_bytes()
        row["source_sha256"] = hashlib.sha256(data).hexdigest()
        if row["source_sha256"] != s.source_sha256:
            problems.append(
                "source note sha256 %s differs from recorded %s"
                % (row["source_sha256"][:12], s.source_sha256[:12])
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            problems.append("source note is not UTF-8")
    missing: list[str] = []
    if text is not None:
        note = normalize(text)
        missing = [a for a in s.anchors if normalize(a) not in note]
        for a in missing:
            problems.append("statement anchor %r not found in %s" % (a, s.source))
    listed = [normalize(a) for a in s.anchors]
    uncovered = [
        t for t in summary_tokens(summary)
        if not any(t in a or a in t for a in listed)
    ]
    for t in dict.fromkeys(uncovered):
        problems.append("summary anchor %r is not covered by a listed statement anchor" % t)
    row["missing_anchors"] = missing
    row["uncovered_summary_anchors"] = list(dict.fromkeys(uncovered))
    row["statement_status"] = "anchored" if not problems else "drift"
    row["problems"] = problems
    return row


def check_all(
    claims: Sequence[Any],
    statements: Sequence[StatementAnchor] = STATEMENTS,
    repo: Path = REPO,
) -> list[dict[str, Any]]:
    check_statement_registry(statements, claims)
    by_id = {s.claim_id: s for s in statements}
    return [check_statement(by_id[c.claim_id], c.summary, repo) for c in claims]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check that each audit claim statement is anchored to its source note."
    )
    parser.add_argument("--json", action="store_true", help="emit the JSON check record")
    args = parser.parse_args(list(argv) if argv is not None else None)
    sys.path.insert(0, str(HERE))
    import claim_recheck_audit as cra

    try:
        rows = check_all(cra.CLAIMS)
    except StatementError as exc:
        print("statement_anchor_check: " + str(exc), file=sys.stderr)
        return 1
    ok = all(r["statement_status"] == "anchored" for r in rows)
    record = {
        "format": FORMAT,
        "ok": ok,
        "summary": {
            "claims": len(rows),
            "anchored": sum(r["statement_status"] == "anchored" for r in rows),
            "drift": sum(r["statement_status"] == "drift" for r in rows),
        },
        "claims": rows,
    }
    if args.json:
        json.dump(record, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        print("statement_anchor_check (%s; pack-side; internal consistency only)" % FORMAT)
        print("ok: %s" % ok)
        s = record["summary"]
        print("claims: %d  anchored: %d  drift: %d" % (s["claims"], s["anchored"], s["drift"]))
        for r in rows:
            print("  %s  %-9s  %s  %s" % (r["claim_id"], r["statement_status"],
                                         (r["source_sha256"] or "-")[:12], r["source"]))
            for p in r["problems"]:
                print("      " + p)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
