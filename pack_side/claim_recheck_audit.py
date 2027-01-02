"""Claim-to-recheck-command audit (pack-side only).

Hold a claim registry for pack_side/ that matches
pack_side/claim_recheck_audit.md, rerun each executable-recheck claim with
the current interpreter, check its exit code and its expected deterministic
markers, and emit a deterministic JSON audit record.

Scope
-----
* Pack-side utility and commentary. Standard library only. Python 3.10+.
* No import of the kernel or the stepper. No new face. No term enters
  \\(\\dot{E}\\). Schema remains `mbcad.receipt.v0`. The audit record carries the
  format label `pack-side.claim-recheck-audit.v0`, which names this module's
  output only and is not a schema.
* Commands run with `sys.executable`, without a shell, from `pack_side/`, with
  repo-relative paths. No network. Nothing is written inside the repository;
  a split-record round trip uses a temporary directory outside it, removed
  afterwards.
* A recheck checks internal consistency of the live repository: the recorded
  output of a pack-side utility against the anchors stated in its note. It
  does not rerun the harness and does not check anything outside the repo.
* `commentary-only` rows are reported as `skipped-unverified`. They are never
  counted as passed.
* Each row carries an `unfinished` list: one entry per check that did not
  finish, with the check, one reason from UNFINISHED_REASONS (`timeout`,
  `resource-limit`, `not-run`, `unavailable` with the missing module named)
  and the per-command time limit in seconds. A row with an unfinished check is
  never passed, and the audit fails if its pass tally includes such a row.
  Cells outside a spot set are a coverage limit of the record, stated in its
  note's uncovered stages, and are never listed as unfinished.
* Fail-closed: an unknown claim kind, a duplicate claim ID, or an
  executable claim without a command raises :class:`AuditError` with no
  partial result. Importing this module writes nothing and runs nothing.

Run
---
`python3 claim_recheck_audit.py [--json]` (from `pack_side/`). Exit 0 when every
executable-recheck claim passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import copy
import errno
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

FORMAT = "pack-side.claim-recheck-audit.v0"
EXECUTABLE = "executable-recheck"
COMMENTARY = "commentary-only"
KINDS = (EXECUTABLE, COMMENTARY)
COMMENTARY_COMMAND = "none \u2014 commentary only; author-reported values not rerun"
PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped-unverified"
NOT_YET_FALSIFIED = "not-yet-falsified"
FALSIFIED = "falsified"
NOT_CHECKED = "not-checked"
UNAVAILABLE = "unavailable"

# Reasons a check did not finish, closed vocabulary. "unavailable" is the same
# word as the row status and names the missing module.
UNFINISHED_TIMEOUT = "timeout"
UNFINISHED_RESOURCE_LIMIT = "resource-limit"
UNFINISHED_NOT_RUN = "not-run"
UNFINISHED_UNAVAILABLE = UNAVAILABLE
UNFINISHED_REASONS = (
    UNFINISHED_TIMEOUT, UNFINISHED_RESOURCE_LIMIT, UNFINISHED_NOT_RUN, UNFINISHED_UNAVAILABLE,
)
# Reasons under which the check itself did not finish; such a row is reported
# with status "unfinished" and kill status not-checked, never failed or
# falsified, and the audit is not ok.
UNFINISHED_STOPPED = (UNFINISHED_TIMEOUT, UNFINISHED_RESOURCE_LIMIT)
UNFINISHED = "unfinished"
# Time limit of each claim command and kernel spot rerun, in seconds.
CLAIM_TIMEOUT_S = 300
# errno values and signals read as a resource limit rather than a missing command.
_RESOURCE_ERRNOS = frozenset({errno.ENOMEM, errno.EAGAIN, errno.EMFILE, errno.ENFILE})
_RESOURCE_SIGNALS = frozenset(
    -int(getattr(signal, name)) for name in ("SIGKILL", "SIGXCPU", "SIGXFSZ") if hasattr(signal, name)
)

# Human review is recorded per claim as a bool and written as "yes" / "no".
# "no" means no recorded human line-by-line review of the underlying proof,
# derivation, or source is on file in this repository. A row becomes "yes"
# only after an explicit human review is recorded.
HUMAN_REVIEWED_YES = "yes"
HUMAN_REVIEWED_NO = "no"

# Per-row verification profile, closed vocabularies.
# checked_by: how the row's executable recheck is carried out.
SELF_REPLAY = "self-replay"                # a pack_side/ script replayed through itself
SEPARATE_VERIFIER = "separate-verifier"    # a verifier run separately from the target script; it may still share code or inputs
CHECKED_BY_NONE = "none"                   # commentary-only; never rerun
CHECKED_BY_VALUES = (SELF_REPLAY, SEPARATE_VERIFIER, CHECKED_BY_NONE)
# reaches: how far the row's check reaches.
CLAIM_OUTPUT = "claim-output"              # runs the claim's command and compares its own output
SOURCE_NOTE = "source-note"                # also compares against prefixes recorded in a pack_side/ note
REPO_NOTE_ONLY = "repo-note-only"          # only the local source note's text and sha256 are checked
REACHES_VALUES = (CLAIM_OUTPUT, SOURCE_NOTE, REPO_NOTE_ONLY)

PROFILES: dict[str, tuple[str, str]] = {
    "C01": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C02": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C03": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C04": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C05": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C06": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C07": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C08": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C09": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C10": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C11": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C12": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C13": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C14": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C15": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C16": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C17": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C18": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C19": (CHECKED_BY_NONE, REPO_NOTE_ONLY),
    "C20": (SEPARATE_VERIFIER, SOURCE_NOTE),
    "C21": (SEPARATE_VERIFIER, SOURCE_NOTE),
    "C22": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C23": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C24": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C25": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C26": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C27": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C28": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C29": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C30": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C31": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C32": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
    "C33": (SEPARATE_VERIFIER, CLAIM_OUTPUT),
}

TRUSTED_BASE: tuple[str, ...] = (
    "the local Python interpreter and its standard library",
    "the pack_side/ scripts invoked: residual_dual_order.py, "
    "residual_dual_specialize.py, residual_ledger.py, verify_split_record.py, "
    "verify_pack_computations.py, statement_anchor_check.py, and claim_recheck_audit.py",
    "the checked-in recorded receipt file pack_side/receipts_v0_recorded.jsonl, "
    "the checked-in ledger harness/136/ledger.csv read by the pack_side/ scripts, "
    "and the digests recorded in pack_side/",
    "the registry and table parity tests in pack_side/test_claim_recheck_audit.py",
)

KNOWN_HOLES: tuple[str, ...] = (
    "split records of format pack-side.residual-specialize-split.v0 have a "
    "separate verifier, pack_side/verify_split_record.py, that shares no code "
    "with residual_dual_specialize.py and checks the digests against prefixes "
    "recorded in pack_side/quiet_center_log.md; both still run on the same "
    "Python standard library and host runtime",
    "residual_dual_order.py, residual_ledger.py, and residual_dual_specialize.py "
    "(non-split outputs and split records) are also recomputed by a second, "
    "separate evaluator, pack_side/verify_pack_computations.py, which shares no "
    "code with them; both evaluators still run on the same Python standard "
    "library and host runtime",
    "no harness/ or Lean 4 rerun",
    "no outside-repository or network check of the author-reported "
    "commentary-only notes (C11-C19)",
    "no trust anchor outside this repository is in effect: the anchor check "
    "ties a split record to pack_side/quiet_center_log.md, a file in the same "
    "repository and git history; pack_side/trust_anchor_bundle.py exports and "
    "verifies a deterministic digest bundle, and verify_split_record.py "
    "--anchor-log accepts an external copy of quiet_center_log.md, but an "
    "external trust anchor only takes effect once the owner exports and pins "
    "a bundle outside the repository and verifies against that external copy",
    "statement anchors are recorded by hand in pack_side/statement_anchor_check.py; the check ties each summary to the text and sha256 of its source note in the same repository and git history, not to anything outside it",
    "internal consistency only; the audit is not a certification",
)

PACK_SIDE = Path(__file__).resolve().parent
REPO = PACK_SIDE.parent

__all__ = [
    "CLAIMS",
    "COMMENTARY",
    "COMMENTARY_COMMAND",
    "EXECUTABLE",
    "FORMAT",
    "KNOWN_HOLES",
    "TRUSTED_BASE",
    "AuditError",
    "Claim",
    "Step",
    "UNFINISHED_REASONS",
    "audit",
    "audit_digest",
    "canonical_json",
    "check_registry",
    "format_audit",
    "main",
    "normalize_stdout",
    "tally_problems",
    "unfinished_entry",
]


class AuditError(ValueError):
    """Fail-closed registry error. No partial result is returned."""


@dataclass(frozen=True)
class Step:
    """One command. args follow the interpreter; {split} is a temp file path.

    stdout_markers must occur in stdout; stdout_sha256, when set, must equal
    the SHA-256 of stdout; file_sha256, when set, must equal the SHA-256 of
    the file named by {split} after the command.
    """

    args: tuple[str, ...]
    exit_code: int = 0
    stdout_markers: tuple[str, ...] = ()
    stdout_sha256: str | None = None
    file_sha256: str | None = None

    def display(self) -> str:
        return " ".join(("python3",) + self.args).replace("{split}", "SPLIT.json")


@dataclass(frozen=True)
class Claim:
    claim_id: str
    source: str
    summary: str
    kind: str
    steps: tuple[Step, ...] = ()
    file_checks: tuple[tuple[str, str], ...] = ()
    human_reviewed: bool = False
    kill_condition: str = ""

    def human_reviewed_text(self) -> str:
        return HUMAN_REVIEWED_YES if self.human_reviewed else HUMAN_REVIEWED_NO

    def command(self) -> str:
        if self.kind == COMMENTARY:
            return COMMENTARY_COMMAND
        parts = [s.display() for s in self.steps]
        if len(parts) == 2 and "--emit-split" in self.steps[0].args:
            return parts[0] + " > SPLIT.json, then " + parts[1]
        return "; ".join(parts + ["sha256 of " + p for p, _ in self.file_checks])


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


CLAIMS: tuple[Claim, ...] = (
    Claim(
        "C01",
        "pack_side/residual_dual_order_note.md",
        "Five worked examples give (preperiod, period) (3, 1), (3, 4), (0, 162), "
        "(0, 5), (5, 1); max_steps hit gives closed=False, period=None. Predicted closing bounds derived before "
        "the run from each declared rule and start are 11, 15, 243, 5, and 625; observed "
        "min_closing_steps are 4, 7, 162, 5, and 6, all within those bounds: 5/5 not-yet-falsified, 0 falsified.",
        EXECUTABLE,
        (
            Step(
                ("residual_dual_order.py",),
                0,
                (
                    "closed=True preperiod=3 period=1",
                    "closed=True preperiod=3 period=4",
                    "closed=True preperiod=0 period=162",
                    "closed=True preperiod=0 period=5",
                    "closed=True preperiod=5 period=1",
                    "fail-closed demo (max_steps=2): closed=False period=None",
                ),
            ),
            Step(
                ("residual_dual_order.py", "--step-limit-independence"),
                0,
                (
                    "predicted_closing_bound=11 min_closing_steps=4 prediction_status=not-yet-falsified",
                    "predicted_closing_bound=15 min_closing_steps=7 prediction_status=not-yet-falsified",
                    "predicted_closing_bound=243 min_closing_steps=162 prediction_status=not-yet-falsified",
                    "predicted_closing_bound=5 min_closing_steps=5 prediction_status=not-yet-falsified",
                    "predicted_closing_bound=625 min_closing_steps=6 prediction_status=not-yet-falsified",
                    "predicted closing bounds: 5/5 not-yet-falsified, 0 falsified",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_order.py: exit code is not 0, the "
            "command cannot run, stdout lacks any of the 6 expected marker(s); or python3 residual_dual_order.py "
            "--step-limit-independence: exit code is not 0, the command cannot run, stdout lacks any of "
            "the 6 expected marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C02",
        "pack_side/residual_ledger_note.md",
        "The 136 ledger has 97 rows, agreement 97/97, residual_state "
        "executable-slice, fallback charge > 0 on 72 rows, charge min 0, max "
        "102030113, sum 241658968; paths pre-branch 25, fallback 72; detector "
        "hits det_binary 13, det_resolution 12; status ok on 97 rows.",
        EXECUTABLE,
        (
            Step(
                ("residual_ledger.py",),
                0,
                (
                    "residual_state: executable-slice",
                    "rows: 97",
                    "agreement: 97/97  mismatches: 0 (none)",
                    "fallback_charge: n>0=72  min=0  max=102030113  sum=241658968",
                    "paths: polynomial/pre-branch=25, exponential-fallback=72",
                    "detectors: det_binary=13, det_local=0, det_pair=0, det_affine=0, det_resolution=12",
                    "status: ok=97",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_ledger.py: exit code is not 0, the "
            "command cannot run, stdout lacks any of the 7 expected marker(s); "
            "otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C03",
        "pack_side/residual_dual_specialize_note.md",
        "On the 136 ledger with the declared rule set and bound 100000: closed "
        "41/97, held 0, open 56; two detector clauses shadowed, three clauses "
        "unmatched; closure preperiod 1, period 1.",
        EXECUTABLE,
        (
            Step(
                ("residual_dual_specialize.py",),
                0,
                (
                    "rows: 97  closed: 41  held: 0  open: 56",
                    "closed by: close-pre-branch-exit=25, close-charge-within-bound=16",
                    "input sha256:    077ab07ebdf9c4dce9d202e10b19231355bd129f96901637b65adaa53ba46ffe",
                    "residual sha256: d63919452f2072adbb0e58a68c2fcae4cc4b883c535d910d7b15dfe4a8ce93d8",
                    "rules sha256: 9e570901b6bd488d190870af2bcd3c2bcfd7d65bc13a6e533a5ede6cb1d2297b",
                    "shadowed: close-resolution-detector, close-binary-detector",
                    "unmatched: hold-oracle-disagreement, hold-status-not-ok, close-local-detector",
                    "charge closed 760372, residual 240898596, residual share 240898596/241658968",
                    "closure: closed=True preperiod=1 period=1 idempotent=True",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py: exit code is not "
            "0, the command cannot run, stdout lacks any of the 9 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C04",
        "pack_side/residual_dual_specialize_note.md",
        "On the 136 ledger with fallback_charge dynamic: closed 0/97, open 97; "
        "undecidable close-pre-branch-exit 25, close-charge-within-bound 72; "
        "closure preperiod 0, period 1.",
        EXECUTABLE,
        (
            Step(
                ("residual_dual_specialize.py", "--dynamic", "fallback_charge"),
                0,
                (
                    "rows: 97  closed: 0  held: 0  open: 97",
                    "residual sha256: 5ae940daaddd9ab0df1ac62c8091e48c68ecbf7baf0f1e113845e28e81586df8",
                    "undecidable: close-pre-branch-exit=25, close-charge-within-bound=72",
                    "closure: closed=True preperiod=0 period=1 idempotent=True",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --dynamic "
            "fallback_charge: exit code is not 0, the command cannot run, stdout "
            "lacks any of the 4 expected marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C05",
        "pack_side/residual_dual_specialize_note.md",
        "The recorded receipt file holds six receipts; with the declared "
        "receipt rule set, all keys known: closed 6/6; close-native-event-record "
        "shadowed; three clauses unmatched; Qstar and center absent.",
        EXECUTABLE,
        (
            Step(
                ("residual_dual_specialize.py", "--receipts"),
                0,
                (
                    "source: receipts_v0_recorded.jsonl",
                    "rows: 6  closed: 6  held: 0  open: 0",
                    "closed by: close-deferred-holonomy-withheld=3, close-live-empty-sink=3",
                    "input sha256:    214f241b748b82413e2c51ac133b527491acf0a56bc0e426d0d5009d6bc54cfd",
                    "residual sha256: 4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
                    "rules sha256: 45f67187aa38fadb5784786662ff636410aeb14146900629e407362050ca4093",
                    "shadowed: close-native-event-record",
                    "unmatched: hold-run-not-successful, close-pump-live, hold-load-above-soft-threshold",
                    "schema keys absent on every receipt: Qstar, center",
                ),
            ),
        ),
        (
            (
                "pack_side/receipts_v0_recorded.jsonl",
                "710ebd2c58e51743a79b8b17ef31aad67fe57329174bf2c89a3f378d945665e0",
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --receipts: exit "
            "code is not 0, the command cannot run, stdout lacks any of the 9 "
            "expected marker(s); or pack_side/receipts_v0_recorded.jsonl is "
            "missing or its sha256 is not 710ebd2c58e5; otherwise "
            "not-yet-falsified"
        ),
    ),
    Claim(
        "C06",
        "pack_side/residual_dual_specialize_note.md",
        "On the six recorded receipts with thesis dynamic: closed 0/6, open 6; "
        "undecidable close-deferred-holonomy-withheld 3, close-live-empty-sink 3; "
        "closure preperiod 0, period 1.",
        EXECUTABLE,
        (
            Step(
                ("residual_dual_specialize.py", "--receipts", "--dynamic", "thesis"),
                0,
                (
                    "rows: 6  closed: 0  held: 0  open: 6",
                    "residual sha256: e86c80d4e8c2fd2dada47adecfecbaa168435d61045b7b11c8e69e4d7c749177",
                    "undecidable: close-deferred-holonomy-withheld=3, close-live-empty-sink=3",
                    "colder-live: open; pending close-live-empty-sink; then close-native-event-record",
                    "closure: closed=True preperiod=0 period=1 idempotent=True",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --receipts "
            "--dynamic thesis: exit code is not 0, the command cannot run, stdout "
            "lacks any of the 5 expected marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C07",
        "pack_side/residual_dual_specialize_note.md",
        "Split record of the six recorded receipts, all keys known: spec sha256 "
        "8ba86b36b2bd, input sha256 214f241b748b, derivation sha256 71ec6117d24e; "
        "--verify passes all seven checks.",
        EXECUTABLE,
        (
            Step(
                ("residual_dual_specialize.py", "--receipts", "--emit-split"),
                0,
                ('"format": "pack-side.residual-specialize-split.v0"',),
            ),
            Step(
                ("residual_dual_specialize.py", "--verify", "{split}"),
                0,
                (
                    "verified: True",
                    "spec sha256:       8ba86b36b2bd9cc68ce2c5a74b02f4a222c8d2452065718f91a5b139f52b3139",
                    "input sha256:      214f241b748b82413e2c51ac133b527491acf0a56bc0e426d0d5009d6bc54cfd",
                    "derivation sha256: 71ec6117d24e88e1b4487829321b4814eb93e97bc6e978a5d808dcd4fcc385d3",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --receipts "
            "--emit-split: exit code is not 0, the command cannot run, stdout "
            "lacks any of the 1 expected marker(s); or python3 "
            "residual_dual_specialize.py --verify SPLIT.json: exit code is not 0, "
            "the command cannot run, stdout lacks any of the 4 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C08",
        "pack_side/residual_dual_specialize_note.md",
        "Split record of the six recorded receipts, thesis dynamic: derivation "
        "sha256 6a2075af8fd4; --verify passes all seven checks.",
        EXECUTABLE,
        (
            Step(
                ("residual_dual_specialize.py", "--receipts", "--emit-split", "--dynamic", "thesis"),
                0,
            ),
            Step(
                ("residual_dual_specialize.py", "--verify", "{split}"),
                0,
                (
                    "verified: True",
                    "spec sha256:       8ba86b36b2bd9cc68ce2c5a74b02f4a222c8d2452065718f91a5b139f52b3139",
                    "derivation sha256: 6a2075af8fd4898fa037e7a7ac38759094d1f756d108053f6f833cfbef12872f",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --receipts "
            "--emit-split --dynamic thesis: exit code is not 0, the command "
            "cannot run; or python3 residual_dual_specialize.py --verify "
            "SPLIT.json: exit code is not 0, the command cannot run, stdout lacks "
            "any of the 3 expected marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C09",
        "pack_side/residual_dual_specialize_note.md",
        "Split record of the 136 ledger, all residual columns known: spec sha256 "
        "0087f84d3859, input sha256 077ab07ebdf9, derivation sha256 b4dc1c7b1154; "
        "--verify passes all seven checks.",
        EXECUTABLE,
        (
            Step(("residual_dual_specialize.py", "--emit-split"), 0),
            Step(
                ("residual_dual_specialize.py", "--verify", "{split}"),
                0,
                (
                    "verified: True",
                    "spec sha256:       0087f84d38591efc5d85e0304ebc731c3cffd0e5fc465c6d0cee17d41e98208c",
                    "input sha256:      077ab07ebdf9c4dce9d202e10b19231355bd129f96901637b65adaa53ba46ffe",
                    "derivation sha256: b4dc1c7b11542d02f0ce8e7d53b821fb58b91052271d9a501923b2f9c9984da9",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --emit-split: exit "
            "code is not 0, the command cannot run; or python3 "
            "residual_dual_specialize.py --verify SPLIT.json: exit code is not 0, "
            "the command cannot run, stdout lacks any of the 4 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C10",
        "pack_side/residual_dual_specialize_note.md",
        "Split record of the 136 ledger, fallback_charge dynamic: derivation "
        "sha256 caf7688ae1f3; --verify passes all seven checks.",
        EXECUTABLE,
        (
            Step(("residual_dual_specialize.py", "--emit-split", "--dynamic", "fallback_charge"), 0),
            Step(
                ("residual_dual_specialize.py", "--verify", "{split}"),
                0,
                (
                    "verified: True",
                    "derivation sha256: caf7688ae1f32d7c131875a21632f5b179825b27bac1f182e178b2ce190a41c0",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --emit-split "
            "--dynamic fallback_charge: exit code is not 0, the command cannot "
            "run; or python3 residual_dual_specialize.py --verify SPLIT.json: "
            "exit code is not 0, the command cannot run, stdout lacks any of the "
            "2 expected marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C11",
        "pack_side/ris13_residuals.md",
        "RIS-13 residual statements; numerical values author-reported and unconfirmed.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if a "
            "rerun of the RIS-13 statements gives values other than the "
            "author-reported ones; the audit does not run it"
        ),
    ),
    Claim(
        "C12",
        "pack_side/address_first_companion_records.md",
        "Address-first and Self-Return companion records; nothing rerun, rebuilt or measured.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if the "
            "companion records, rebuilt or measured, differ from what the note "
            "records; the audit does not run it"
        ),
    ),
    Claim(
        "C13",
        "pack_side/language_companion_references.md",
        "Language companion references; nothing rerun.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if the "
            "cited language papers do not say what the note reports; the audit "
            "does not run it"
        ),
    ),
    Claim(
        "C14",
        "pack_side/lean_derivation_scope_note.md",
        "Lean derivation scope note; values as reported by an audit of the pin, not re-run for the note.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if a Lean "
            "build at the pin gives results other than the reported ones; the "
            "audit does not run it"
        ),
    ),
    Claim(
        "C15",
        "pack_side/second_checker_note.md",
        "Second checker note; command, exit status and negative corpus as documented by the tool.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if the "
            "documented command, exit status or negative corpus differs when "
            "rerun; the audit does not run it"
        ),
    ),
    Claim(
        "C16",
        "pack_side/spookyprimes_lean_skeleton.md",
        "SpookyPrimes Lean skeleton note; numerical results reported by the repository.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if the "
            "repository's numerical results differ when recomputed; the audit "
            "does not run it"
        ),
    ),
    Claim(
        "C17",
        "pack_side/closed_structure_shared_residual.md",
        "Closed-structure shared residual; named adjacency only.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if the "
            "named adjacency does not hold as the note states it; the audit does "
            "not run it"
        ),
    ),
    Claim(
        "C18",
        "pack_side/mnet_residual_note.md",
        "Mnet residual note; invariant suite read as a standalone record.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if the "
            "invariant suite, read as a standalone record, differs from the note; "
            "the audit does not run it"
        ),
    ),
    Claim(
        "C19",
        "pack_side/residual_packing_note.md",
        "Residual-control packing definition note.",
        COMMENTARY,
        kill_condition=(
            "manual falsification only (no executable check): falsified if the "
            "residual-control packing definition differs from the note; the audit "
            "does not run it"
        ),
    ),
    Claim(
        "C20",
        "pack_side/quiet_center_log.md",
        "Separate stdlib verifier, sharing no code with "
        "residual_dual_specialize.py, rebuilds the split record of the six "
        "recorded receipts with the declared receipt rule set: spec sha256 "
        "8ba86b36b2bd, input sha256 214f241b748b, derivation sha256 "
        "71ec6117d24e; its replay checks pass, and the three digests match "
        "the prefixes anchored in quiet_center_log.md.",
        EXECUTABLE,
        (
            Step(
                ("verify_split_record.py", "--receipts"),
                0,
                (
                    "verified: True",
                    "  anchor: ok",
                    "spec sha256:       8ba86b36b2bd9cc68ce2c5a74b02f4a222c8d2452065718f91a5b139f52b3139",
                    "input sha256:      214f241b748b82413e2c51ac133b527491acf0a56bc0e426d0d5009d6bc54cfd",
                    "derivation sha256: 71ec6117d24e88e1b4487829321b4814eb93e97bc6e978a5d808dcd4fcc385d3",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 verify_split_record.py --receipts: exit code is "
            "not 0, the command cannot run, stdout lacks any of the 5 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C21",
        "pack_side/checked_negative_results.md",
        "Checked negative result N01: the split record of the 136 ledger "
        "passes the separate verifier's internal checks but does not match "
        "the digests anchored in quiet_center_log.md (spec sha256 "
        "0087f84d3859, input sha256 077ab07ebdf9, derivation sha256 "
        "b4dc1c7b1154 against anchored 8ba86b36b2bd, 214f241b748b, "
        "71ec6117d24e); verify_split_record.py exits 1 with anchor: FAILED.",
        EXECUTABLE,
        (
            Step(("residual_dual_specialize.py", "--emit-split"), 0),
            Step(
                ("verify_split_record.py", "--record", "{split}"),
                1,
                (
                    "  anchor: FAILED",
                    "spec sha256:       0087f84d38591efc5d85e0304ebc731c3cffd0e5fc465c6d0cee17d41e98208c",
                    "input sha256:      077ab07ebdf9c4dce9d202e10b19231355bd129f96901637b65adaa53ba46ffe",
                    "derivation sha256: b4dc1c7b11542d02f0ce8e7d53b821fb58b91052271d9a501923b2f9c9984da9",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 residual_dual_specialize.py --emit-split: exit "
            "code is not 0, the command cannot run; or python3 "
            "verify_split_record.py --record SPLIT.json: exit code is not 1, the "
            "command cannot run, stdout lacks any of the 4 expected marker(s); "
            "otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C22",
        "pack_side/open_row_residual_structure_note.md",
        "The 56 open rows of the 136 ledger (97 rows, 41 closed) split by "
        "family into mod3-tseitin/unbalanced 4, random3sat/4.26 22, "
        "suffix/drop-clause 10, suffix/flip-literal 10, suffix/rename-to-fresh "
        "10, with open charge sum 240898596; every clause of the declared rule "
        "set is false on every open row, so all 56 share one reachability "
        "signature and each has an empty residual program.",
        EXECUTABLE,
        (
            Step(
                ("open_row_residual_structure.py",),
                0,
                (
                    "rows: 97  closed: 41  held: 0  open: 56",
                    "open charge sum: 240898596",
                    "mod3-tseitin/unbalanced  4  127981  155761  1593607",
                    "random3sat/4.26  22  102905  2751055.5  102030113",
                    "suffix/drop-clause  10  156292  441800  3763043",
                    "suffix/flip-literal  10  156292  441800  3779737",
                    "suffix/rename-to-fresh  10  156292  441800  3750003",
                    "empty residual program on every row: True",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 open_row_residual_structure.py: exit code is "
            "not 0, the command cannot run, stdout lacks any of the 8 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C23",
        "pack_side/prefix_baseline_attribution_note.md",
        "The 36 perturbed-suffix rows of the 136 ledger (30 open, 6 closed) set "
        "beside the six recorded prefix-only baselines: the 30 open suffix rows "
        "split into 18 prefix_attributed (ov0: n20, n30, n40; diff 0, identical "
        "across flip, drop and rename) and 12 prefix_plus_suffix_excess (n30-ov4, "
        "n40-ov4), with excess ratios from 902423/669141 to 90281/60831; the 6 "
        "closed suffix rows are n20-ov4.",
        EXECUTABLE,
        (
            Step(
                ("prefix_baseline_attribution.py",),
                0,
                (
                    "rows: 97  closed: 41  held: 0  open: 56",
                    "perturbed suffix rows: 36  open: 30  closed: 6",
                    "attribution: prefix_attributed 18  prefix_plus_suffix_excess 12  closed 6",
                    "excess ratio range: 902423/669141 .. 90281/60831",
                    "n20-ov0  167659  6  6  0  6  0  0  0  True",
                    "n30-ov4  669141  6  6  0  0  6  233282  323950  False",
                    "n40-ov4  2771003  6  6  0  0  6  975960  1008734  False",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 prefix_baseline_attribution.py: exit code is "
            "not 0, the command cannot run, stdout lacks any of the 7 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C24",
        "pack_side/second_pass_specialization_note.md",
        "Second-pass specialization of the 136-ledger rule set (7 clauses) and the "
        "recorded-receipt rule set (6 clauses): each pass-1 residual rule set has "
        "2 clauses, pass 2 changes nothing (fixpoint on both rule sets), and the "
        "original and specialized residual rule sets agree on 97/97 ledger rows "
        "and 6/6 recorded receipts with 0 mismatches; 6 uncovered stages are "
        "listed beside the equivalence verdict.",
        EXECUTABLE,
        (
            Step(
                ("second_pass_specialization.py", "--verify"),
                0,
                (
                    "ledger (ledger_136_rules(100000)):",
                    "specialized residual rule set: 2  close-pre-branch-exit, close-charge-within-bound",
                    "specialized residual rule set: 2  close-deferred-holonomy-withheld, close-live-empty-sink",
                    "equivalence summary: ledger 97/97 equivalent, mismatches 0; receipts 6/6 equivalent, mismatches 0",
                    "fixpoint on both rule sets: True",
                    "uncovered stages (6):",
                    "verify: ok",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 second_pass_specialization.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 7 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C25",
        "pack_side/recorded_receipt_residual_note.md",
        "Recorded-receipt residual on the six recorded receipts: the three unmatched "
        "receipt clauses (hold-run-not-successful, close-pump-live, "
        "hold-load-above-soft-threshold) are decidable and false on 18/18 "
        "clause-receipt pairs, with 0 schema gaps and 0 recording gaps; Qstar and "
        "center are absent on 6/6 receipts and are not needed by the three clauses; "
        "7 uncovered stages are listed beside the verdict.",
        EXECUTABLE,
        (
            Step(
                ("recorded_receipt_residual.py", "--verify"),
                0,
                (
                    "receipts: 6  closed: 6  held: 0  open: 0",
                    "unmatched clauses: hold-run-not-successful, close-pump-live, hold-load-above-soft-threshold",
                    "clause-receipt pairs: 18  decidable: 18  false: 18  unknown: 0",
                    "absence: schema gaps 0  recording gaps 0  no absence 18",
                    "absent schema keys needed by the three clauses: (none)",
                    "uncovered stages (7):",
                    "verify: ok",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 recorded_receipt_residual.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 7 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C26",
        "pack_side/operand_order_hypothesis_scan_note.md",
        "Operand-order / unstated-hypothesis scan: the declared parameters of eight "
        "pack-side residual records are listed; bound probes 50000, 100000, 200000 "
        "and 1000000 give 63, 56, 37 and 22 open ledger rows; all 5040 ledger rule "
        "orders and all 720 receipt rule orders keep the same closed set, while "
        "3360 and 480 orders credit a different clause; 8 uncovered stages are "
        "listed beside the verdict.",
        EXECUTABLE,
        (
            Step(
                ("operand_order_hypothesis_scan.py", "--verify"),
                0,
                (
                    "declared ledger partition: closed 41  held 0  open 56",
                    "bound 50000: closed 34  held 0  open 63",
                    "bound changes ledger partition: True",
                    "rule-order probes (ledger): permutations 5040  distinct closed sets 1  closed set unchanged: True  distinct closed-by attributions 4  orders with a different credited clause 3360",
                    "rule-order probes (receipts): permutations 720  distinct closed sets 1  closed set unchanged: True  distinct closed-by attributions 4  orders with a different credited clause 480",
                    "uncovered stages (8):",
                    "verify: ok",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 operand_order_hypothesis_scan.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 7 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C27",
        "pack_side/preregistered_checks_note.md",
        "Pre-registered checks of the executable audit rows: 24 executable rows "
        "each have a stored expected exit code and markers with a digest of that "
        "expectation; the live expectation matches the stored expectation on 24/24 "
        "rows, 15 spec changes are recorded, and each row records that the checked "
        "goal was fixed before the run; 7 uncovered stages are listed beside the verdict.",
        EXECUTABLE,
        (
            Step(
                ("preregistered_checks.py", "--verify"),
                0,
                (
                    "executable rows: 24  stored rows: 24  matched rows: 24",
                    "recorded spec changes: 15  spec changes used: 0",
                    "goal fixed before run: 24/24",
                    "uncovered stages (7):",
                    "verify: ok",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 preregistered_checks.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 5 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C28",
        "pack_side/negative_control_record_note.md",
        "Negative-control record for the executable audit rows: 24 executable rows "
        "each have one negative control run in a temporary copy, 24/24 unchanged "
        "baselines are accepted and 24/24 negative controls are rejected; audit "
        "integrity is not theorem truth; 9 uncovered stages are listed beside the verdict.",
        EXECUTABLE,
        (
            Step(
                ("negative_control_record.py", "--verify"),
                0,
                (
                    "executable rows: 24  negative controls: 24  rejected: 24  accepted: 0",
                    "unchanged baselines accepted: 24/24",
                    "unfinished or baseline failed: 0",
                    "source files unchanged: True",
                    "audit integrity is not theorem truth",
                    "uncovered stages (9):",
                    "verify: ok",
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 negative_control_record.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 7 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C29",
        "pack_side/open_row_quotient_note.md",
        "Open-row quotient by prefix-only baseline charge: 56 open rows form 41 groups, "
        "3 prefix charge classes covering 18 rows and 38 singleton rows; this is "
        "grouping by prefix-only baseline charge, not formula equivalence; every row in the "
        "partition stays open; 5 uncovered stages are listed beside the verdict.",
        EXECUTABLE,
        (
            Step(
                ("open_row_quotient.py", "--verify"),
                0,
                (
                    'rows: 97  closed: 41  held: 0  open: 56',
                    'declared bound: 100000',
                    'prefix charge classes: 3  rows in prefix charge classes: 18  singleton groups: 38  groups: 41',
                    'label: grouping by prefix-only baseline charge, not formula equivalence',
                    'named residual rows: 38',
                    'ov4 excess-charge suffix rows: 12  SAT: 0  UNSAT: 12',
                    'random3sat/4.26: 22  SAT: 10  UNSAT: 12',
                    'mod3-tseitin/unbalanced: 4  SAT: 0  UNSAT: 4',
                    'uncovered stages (5):',
                    'verify: ok',
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 open_row_quotient.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 10 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C30",
        "pack_side/mod3_tseitin_gf3_note.md",
        'Mod3-Tseitin GF(3) check: 24 stored CNFs decode, 12 unbalanced with vertex-side sums (1,0) and 12 balanced with vertex-side sums (0,0); 4 open unbalanced rows carry an immediate GF(3) imbalance obstruction and stay open; upstream det_affine at pinned ca37916 recognizes parity over GF(2) only; N09 records detector silence in 280/280 cells on 56 open rows and 0/7 ledger rules reading det_pair or det_affine; 5 uncovered stages are listed beside the verdict.',
        EXECUTABLE,
        (
            Step(
                ("mod3_tseitin_gf3.py", "--verify"),
                0,
                (
                    'rows: 97  closed: 41  held: 0  open: 56',
                    'declared bound: 100000',
                    'decoded mod3-tseitin CNFs: 24',
                    'unbalanced: 12  side sums mod 3: (1,0)',
                    'balanced: 12  side sums mod 3: (0,0)',
                    'open rows with immediate GF(3) imbalance obstruction: 4',
                    'upstream det_affine (pinned ca37916): parity over GF(2) only; det_affine silent: 24/24',
                    'N09 detector silence: 280/280 cells on 56 open rows; ledger rules reading det_pair or det_affine: 0/7',
                    'uncovered stages (5):',
                    'verify: ok',
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 mod3_tseitin_gf3.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 10 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C31",
        "pack_side/dual_checker_agreement_note.md",
        'Dual-checker agreement record over C01-C30, C32 and C33: 21 two-checker rows agree with both checkers passing, of which 20 are consistency checks only because the checkers share code or inputs and 1 (C01) is independent only in code files and input files; C01 second checker runs residual_dual_order.py and compares against that output (second_checker_compares_with_first_output = true), and both C01 checkers hold their own copies of the same examples; 0 disagreements; 3 pairs share code and 20 pairs share inputs; 2 single-checker rows are not counted as agreements; 9 commentary-only rows have no checker; a disagreement is a failed row and nothing is repaired; 8 uncovered stages are listed beside the verdict.',
        EXECUTABLE,
        (
            Step(
                ("dual_checker_agreement.py", "--json", "--verify"),
                0,
                (
                    '"audit_rows_covered": 32,',
                    '"two_checker_rows": 21',
                    '"single_checker_rows": 2,',
                    '"commentary_only_rows": 9,',
                    '"consistency_checks": 20,',
                    '"independent_agreements": 1,',
                    '"disagreements": 0,',
                    '"failed_rows": 0,',
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 dual_checker_agreement.py --json --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 8 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C32",
        "pack_side/kernel_liveness_record_note.md",
        'Kernel switch liveness record: the frozen kernel is run read-only from the 3 published starts; the noise floor of each start is measured over 8 floor probes (colder: node_E 1.44e-01, mean_E 6.80e-04); 13 switches give 234 cells: zero 53, noise 10, WEAK 34, LIVE 119, structural-zero 18; holonomy off moves per-node energy by 5.02e-01 (LIVE from cold and hot, WEAK from colder) while its direct term moves mean(E) by exactly 0; 4 structural zeros (Z1-Z4) are never promoted; the kernel RTOL 1e-05 sits below the measured colder floor, recorded as an observation only; every row stays open; 8 uncovered stages are listed beside the verdict.',
        EXECUTABLE,
        (
            Step(
                ("kernel_liveness_record.py", "--verify"),
                0,
                (
                    'kernel liveness record (pack-side.kernel-liveness-record.v0)',
                    'floor colder: node_E 1.44e-01  mean_E 6.80e-04  ema 6.48e-04  replayed_gate_fraction 0.00e+00',
                    'cold holonomy: node_E 5.02e-01 LIVE  mean_E 3.94e-03 LIVE  replayed_gate_fraction 0.00e+00 zero',
                    'switch cells: 234  zero 53  noise 10  WEAK 34  LIVE 119  structural-zero 18',
                    'structural zeros: Z1, Z2, Z3, Z4',
                    'readers of theta[2]: clock_rate_2',
                    'gate reads: mean(E)',
                    'kernel RTOL 1e-05 below measured colder floor (ema) 6.48e-04: True (observation only)',
                    'rows closed: 0  bound: 100000',
                    'uncovered stages (8):',
                    'verify: ok',
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 kernel_liveness_record.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 11 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
    Claim(
        "C33",
        "pack_side/gate_timing_record_note.md",
        "Gate timing record: the frozen kernel is run read-only from the 3 published starts; the gate state lives in a HysteresisGate closure outside the solver state vector (G1-G5); from colder the crossing is at 11.7034, the integrator's gate flips open on a rejected trial step at 14.3410 and is in use from 9.8635, a gap of -1.8399 outside the time floor 3.40e-03 at every probe; per-node energy differs from an event replay by 7.59e-02, above the replay floor 1.14e-04 and below the liveness floor 1.44e-01; the close branch fires from no start; conv and pol are recorded as pack-side readouts, not receipt keys; every row stays open; 9 uncovered stages are listed beside the verdict.",
        EXECUTABLE,
        (
            Step(
                ("gate_timing_record.py", "--verify"),
                0,
                (
                    'gate timing record (pack-side.gate-timing-record.v0)',
                    'gate state statements: G1, G2, G3, G4, G5',
                    'colder: open at start False  crossing 11.7034  earliest open-gate evaluation 9.8635  gap -1.8399  time floor 3.40e-03',
                    'colder: integrator gate flips open at trial stage t=14.3410, on a rejected step: True; replayed gate opens at 12.0150',
                    'colder divergence: node_E 7.59e-02  replay floor 1.14e-04  liveness floor 1.44e-01  above replay floor True  above liveness floor False',
                    'close branch (GATE_OFF 0.42) fired: cold False  colder False  hot False',
                    'conv (pack-side readout, not a receipt key): cold 0.300 -> 27.426  colder 0.300 -> 26.614  hot 0.300 -> 28.509',
                    'pol (pack-side readout, not a receipt key): cold 0.104 -> 0.044  colder 0.061 -> 0.093  hot 0.159 -> 0.080',
                    'rows closed: 0  bound: 100000',
                    'uncovered stages (9):',
                    'verify: ok',
                ),
            ),
        ),
        kill_condition=(
            "falsified if python3 gate_timing_record.py --verify: exit code "
            "is not 0, the command cannot run, stdout lacks any of the 11 expected "
            "marker(s); otherwise not-yet-falsified"
        ),
    ),
)


def declared_checks(c: Claim) -> dict[str, int]:
    """Count the checks a claim declares: exit codes, stdout markers, digests."""
    exit_codes = len(c.steps)
    markers = sum(len(s.stdout_markers) for s in c.steps)
    digests = sum(s.stdout_sha256 is not None for s in c.steps) + sum(
        s.file_sha256 is not None for s in c.steps
    ) + len(c.file_checks)
    return {
        "exit_codes": exit_codes,
        "markers": markers,
        "digests": digests,
        "content": markers + digests,
    }


def check_profiles(claims: Sequence[Claim], profiles: dict[str, tuple[str, str]]) -> None:
    """Fail closed on a missing, invalid, or inconsistent verification profile."""
    ids = {c.claim_id for c in claims}
    missing = sorted(ids - set(profiles))
    extra = sorted(set(profiles) - ids)
    if missing or extra:
        raise AuditError(
            "verification profiles do not match the claim registry: missing %s, extra %s. "
            "No partial result." % (missing, extra)
        )
    for c in claims:
        prof = profiles[c.claim_id]
        if not isinstance(prof, tuple) or len(prof) != 2:
            raise AuditError(f"{c.claim_id}: verification profile must be (checked_by, reaches). No partial result.")
        checked_by, reaches = prof
        if checked_by not in CHECKED_BY_VALUES:
            raise AuditError(f"{c.claim_id}: invalid checked_by {checked_by!r}. No partial result.")
        if reaches not in REACHES_VALUES:
            raise AuditError(f"{c.claim_id}: invalid reaches {reaches!r}. No partial result.")
        if c.kind == EXECUTABLE:
            if checked_by == CHECKED_BY_NONE:
                raise AuditError(f"{c.claim_id}: executable-recheck with checked_by 'none'. No partial result.")
            if reaches == REPO_NOTE_ONLY:
                raise AuditError(f"{c.claim_id}: executable-recheck with reaches 'repo-note-only'. No partial result.")
            if declared_checks(c)["content"] == 0:
                raise AuditError(
                    f"{c.claim_id}: executable-recheck declares no output marker or digest to compare "
                    "(empty check). No partial result."
                )
        if c.kind == COMMENTARY:
            if checked_by != CHECKED_BY_NONE:
                raise AuditError(f"{c.claim_id}: commentary-only with checked_by {checked_by!r}. No partial result.")
            if reaches != REPO_NOTE_ONLY:
                raise AuditError(f"{c.claim_id}: commentary-only with reaches {reaches!r}. No partial result.")


def check_registry(claims: Sequence[Claim], repo: Path = REPO) -> None:
    ids = [c.claim_id for c in claims]
    if len(ids) != len(set(ids)):
        raise AuditError("duplicate claim ID. No partial result.")
    for c in claims:
        if c.kind not in KINDS:
            raise AuditError(f"{c.claim_id}: unknown claim kind {c.kind!r}. No partial result.")
        if c.kind == EXECUTABLE and not c.steps and not c.file_checks:
            raise AuditError(f"{c.claim_id}: executable claim without a command. No partial result.")
        if c.kind == COMMENTARY and (c.steps or c.file_checks):
            raise AuditError(f"{c.claim_id}: commentary-only claim carries a command. No partial result.")
        if not isinstance(c.kill_condition, str) or c.kill_condition.strip() == "":
            raise AuditError(f"{c.claim_id}: kill_condition must be a non-empty string. No partial result.")
        if not isinstance(c.human_reviewed, bool):
            raise AuditError(f"{c.claim_id}: human_reviewed must be yes or no. No partial result.")
        if not (repo / c.source).is_file():
            raise AuditError(f"{c.claim_id}: source file {c.source} not found. No partial result.")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def audit_digest(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "audit_sha256"}
    return hashlib.sha256(canonical_json(body).encode("ascii")).hexdigest()


def _run(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=CLAIM_TIMEOUT_S,
        check=False,
    )


def unfinished_entry(check: str, reason: str, module: str | None = None) -> dict[str, Any]:
    """One unfinished check: the check, its reason, and the time limit in force."""
    if reason not in UNFINISHED_REASONS:
        raise AuditError(f"unknown unfinished reason {reason!r}. No partial result.")
    entry: dict[str, Any] = {"check": check, "reason": reason, "limit_s": CLAIM_TIMEOUT_S}
    if reason == UNFINISHED_UNAVAILABLE:
        entry["module"] = module or "unknown"
    return entry


def unfinished_text(entry: dict[str, Any]) -> str:
    reason = entry["reason"]
    if reason == UNFINISHED_UNAVAILABLE:
        reason = f"{reason} ({entry['module']})"
    return f"{entry['check']}: {reason}; limit {entry['limit_s']} s"


def _unfinished_from_exception(check: str, exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, subprocess.TimeoutExpired):
        return unfinished_entry(check, UNFINISHED_TIMEOUT)
    if isinstance(exc, MemoryError) or (isinstance(exc, OSError) and exc.errno in _RESOURCE_ERRNOS):
        return unfinished_entry(check, UNFINISHED_RESOURCE_LIMIT)
    return unfinished_entry(check, UNFINISHED_NOT_RUN)


def _missing_module(out: str) -> str:
    m = re.search(r"No module named '([A-Za-z0-9_]+)", out)
    return m.group(1) if m else "unknown"


def normalize_stdout(text: str, repo: Path) -> str:
    """Drop checkout-specific and wall-clock content before hashing stdout.

    The repository root is replaced by `<repo>`, and the numbers on a
    `solver_ms` line (wall-clock timings) are replaced by `<timing>`.
    Marker checks read the unmodified stdout.
    """
    text = text.replace(str(repo.resolve()), "<repo>")
    return re.sub(
        r"^(solver_ms\b[^\n]*\):).*$", r"\1 <timing>", text, flags=re.MULTILINE
    )


_DUAL_CAPTURE: ContextVar[dict[str, Any] | None] = ContextVar("dual_capture", default=None)


# Claims whose stored kernel values are also rerun on the kernel for a spot set.
SPOT_CHECK = "kernel spot rerun"
KERNEL_SPOT_RERUNS = {
    "C32": "kernel_liveness_record.py",
    "C33": "gate_timing_record.py",
}


def _kernel_liveness_spot(repo: Path) -> dict[str, Any]:
    """Rerun the C32 spot set on the kernel through kernel_liveness_record.py."""
    return _kernel_spot(repo, KERNEL_SPOT_RERUNS["C32"])


def _kernel_spot(repo: Path, script: str) -> dict[str, Any]:
    """Rerun the spot set of a kernel record script on the kernel.

    Exit 0 with the ok marker: passed. Exit 2 with the unavailable marker
    (numpy or scipy missing): unavailable, not a pass. Anything else: failed.
    """
    args = [script, "--spot-rerun"]
    command = "python3 " + " ".join(args)
    try:
        proc = _run(args, repo / "pack_side")
    except (OSError, MemoryError, subprocess.TimeoutExpired) as exc:
        entry = _unfinished_from_exception(SPOT_CHECK, exc)
        if entry["reason"] in UNFINISHED_STOPPED:
            return {"command": command, "exit_code": None, "status": UNFINISHED,
                    "problems": [], "unfinished": [entry]}
        return {"command": command, "exit_code": None, "status": "failed",
                "problems": [f"could not run ({type(exc).__name__})"],
                "unfinished": [entry]}
    out = proc.stdout
    unfinished: list[dict[str, Any]] = []
    if proc.returncode == 0 and "spot rerun: ok" in out:
        status, problems = PASSED, []
    elif proc.returncode == 2 and "spot rerun: unavailable" in out and "not a pass" in out:
        status, problems = UNAVAILABLE, []
        unfinished.append(unfinished_entry(SPOT_CHECK, UNFINISHED_UNAVAILABLE, _missing_module(out)))
    elif proc.returncode in _RESOURCE_SIGNALS:
        status, problems = UNFINISHED, []
        unfinished.append(unfinished_entry(SPOT_CHECK, UNFINISHED_RESOURCE_LIMIT))
    else:
        status = "failed"
        problems = [f"exit {proc.returncode}"] + [
            line for line in out.splitlines() if line.startswith("problem: ") or "FAILED" in line
        ][:12]
    return {"command": command, "exit_code": proc.returncode, "status": status, "problems": problems,
            "unfinished": unfinished}


def _check_step(step: Step, cwd: Path, split: Path, problems: list[str],
                unfinished: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if unfinished is None:
        unfinished = []
    args = [a.replace("{split}", str(split)) for a in step.args]
    try:
        proc = _run(args, cwd)
    except (OSError, MemoryError, subprocess.TimeoutExpired) as exc:
        entry = _unfinished_from_exception(step.display(), exc)
        if entry["reason"] not in UNFINISHED_STOPPED:
            problems.append(f"{step.display()}: could not run ({type(exc).__name__})")
        unfinished.append(entry)
        return {"command": step.display(), "exit_code": None, "compared": {"exit_codes": 0, "markers": 0, "digests": 0}}
    if proc.returncode in _RESOURCE_SIGNALS and proc.returncode != step.exit_code:
        # Stopped for a resource limit: the check did not finish, nothing is compared.
        unfinished.append(unfinished_entry(step.display(), UNFINISHED_RESOURCE_LIMIT))
        return {"command": step.display(), "exit_code": proc.returncode,
                "compared": {"exit_codes": 0, "markers": 0, "digests": 0}}
    if proc.returncode != step.exit_code:
        problems.append(f"{step.display()}: exit {proc.returncode}, expected {step.exit_code}")
    for m in step.stdout_markers:
        if m not in proc.stdout:
            problems.append(f"{step.display()}: missing marker {m!r}")
    captured = _DUAL_CAPTURE.get()
    if captured is not None and tuple(step.args) == ("dual_checker_agreement.py", "--json", "--verify"):
        captured["output"] = (proc.returncode, proc.stdout, str(cwd.resolve()))
    out_sha = _sha(normalize_stdout(proc.stdout, cwd.parent).encode("utf-8"))
    if step.stdout_sha256 is not None and out_sha != step.stdout_sha256:
        problems.append(f"{step.display()}: stdout sha256 differs")
    if "--emit-split" in step.args:
        split.write_text(proc.stdout, encoding="utf-8")
    if step.file_sha256 is not None:
        got = _sha(split.read_bytes()) if split.is_file() else None
        if got != step.file_sha256:
            problems.append(f"{step.display()}: split file sha256 differs")
    compared = {
        "exit_codes": 1,
        "markers": len(step.stdout_markers),
        "digests": (step.stdout_sha256 is not None) + (step.file_sha256 is not None),
    }
    return {
        "command": step.display(),
        "exit_code": proc.returncode,
        "stdout_sha256": out_sha,
        "compared": compared,
    }


def _check_claim(c: Claim, repo: Path) -> dict[str, Any]:
    row: dict[str, Any] = {
        "claim_id": c.claim_id,
        "source": c.source,
        "summary": c.summary,
        "kind": c.kind,
        "command": c.command(),
        "human_reviewed": c.human_reviewed_text(),
        "kill_condition": c.kill_condition,
    }
    if c.kind == COMMENTARY:
        row["status"] = SKIPPED
        row["kill_status"] = NOT_CHECKED
        row["problems"] = []
        # Never run by design: skipped-unverified, not unfinished.
        row["unfinished"] = []
        return row
    problems: list[str] = []
    unfinished: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="claim-recheck-") as tmp:
        split = Path(tmp) / "SPLIT.json"
        for step in c.steps:
            if _stopped(unfinished):
                # A later step after a stopped one is not run; it may depend on the earlier output.
                unfinished.append(unfinished_entry(step.display(), UNFINISHED_NOT_RUN))
                continue
            runs.append(_check_step(step, repo / "pack_side", split, problems, unfinished))
    files = []
    for rel, want in c.file_checks:
        path = repo / rel
        got = _sha(path.read_bytes()) if path.is_file() else None
        if got != want:
            problems.append(f"{rel}: sha256 {got} differs from expected")
        files.append({"path": rel, "sha256": got})
    row["status"] = PASSED if not problems else FAILED
    row["kill_status"] = NOT_YET_FALSIFIED if not problems else FALSIFIED
    row["runs"] = runs
    if files:
        row["files"] = files
    row["problems"] = problems
    row["unfinished"] = unfinished
    row["_compared"] = {
        "exit_codes": sum(r["compared"]["exit_codes"] for r in runs),
        "markers": sum(r["compared"]["markers"] for r in runs),
        "digests": sum(r["compared"]["digests"] for r in runs) + len(c.file_checks),
    }
    return row


SEPARATE_PACK_CLAIMS = {
    "C01": "order",
    "C02": "ledger",
    "C03": "specialize",
    "C04": "specialize",
    "C05": "specialize",
    "C06": "specialize",
    "C07": "specialize",
    "C08": "specialize",
    "C09": "specialize",
    "C10": "specialize",
    "C22": "open-rows",
    "C23": "prefix-baseline",
    "C24": "second-pass",
    "C25": "recorded-receipt-residual",
    "C26": "operand-order",
    "C27": "preregistered",
    "C28": "negative-control",
    "C29": "open-row-quotient",
    "C30": "mod3-tseitin-gf3",
    "C31": "dual-checker-agreement",
    "C32": "kernel-liveness",
    "C33": "gate-timing",
}


def _stopped(unfinished: Sequence[dict[str, Any]]) -> bool:
    return any(u["reason"] in UNFINISHED_STOPPED for u in unfinished)


def _settle_unfinished(row: dict[str, Any]) -> None:
    """A row with an unfinished check is never passed.

    A row already failed by a check that ran and contradicted its claim stays
    failed. Otherwise a timeout, resource limit, or not-run entry makes the row
    unfinished with kill status not-checked, never failed or falsified; only
    unavailable entries make it unavailable with kill status not-checked.
    """
    if not row["unfinished"] or row["status"] == FAILED:
        return
    if any(u["reason"] != UNFINISHED_UNAVAILABLE for u in row["unfinished"]):
        row["status"] = UNFINISHED
        row["kill_status"] = NOT_CHECKED
    elif row["status"] == PASSED:
        row["status"] = UNAVAILABLE
        row["kill_status"] = NOT_CHECKED


def tally_problems(
    rows: Sequence[dict[str, Any]],
    summary: dict[str, Any],
    recorded: dict[str, list[dict[str, Any]]],
) -> list[str]:
    """Fail-closed check of the pass tally against the unfinished checks.

    A problem is reported when a row counted as passed has an unfinished
    check, when a row's unfinished list differs from the entries recorded
    when its checks ran, or when the passed or unfinished counts differ from
    a recount. Any problem makes the audit fail.
    """
    problems: list[str] = []
    for row in rows:
        cid = row["claim_id"]
        seen = recorded.get(cid, [])
        listed = row.get("unfinished")
        if listed != seen:
            problems.append(f"{cid}: unfinished list differs from the checks recorded as unfinished")
        if row["status"] == PASSED and (listed or seen):
            problems.append(f"{cid}: counted as passed with an unfinished check")
        for u in listed or []:
            if u.get("reason") not in UNFINISHED_REASONS:
                problems.append(f"{cid}: unfinished reason {u.get('reason')!r} outside the closed set")
    clean = sum(r["status"] == PASSED and not recorded.get(r["claim_id"]) for r in rows)
    if summary["passed"] != clean:
        problems.append(
            f"pass tally {summary['passed']} includes a row with an unfinished check "
            f"(rows passed with no unfinished check: {clean})"
        )
    if summary["unfinished"] != sum(len(v) for v in recorded.values()):
        problems.append("unfinished count differs from the checks recorded as unfinished")
    return problems


def audit(
    claims: Sequence[Claim] = CLAIMS,
    repo: Path = REPO,
    statements: Sequence[Any] | None = None,
    profiles: dict[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Run every claim and return the audit record (including audit_sha256).

    Each row also carries the statement-vs-source-note check from
    statement_anchor_check: the recorded and current source-note sha256, the
    listed statement anchors, and statement_status "anchored" or "drift".
    A drift (missing note, changed note, missing or uncovered anchor) makes
    the row failed, including a commentary-only row, which is then no longer
    skipped-unverified. Nothing is repaired.
    """
    check_registry(claims, repo)
    if profiles is None:
        profiles = PROFILES
    check_profiles(claims, profiles)
    import statement_anchor_check as sac

    if statements is None:
        statements = sac.STATEMENTS
    try:
        statement_rows = {r["claim_id"]: r for r in sac.check_all(claims, statements, repo)}
    except sac.StatementError as exc:
        raise AuditError(str(exc))
    captured: dict[str, Any] = {}

    def run_claims(selected: list[Claim]) -> dict[str, dict[str, Any]]:
        token = _DUAL_CAPTURE.set(captured)
        try:
            return {c.claim_id: _check_claim(c, repo) for c in selected}
        finally:
            _DUAL_CAPTURE.reset(token)

    full_dual = any(c.claim_id == "C31" for c in claims) and len(claims) > 1
    if full_dual:
        # Run the independent claim commands concurrently, preserving registry order.
        heavy = [c for c in claims if c.claim_id in ("C28", "C31")]
        light = [c for c in claims if c.claim_id not in ("C28", "C31")]
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(run_claims, [c]) for c in heavy]
            futures.append(pool.submit(run_claims, light))
            by_claim: dict[str, dict[str, Any]] = {}
            for future in futures:
                by_claim.update(future.result())
        rows = [by_claim[c.claim_id] for c in claims]
    else:
        token = _DUAL_CAPTURE.set(captured)
        try:
            rows = [_check_claim(c, repo) for c in claims]
        finally:
            _DUAL_CAPTURE.reset(token)
    for row in rows:
        st = statement_rows[row["claim_id"]]
        row["statement"] = {
            "status": st["statement_status"],
            "recorded_source_sha256": st["recorded_source_sha256"],
            "source_sha256": st["source_sha256"],
            "anchors": st["anchors"],
            "problems": st["problems"],
        }
        if st["statement_status"] != "anchored":
            row["status"] = FAILED
            row["kill_status"] = FALSIFIED
            row["problems"] = list(row["problems"]) + ["statement: " + p for p in st["problems"]]
    separate_ids = [c.claim_id for c in claims if c.claim_id in SEPARATE_PACK_CLAIMS]
    if separate_ids:
        import verify_pack_computations as vpc

        sections = sorted({SEPARATE_PACK_CLAIMS[cid] for cid in separate_ids})
        try:
            prior = captured.get("output")
            if prior is not None and prior[2] == str((repo / "pack_side").resolve()) \
                    and "dual-checker-agreement" in sections:
                verified = vpc.verify(sections, repo / "pack_side", repo / "harness" / "136" / "ledger.csv",
                                      repo / "pack_side" / "receipts_v0_recorded.jsonl",
                                      dual_checker_output=(prior[0], prior[1]))
            else:
                verified = vpc.verify(sections, repo / "pack_side", repo / "harness" / "136" / "ledger.csv",
                                      repo / "pack_side" / "receipts_v0_recorded.jsonl")
            pv = vpc.claim_results(verified)
        except vpc.PackVerifyError as exc:
            raise AuditError("separate verifier: %s" % exc)
        for row in rows:
            cid = row["claim_id"]
            if cid not in SEPARATE_PACK_CLAIMS:
                continue
            res = pv.get(cid, {"ok": False, "checks": 0,
                               "problems": ["no separate-verifier check ran for this claim"]})
            if cid not in pv or not res["checks"]:
                row["unfinished"] = list(row["unfinished"]) + [
                    unfinished_entry("separate verifier", UNFINISHED_NOT_RUN)
                ]
            row["separate_verifier"] = {
                "verifier": "pack_side/verify_pack_computations.py",
                "status": "passed" if res["ok"] else "failed",
                "checks": res["checks"],
                "problems": res["problems"],
            }
            if not res["ok"]:
                row["status"] = FAILED
                row["kill_status"] = FALSIFIED
                row["problems"] = list(row["problems"]) + [
                    "separate verifier: " + p for p in (res["problems"] or ["no check ran"])
                ]
    for row in rows:
        if row["claim_id"] in KERNEL_SPOT_RERUNS:
            spot = _kernel_spot(repo, KERNEL_SPOT_RERUNS[row["claim_id"]])
            row["kernel_spot_rerun"] = spot
            row["unfinished"] = list(row["unfinished"]) + list(spot["unfinished"])
            if spot["status"] == "failed":
                row["status"] = FAILED
                row["kill_status"] = FALSIFIED
                row["problems"] = list(row["problems"]) + ["kernel spot rerun: " + x for x in spot["problems"]]
            elif spot["status"] == UNAVAILABLE and row["status"] == PASSED:
                # numpy or scipy is missing: the stored deltas were not rerun on the
                # kernel, so the row is reported as unavailable, never as passed.
                row["status"] = UNAVAILABLE
                row["kill_status"] = NOT_CHECKED
    for row, c in zip(rows, claims):
        checked_by, reaches = profiles[c.claim_id]
        anchors_checked = len(statement_rows[row["claim_id"]]["anchors"])
        if c.kind == COMMENTARY:
            compared = {"exit_codes": 0, "markers": 0, "digests": 0}
        else:
            compared = row.pop("_compared")
        content = compared["markers"] + compared["digests"]
        checks_compared = compared["exit_codes"] + content
        non_empty = c.kind == EXECUTABLE and compared["exit_codes"] > 0 and content > 0
        row["profile"] = {
            "checked_by": checked_by,
            "reaches": reaches,
            "non_empty": non_empty,
            "checks_compared": checks_compared,
            "exit_codes_compared": compared["exit_codes"],
            "markers_compared": compared["markers"],
            "digests_compared": compared["digests"],
            "statement_anchors_checked": anchors_checked,
        }
        if c.kind == EXECUTABLE and not non_empty and not _stopped(row["unfinished"]):
            row["status"] = FAILED
            row["kill_status"] = FALSIFIED
            row["problems"] = list(row["problems"]) + [
                "profile: executable-recheck compared no output marker or digest at run time (empty check)"
            ]
    # Entries as recorded when the checks ran; the pass tally is checked against them.
    recorded_unfinished = {r["claim_id"]: copy.deepcopy(r["unfinished"]) for r in rows}
    for row in rows:
        _settle_unfinished(row)
    summary = {
        "unavailable": sum(r["status"] == UNAVAILABLE for r in rows),
        "claims": len(rows),
        "executable_recheck": sum(r["kind"] == EXECUTABLE for r in rows),
        "passed": sum(r["status"] == PASSED for r in rows),
        "failed": sum(r["status"] == FAILED for r in rows),
        "commentary_only": sum(r["kind"] == COMMENTARY for r in rows),
        "skipped_unverified": sum(r["status"] == SKIPPED for r in rows),
        "human_reviewed_yes": sum(c.human_reviewed is True for c in claims),
        "human_reviewed_no": sum(c.human_reviewed is False for c in claims),
        "not_yet_falsified": sum(r["kill_status"] == NOT_YET_FALSIFIED for r in rows),
        "falsified": sum(r["kill_status"] == FALSIFIED for r in rows),
        "kill_not_checked": sum(r["kill_status"] == NOT_CHECKED for r in rows),
        "statement_anchored": sum(r["statement"]["status"] == "anchored" for r in rows),
        "statement_drift": sum(r["statement"]["status"] == "drift" for r in rows),
        "checked_by": {
            v: sum(r["profile"]["checked_by"] == v for r in rows) for v in CHECKED_BY_VALUES
        },
        "reaches": {
            v: sum(r["profile"]["reaches"] == v for r in rows) for v in REACHES_VALUES
        },
        "executable_non_empty": sum(
            r["kind"] == EXECUTABLE and r["profile"]["non_empty"] for r in rows
        ),
        "executable_empty": sum(
            r["kind"] == EXECUTABLE and not r["profile"]["non_empty"] for r in rows
        ),
        "unfinished": sum(len(r["unfinished"]) for r in rows),
        "unfinished_rows": sum(r["status"] == UNFINISHED for r in rows),
    }
    tally = tally_problems(rows, summary, recorded_unfinished)
    record = {
        "format": FORMAT,
        "ok": summary["failed"] == 0 and summary["executable_recheck"] > 0
        and summary["unfinished_rows"] == 0 and not tally,
        "summary": summary,
        "trusted_base": list(TRUSTED_BASE),
        "known_holes": list(KNOWN_HOLES),
        "claims": rows,
    }
    if tally:
        record["tally_problems"] = tally
    record["audit_sha256"] = audit_digest(record)
    return record


def format_audit(record: dict[str, Any]) -> str:
    s = record["summary"]
    lines = [
        f"claim_recheck_audit ({record['format']}; pack-side; internal consistency only)",
        f"ok: {record['ok']}",
        f"claims: {s['claims']}  executable-recheck: {s['executable_recheck']}  "
        f"passed: {s['passed']}  failed: {s['failed']}  unavailable: {s['unavailable']}  "
        f"commentary-only: {s['commentary_only']}  skipped-unverified: {s['skipped_unverified']}",
        f"human-reviewed: yes {s['human_reviewed_yes']}  no {s['human_reviewed_no']}",
        f"kill-condition status: not-yet-falsified {s['not_yet_falsified']}  "
        f"falsified {s['falsified']}  not-checked {s['kill_not_checked']}",
        f"statement anchors: anchored {s['statement_anchored']}  drift {s['statement_drift']}",
        f"unfinished: {s['unfinished']}"
        + (f"  rows unfinished: {s['unfinished_rows']}" if s["unfinished_rows"] else ""),
        "verification profile: checked_by "
        + "  ".join(f"{v} {s['checked_by'][v]}" for v in CHECKED_BY_VALUES)
        + "; reaches "
        + "  ".join(f"{v} {s['reaches'][v]}" for v in REACHES_VALUES)
        + f"; executable non_empty {s['executable_non_empty']}  empty {s['executable_empty']}",
    ]
    lines.append("trusted base:")
    lines.extend(f"  - {t}" for t in record["trusted_base"])
    lines.append("known holes:")
    lines.extend(f"  - {t}" for t in record["known_holes"])
    for r in record["claims"]:
        lines.append(
            f"  {r['claim_id']}  {r['status']:<18}  human-reviewed={r['human_reviewed']:<3}  "
            f"kill={r['kill_status']:<17}  statement={r['statement']['status']:<8}  "
            f"checked_by={r['profile']['checked_by']}  reaches={r['profile']['reaches']}  "
            f"non_empty={'yes' if r['profile']['non_empty'] else 'no'}  "
            f"checks_compared={r['profile']['checks_compared']}  {r['source']}"
        )
        for p in r["problems"]:
            lines.append(f"      {p}")
        for u in r.get("unfinished", []):
            lines.append(f"      unfinished: {unfinished_text(u)}")
    for p in record.get("tally_problems", []):
        lines.append(f"tally problem: {p}")
    lines.append(f"audit sha256: {record['audit_sha256']}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rerun pack_side executable-recheck claims and report the audit record."
    )
    parser.add_argument("--json", action="store_true", help="emit the JSON audit record")
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        record = audit()
    except (AuditError, ImportError) as exc:
        print(f"claim_recheck_audit: {exc}", file=sys.stderr)
        return 1
    if args.json:
        json.dump(record, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_audit(record))
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
