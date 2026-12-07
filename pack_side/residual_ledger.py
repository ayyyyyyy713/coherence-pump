"""Residual-ledger reader (pack-side only).

Read a harness/136 ledger.csv and emit a per-family summary of agreement,
solver path, fallback charge and detector hits, plus a residual-identical
compare that ignores wall-clock time.

Scope
-----
* Pack-side utility and commentary. Standard library only. Python 3.10+.
* No import of the kernel or the stepper. No new face. No term enters
  \\(\\dot{E}\\). Schema remains ``mbcad.receipt.v0``.
* This is a reader of a recorded ledger. Neighbor 136 has no certificates.
  ``residual_state`` is never "certified". The three closed values are
  ``executable-slice`` (a ledger is present and every row agrees with its
  oracle), ``mismatch`` (any row disagrees), and ``absent`` (no ledger file).
* ``solver_ms`` is wall-clock time. It is reported separately, marked
  non-residual, and never folded into residual statistics. Timings differ
  run to run.
* Fail-closed: an unknown or missing column, a ragged row, a duplicate
  instance, or a non-integer in a numeric column raises ``LedgerError``
  with no partial result.

Run
---
``python3 residual_ledger.py [ledger.csv] [--compare other.csv] [--json]``

The default ledger path is ``../harness/136/ledger.csv`` relative to this
file.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

__all__ = [
    "COLUMNS",
    "DETECTOR_COLUMNS",
    "INT_COLUMNS",
    "NON_RESIDUAL_COLUMNS",
    "RESIDUAL_COLUMNS",
    "STATES",
    "Agreement",
    "FallbackChargeStats",
    "FamilySummary",
    "LedgerError",
    "LedgerReport",
    "LedgerRow",
    "LedgerSummary",
    "TimingStats",
    "compare",
    "default_ledger_path",
    "load_ledger",
    "report",
    "summarize",
    "timing_diffs",
]


COLUMNS: tuple[str, ...] = (
    "instance",
    "family",
    "vars",
    "clauses",
    "oracle",
    "solver",
    "agree",
    "path",
    "fallback_charge",
    "det_binary",
    "det_local",
    "det_pair",
    "det_affine",
    "det_resolution",
    "solver_ms",
    "status",
)
INT_COLUMNS: frozenset[str] = frozenset(
    {
        "vars",
        "clauses",
        "agree",
        "fallback_charge",
        "det_binary",
        "det_local",
        "det_pair",
        "det_affine",
        "det_resolution",
        "solver_ms",
    }
)
DETECTOR_COLUMNS: tuple[str, ...] = (
    "det_binary",
    "det_local",
    "det_pair",
    "det_affine",
    "det_resolution",
)
NON_RESIDUAL_COLUMNS: frozenset[str] = frozenset({"solver_ms"})
RESIDUAL_COLUMNS: tuple[str, ...] = tuple(
    c for c in COLUMNS if c not in NON_RESIDUAL_COLUMNS
)
STATES: tuple[str, ...] = ("executable-slice", "mismatch", "absent")
TIMING_NOTE = "non-residual: wall-clock; timings differ run to run"

_COLUMN_SET = frozenset(COLUMNS)


class LedgerError(ValueError):
    """Fail-closed validation error. No partial ledger is returned."""


@dataclass(frozen=True)
class LedgerRow:
    instance: str
    family: str
    vars: int
    clauses: int
    oracle: str
    solver: str
    agree: int
    path: str
    fallback_charge: int
    det_binary: int
    det_local: int
    det_pair: int
    det_affine: int
    det_resolution: int
    solver_ms: int
    status: str


@dataclass(frozen=True)
class Agreement:
    n_agree: int
    n_mismatch: int
    mismatches: tuple[str, ...]


@dataclass(frozen=True)
class FallbackChargeStats:
    """Fallback-charge stats over every row in the group.

    count_positive is the number of rows with charge > 0. min, max and
    sum are taken over all rows, including zeros. min and max are None
    when the group is empty.
    """

    count_positive: int
    min: int | None
    max: int | None
    sum: int


@dataclass(frozen=True)
class FamilySummary:
    family: str
    count: int
    path_counts: tuple[tuple[str, int], ...]
    fallback_charge: FallbackChargeStats
    detector_hits: tuple[tuple[str, int], ...]
    status_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class TimingStats:
    """Wall-clock solver_ms. Non-residual: never folded into residual stats."""

    count: int
    min: int | None
    max: int | None
    sum: int
    note: str = TIMING_NOTE


@dataclass(frozen=True)
class LedgerSummary:
    n_rows: int
    agreement: Agreement
    totals: FamilySummary
    families: tuple[FamilySummary, ...]
    timing: TimingStats
    residual_state: str


@dataclass(frozen=True)
class LedgerReport:
    residual_state: str
    path: str | None
    summary: LedgerSummary | None


def default_ledger_path() -> Path:
    """``../harness/136/ledger.csv`` relative to this file."""
    return Path(__file__).resolve().parent.parent / "harness" / "136" / "ledger.csv"


def _parse_int(value: str, column: str, lineno: int) -> int:
    text = value.strip()
    if text == "" or text.startswith("+"):
        raise LedgerError(
            f"line {lineno}: column {column!r} is not an int ({value!r}). "
            "No partial result."
        )
    try:
        n = int(text)
    except ValueError as exc:
        raise LedgerError(
            f"line {lineno}: column {column!r} is not an int ({value!r}). "
            "No partial result."
        ) from exc
    return n


def load_ledger(path: str | Path) -> tuple[LedgerRow, ...]:
    """Read a ledger CSV and validate the header and every row.

    The header must contain exactly the columns in :data:`COLUMNS` (any
    order). An unknown or missing column, a ragged or blank row, a
    duplicate instance, or a non-integer numeric field raises
    :class:`LedgerError` with no partial result. A missing file raises
    ``FileNotFoundError``.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"ledger not found: {path}")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise LedgerError("missing header. No partial result.")
        fields = tuple((name or "").strip() for name in reader.fieldnames)
        if any(name == "" for name in fields):
            raise LedgerError("empty column name in header. No partial result.")
        if len(fields) != len(set(fields)):
            raise LedgerError("duplicate column names in header. No partial result.")
        have = set(fields)
        missing = [c for c in COLUMNS if c not in have]
        unknown = [c for c in fields if c not in _COLUMN_SET]
        if missing or unknown:
            parts: list[str] = []
            if missing:
                parts.append("missing columns: " + ", ".join(missing))
            if unknown:
                parts.append("unknown columns: " + ", ".join(unknown))
            raise LedgerError("; ".join(parts) + ". No partial result.")

        rows: list[LedgerRow] = []
        seen: set[str] = set()
        for lineno, raw in enumerate(reader, start=2):
            if None in raw:
                raise LedgerError(f"line {lineno}: ragged row. No partial result.")
            values = {k.strip(): (v if v is not None else "") for k, v in raw.items()}
            if all(v.strip() == "" for v in values.values()):
                raise LedgerError(f"line {lineno}: blank row. No partial result.")
            parsed: dict[str, object] = {}
            for column in COLUMNS:
                cell = values.get(column, "")
                if cell is None:
                    raise LedgerError(
                        f"line {lineno}: missing value for {column!r}. "
                        "No partial result."
                    )
                if column in INT_COLUMNS:
                    parsed[column] = _parse_int(cell, column, lineno)
                else:
                    text = cell.strip()
                    if column in {"instance", "family"} and text == "":
                        raise LedgerError(
                            f"line {lineno}: empty {column}. No partial result."
                        )
                    parsed[column] = text
            if parsed["agree"] not in (0, 1):
                raise LedgerError(
                    f"line {lineno}: agree must be 0 or 1, got {parsed['agree']!r}. "
                    "No partial result."
                )
            inst = parsed["instance"]
            assert isinstance(inst, str)
            if inst in seen:
                raise LedgerError(
                    f"line {lineno}: duplicate instance {inst!r}. No partial result."
                )
            seen.add(inst)
            rows.append(LedgerRow(**parsed))  # type: ignore[arg-type]
        return tuple(rows)


def _count_pairs(values: Iterable[str]) -> tuple[tuple[str, int], ...]:
    counts: dict[str, int] = {}
    order: list[str] = []
    for value in values:
        if value not in counts:
            order.append(value)
            counts[value] = 0
        counts[value] += 1
    return tuple((name, counts[name]) for name in order)


def _charge_stats(rows: Sequence[LedgerRow]) -> FallbackChargeStats:
    if not rows:
        return FallbackChargeStats(0, None, None, 0)
    charges = [row.fallback_charge for row in rows]
    return FallbackChargeStats(
        count_positive=sum(1 for c in charges if c > 0),
        min=min(charges),
        max=max(charges),
        sum=sum(charges),
    )


def _family_summary(name: str, rows: Sequence[LedgerRow]) -> FamilySummary:
    return FamilySummary(
        family=name,
        count=len(rows),
        path_counts=_count_pairs(row.path for row in rows),
        fallback_charge=_charge_stats(rows),
        detector_hits=tuple(
            (col, sum(1 for row in rows if getattr(row, col) > 0))
            for col in DETECTOR_COLUMNS
        ),
        status_counts=_count_pairs(row.status for row in rows),
    )


def _row_agrees(row: LedgerRow) -> bool:
    return row.oracle == row.solver and row.agree == 1


def summarize(rows: Sequence[LedgerRow]) -> LedgerSummary:
    """Return a frozen summary of ``rows``.

    ``residual_state`` is ``executable-slice`` when every row agrees with
    its oracle, otherwise ``mismatch``. An empty row list (a present
    ledger with only a header) is vacuously ``executable-slice``. This
    function never returns ``absent`` and never returns "certified".
    """
    mismatches = tuple(row.instance for row in rows if not _row_agrees(row))
    n_mismatch = len(mismatches)
    n_rows = len(rows)
    agreement = Agreement(
        n_agree=n_rows - n_mismatch,
        n_mismatch=n_mismatch,
        mismatches=mismatches,
    )
    family_order: list[str] = []
    grouped: dict[str, list[LedgerRow]] = {}
    for row in rows:
        if row.family not in grouped:
            family_order.append(row.family)
            grouped[row.family] = []
        grouped[row.family].append(row)
    families = tuple(_family_summary(name, grouped[name]) for name in family_order)
    if rows:
        times = [row.solver_ms for row in rows]
        timing = TimingStats(len(times), min(times), max(times), sum(times))
    else:
        timing = TimingStats(0, None, None, 0)
    state = "mismatch" if n_mismatch else "executable-slice"
    return LedgerSummary(
        n_rows=n_rows,
        agreement=agreement,
        totals=_family_summary("(all)", list(rows)),
        families=families,
        timing=timing,
        residual_state=state,
    )


def report(path: str | Path) -> LedgerReport:
    """Load and summarize ``path``, or return ``residual_state='absent'``.

    A missing file is ``absent``. A file that exists but fails validation
    still raises :class:`LedgerError` (it is not absent).
    """
    path = Path(path)
    if not path.is_file():
        return LedgerReport("absent", str(path), None)
    summary = summarize(load_ledger(path))
    return LedgerReport(summary.residual_state, str(path), summary)


def compare(
    a: Sequence[LedgerRow],
    b: Sequence[LedgerRow],
) -> tuple[tuple[str, str], ...]:
    """Diff two ledgers on every column except ``solver_ms``.

    Returns the differing ``(instance, column)`` pairs, sorted. An empty
    result means the same residual. An instance present on only one side
    is reported as ``(instance, "presence")``. ``solver_ms`` is ignored.
    """
    left = {row.instance: row for row in a}
    right = {row.instance: row for row in b}
    if len(left) != len(a) or len(right) != len(b):
        raise LedgerError("duplicate instance in compare input. No partial result.")
    diffs: list[tuple[str, str]] = []
    for inst in sorted(set(left) | set(right)):
        if inst not in left or inst not in right:
            diffs.append((inst, "presence"))
            continue
        ra, rb = left[inst], right[inst]
        for column in RESIDUAL_COLUMNS:
            if getattr(ra, column) != getattr(rb, column):
                diffs.append((inst, column))
    return tuple(diffs)


def timing_diffs(
    a: Sequence[LedgerRow],
    b: Sequence[LedgerRow],
) -> tuple[str, ...]:
    """Instance names whose ``solver_ms`` values differ (non-residual)."""
    left = {row.instance: row for row in a}
    right = {row.instance: row for row in b}
    return tuple(
        inst
        for inst in sorted(set(left) & set(right))
        if left[inst].solver_ms != right[inst].solver_ms
    )


def _format_pairs(pairs: Sequence[tuple[str, int]]) -> str:
    return ", ".join(f"{name}={count}" for name, count in pairs) or "(none)"


def format_report(
    rep: LedgerReport,
    diffs: tuple[tuple[str, str], ...] | None = None,
    other: str | None = None,
    n_timing_diffs: int | None = None,
) -> str:
    """Compact text report."""
    lines = [
        "residual_ledger (pack-side reader; residual_state is never "
        '"certified"; 136 has no certificates)',
        f"ledger: {rep.path}",
        f"residual_state: {rep.residual_state}",
    ]
    if rep.summary is None:
        lines.append("no ledger file; nothing to summarize")
    else:
        s = rep.summary
        ag = s.agreement
        mism = ", ".join(ag.mismatches) if ag.mismatches else "none"
        lines.append(f"rows: {s.n_rows}")
        lines.append(
            f"agreement: {ag.n_agree}/{s.n_rows}  mismatches: {ag.n_mismatch} ({mism})"
        )
        tot = s.totals.fallback_charge
        lines.append(
            "fallback_charge: "
            f"n>0={tot.count_positive}  min={tot.min}  max={tot.max}  sum={tot.sum}"
        )
        lines.append(f"paths: {_format_pairs(s.totals.path_counts)}")
        lines.append(f"detectors: {_format_pairs(s.totals.detector_hits)}")
        lines.append(f"status: {_format_pairs(s.totals.status_counts)}")
        t = s.timing
        lines.append(
            f"solver_ms ({t.note}): min={t.min}  max={t.max}  sum={t.sum}  n={t.count}"
        )
        lines.append("per family:")
        for fam in s.families:
            ch = fam.fallback_charge
            lines.append(f"  {fam.family}")
            lines.append(
                f"    n={fam.count}  paths: {_format_pairs(fam.path_counts)}"
            )
            lines.append(
                "    fallback_charge: "
                f"n>0={ch.count_positive}  min={ch.min}  max={ch.max}  sum={ch.sum}"
            )
            lines.append(f"    detectors: {_format_pairs(fam.detector_hits)}")
            lines.append(f"    status: {_format_pairs(fam.status_counts)}")
    if other is not None:
        lines.append(f"compare: {other}")
        if diffs is None:
            lines.append("  (compare not run)")
        elif not diffs:
            extra = ""
            if n_timing_diffs is not None:
                extra = (
                    f"; solver_ms differs on {n_timing_diffs} instance(s) "
                    "(non-residual, ignored)"
                )
            lines.append(f"  same residual (0 non-timing diffs{extra})")
        else:
            lines.append(f"  {len(diffs)} non-timing diff(s):")
            for inst, column in diffs:
                lines.append(f"    {inst}  {column}")
    return "\n".join(lines) + "\n"


def report_to_dict(
    rep: LedgerReport,
    diffs: tuple[tuple[str, str], ...] | None = None,
    other: str | None = None,
    n_timing_diffs: int | None = None,
) -> dict:
    out: dict = {
        "residual_state": rep.residual_state,
        "path": rep.path,
        "summary": asdict(rep.summary) if rep.summary is not None else None,
    }
    if other is not None:
        out["compare"] = {
            "other": other,
            "diffs": [list(pair) for pair in (diffs or ())],
            "same_residual": diffs is not None and len(diffs) == 0,
            "solver_ms_differing_instances": n_timing_diffs,
            "solver_ms_note": TIMING_NOTE,
        }
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Pack-side reader for a harness/136 ledger. residual_state is "
            'never "certified"; 136 has no certificates.'
        )
    )
    parser.add_argument(
        "ledger",
        nargs="?",
        default=None,
        help="ledger CSV (default: ../harness/136/ledger.csv relative to this file)",
    )
    parser.add_argument(
        "--compare",
        dest="other",
        default=None,
        help="second ledger to diff on residual columns (ignores solver_ms)",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    args = parser.parse_args(list(argv) if argv is not None else None)
    path = Path(args.ledger) if args.ledger else default_ledger_path()
    try:
        rep = report(path)
    except LedgerError as exc:
        print(f"residual_ledger: {exc}", file=sys.stderr)
        return 1
    diffs: tuple[tuple[str, str], ...] | None = None
    n_timing: int | None = None
    if args.other is not None:
        other = Path(args.other)
        if not other.is_file():
            print(f"residual_ledger: compare target not found: {other}", file=sys.stderr)
            return 1
        if rep.summary is None:
            print(
                "residual_ledger: cannot compare; primary ledger is absent",
                file=sys.stderr,
            )
            return 1
        try:
            other_rows = load_ledger(other)
        except LedgerError as exc:
            print(f"residual_ledger: {exc}", file=sys.stderr)
            return 1
        primary_rows = load_ledger(path)
        diffs = compare(primary_rows, other_rows)
        n_timing = len(timing_diffs(primary_rows, other_rows))
    if args.json:
        json.dump(
            report_to_dict(rep, diffs, args.other, n_timing),
            sys.stdout,
            indent=2,
        )
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_report(rep, diffs, args.other, n_timing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
