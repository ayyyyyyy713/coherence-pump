"""Residual dual specialization (pack-side only).

Specialize a partial rule set against the known fields of recorded rows, keep
what the rule set settles statically, and emit the rest as a concrete,
serializable residual with a deterministic SHA-256 digest. Two deterministic
records come out of one run: the specialized residual (what the rule set
closed and left open on the data) and the specializer's own residual (what the rule set
itself left unused, shadowed or undecidable on that data).

Scope
-----
* Pack-side utility and commentary. Standard library only. Python 3.10+.
* No import of the kernel or the stepper. No new face. No term enters
  \\(\\dot{E}\\). Schema remains ``mbcad.receipt.v0``; this module reads
  receipt dictionaries but never writes, extends or relabels that schema. Its
  own output carries the format label ``pack-side.residual-specialize.v0``.
* Reads recorded ``mbcad.receipt.v0`` dictionaries from a JSON or JSONL file
  through :func:`load_receipts` (read-only). The kernel prints its receipt as
  text and writes no JSON, so a recorded file is a transcription of printed
  receipts; ``pack_side/receipts_v0_recorded.jsonl`` holds the six receipts of
  the kernel's command-line scenarios.
* Reads ``harness/136/ledger.csv`` through :mod:`residual_ledger` (same
  validation, same fail-closed behavior). ``solver_ms`` is wall-clock time and
  non-residual: a clause that names it is refused, and it never enters a
  digest or a dual reading.
* "closed" means the declared rule set settles the row from its known fields.
  It is a reading of a recorded ledger, never a certificate of the instance.
  Neighbor 136 has no certificates; nothing here is "certified".
* Fail-closed: an unknown operator, an empty or duplicate clause name, a
  clause on a non-residual column, or a type mismatch in a comparison raises
  :class:`SpecializeError` with no partial result.
* Importing this module writes nothing. :func:`quiet_center_line` returns a
  line in the ``pack_side/quiet_center_log.md`` format and never appends it.

Specialization (partial evaluation of a first-match rule list)
--------------------------------------------------------------
A rule set is an ordered tuple of :class:`Clause`. Each clause is a
conjunction of :class:`Atom` predicates on named fields, with a verdict
``close`` or ``hold``. A field is known on a row when it is present and not
declared dynamic; otherwise an atom on it is unknown. Atoms are three-valued
(true, false, unknown); a clause is false if any atom is false, true if all
are true, otherwise unknown. Walking the clauses in order:

* a false clause is specialized away;
* an unknown clause becomes a pending clause of that row's residual program;
* the first true clause decides the row only if no clause is pending before
  it. Then the row is ``closed`` (verdict ``close``) or ``held`` (verdict
  ``hold``). With pending clauses before it, the row stays open and its
  residual program is the pending clauses followed by that verdict.

Rows that reach the end with nothing true are open with ``then=None``. The
residual is the list of held and open rows with their residual programs.
Specializing the residual again with the same known fields returns the same
residual (idempotence); :func:`closure` checks this with
:func:`residual_dual_order.residual_dual_order`.

Dual reading (row L6)
---------------------
:func:`dual_reading` re-describes the same split: closed fraction and
residual fraction of rows, and the fallback charge carried by closed rows
against residual rows (charge is a count of reserved clause-list scans, not a
node count), per family. It is arithmetic on the ledger and adds no
independent residual.

Run
---
``python3 residual_dual_specialize.py [ledger.csv] [--bound N]
[--dynamic COL[,COL...]] [--date YYYY-MM-DD] [--json]``

``python3 residual_dual_specialize.py --receipts FILE.jsonl
[--dynamic KEY[,KEY...]] [--date YYYY-MM-DD] [--json]``
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from residual_dual_order import residual_dual_order
from residual_ledger import (
    NON_RESIDUAL_COLUMNS,
    RESIDUAL_COLUMNS,
    LedgerRow,
    default_ledger_path,
    load_ledger,
)

__all__ = [
    "DEFAULT_CHARGE_BOUND",
    "FORMAT",
    "OPS",
    "RECEIPT_V0_KEYS",
    "VERDICTS",
    "Atom",
    "Clause",
    "Closure",
    "DualReading",
    "FamilyDual",
    "ResidualEntry",
    "SpecializedResidual",
    "SpecializerResidual",
    "SpecializeError",
    "SpecializeRun",
    "canonical_json",
    "closure",
    "digest",
    "dual_reading",
    "format_run",
    "ledger_136_rules",
    "ledger_records",
    "load_receipts",
    "quiet_center_line",
    "receipt_v0_rules",
    "run_to_dict",
    "specialize",
    "specialize_ledger",
    "specialize_receipts",
]

FORMAT = "pack-side.residual-specialize.v0"
OPS: tuple[str, ...] = ("==", "!=", "<", "<=", ">", ">=", "in")
VERDICTS: tuple[str, ...] = ("close", "hold")
DEFAULT_CHARGE_BOUND = 100_000

# Keys named in receipt.schema.md (mbcad.receipt.v0), read-only. A clause on a
# key outside this set is never evaluated on a receipt; it is reported in the
# specializer's own residual as outside the schema.
RECEIPT_V0_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "file",
        "thesis",
        "y_shape",
        "FACE_BUNDLE",
        "PAIR",
        "SINK",
        "R_event",
        "R_event_gate",
        "ness",
        "seed",
        "holonomy_mean",
        "holonomy_rms",
        "coupling",
        "theta_dot",
        "load_final",
        "load_floor",
        "contain_E_end",
        "final_global_E",
        "final_ema",
        "gate_frac_on",
        "y0_mean",
        "nfev",
        "success",
        "pump_live",
        "Qstar",
        "center",
    }
)
# Mirrors the required keys of pack_side_auditor.validate_receipt_v0.
_RECEIPT_REQUIRED: frozenset[str] = frozenset({"thesis", "y_shape", "SINK", "R_event"})

_UNKNOWN = None  # third truth value


class SpecializeError(ValueError):
    """Fail-closed validation error. No partial result is returned."""


# ---------------------------------------------------------------------------
# Rule set
# ---------------------------------------------------------------------------


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "str"
    if value is None:
        return "null"
    if isinstance(value, (list, tuple)):
        return "list"
    raise SpecializeError(
        f"unsupported value type {type(value).__name__}. No partial result."
    )


def _freeze_value(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(v) for v in value)
    return value


def _plain(value: Any) -> Any:
    """JSON-ready copy: tuples become lists, recursively."""
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


@dataclass(frozen=True)
class Atom:
    """One predicate 'field op value'. The value must be JSON-serializable."""

    field: str
    op: str
    value: Any

    def __post_init__(self) -> None:
        if not isinstance(self.field, str) or self.field.strip() == "":
            raise SpecializeError("atom field must be a non-empty str. No partial result.")
        if self.op not in OPS:
            raise SpecializeError(f"unknown operator {self.op!r}. No partial result.")
        kind = _kind(self.value)
        if self.op in ("<", "<=", ">", ">=") and kind != "number":
            raise SpecializeError(
                f"operator {self.op!r} needs a number, got {self.value!r}. "
                "No partial result."
            )
        if self.op == "in" and kind != "list":
            raise SpecializeError(
                f"operator 'in' needs a list, got {self.value!r}. No partial result."
            )
        object.__setattr__(self, "value", _freeze_value(self.value))

    def evaluate(self, record: Mapping[str, Any], dynamic: frozenset[str]) -> bool | None:
        """True, False, or None (unknown: field absent or declared dynamic)."""
        if self.field in dynamic or self.field not in record:
            return _UNKNOWN
        have = _freeze_value(record[self.field])
        if self.op == "in":
            return have in self.value
        if _kind(have) != _kind(self.value):
            raise SpecializeError(
                f"type mismatch on {self.field!r}: {have!r} vs {self.value!r}. "
                "No partial result."
            )
        if self.op == "==":
            return have == self.value
        if self.op == "!=":
            return have != self.value
        if self.op == "<":
            return have < self.value
        if self.op == "<=":
            return have <= self.value
        if self.op == ">":
            return have > self.value
        return have >= self.value

    def to_dict(self) -> dict[str, Any]:
        return {"field": self.field, "op": self.op, "value": _plain(self.value)}


@dataclass(frozen=True)
class Clause:
    """A named conjunction of atoms with a verdict 'close' or 'hold'."""

    name: str
    atoms: tuple[Atom, ...]
    verdict: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or self.name.strip() == "":
            raise SpecializeError("clause name must be a non-empty str. No partial result.")
        if self.verdict not in VERDICTS:
            raise SpecializeError(
                f"clause {self.name!r}: verdict must be one of {VERDICTS}. "
                "No partial result."
            )
        atoms = tuple(self.atoms)
        if not atoms or not all(isinstance(a, Atom) for a in atoms):
            raise SpecializeError(
                f"clause {self.name!r}: needs at least one Atom. No partial result."
            )
        object.__setattr__(self, "atoms", atoms)

    @property
    def fields(self) -> frozenset[str]:
        return frozenset(a.field for a in self.atoms)

    def evaluate(self, record: Mapping[str, Any], dynamic: frozenset[str]) -> bool | None:
        unknown = False
        for atom in self.atoms:
            v = atom.evaluate(record, dynamic)
            if v is False:
                return False
            if v is _UNKNOWN:
                unknown = True
        return _UNKNOWN if unknown else True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "verdict": self.verdict,
            "atoms": [a.to_dict() for a in self.atoms],
        }


def _check_rules(rules: Sequence[Clause], refused: frozenset[str]) -> tuple[Clause, ...]:
    rules = tuple(rules)
    if not all(isinstance(c, Clause) for c in rules):
        raise SpecializeError("rules must be Clause objects. No partial result.")
    names = [c.name for c in rules]
    if len(names) != len(set(names)):
        raise SpecializeError("duplicate clause names. No partial result.")
    for c in rules:
        bad = sorted(c.fields & refused)
        if bad:
            raise SpecializeError(
                f"clause {c.name!r} names non-residual column(s) {bad} "
                "(wall-clock; timings differ run to run). No partial result."
            )
    return rules


def ledger_136_rules(bound: int = DEFAULT_CHARGE_BOUND) -> tuple[Clause, ...]:
    """The declared rule set for the 136 ledger, with a fallback-charge bound.

    Order matters (first match). The bound is a declared parameter of the
    run, not a finding. The three detector clauses are kept on purpose:
    whether they ever decide a row, or are shadowed or never matched, is
    reported by the specializer's own residual rather than assumed.
    """
    if not isinstance(bound, int) or isinstance(bound, bool) or bound < 0:
        raise SpecializeError("bound must be a non-negative int. No partial result.")
    return (
        Clause("hold-oracle-disagreement", (Atom("agree", "!=", 1),), "hold"),
        Clause("hold-status-not-ok", (Atom("status", "!=", "ok"),), "hold"),
        Clause(
            "close-pre-branch-exit",
            (
                Atom("path", "==", "polynomial/pre-branch"),
                Atom("fallback_charge", "==", 0),
            ),
            "close",
        ),
        Clause("close-resolution-detector", (Atom("det_resolution", ">=", 1),), "close"),
        Clause("close-binary-detector", (Atom("det_binary", ">=", 1),), "close"),
        Clause("close-local-detector", (Atom("det_local", ">=", 1),), "close"),
        Clause(
            "close-charge-within-bound",
            (
                Atom("path", "==", "exponential-fallback"),
                Atom("fallback_charge", "<=", bound),
            ),
            "close",
        ),
    )


PUMP_LIVE_LOAD = 0.15  # receipt.schema.md: pump_live is LIVE and load_final > 0.15


def receipt_v0_rules() -> tuple[Clause, ...]:
    """The declared pack-side rule set for recorded mbcad.receipt.v0 receipts.

    Order matters (first match). Every atom names a key of mbcad.receipt.v0.
    The rules restate readings the schema and the receipt text already give
    (SINK lists the faces withheld from dE; pump_live is the soft flag
    LIVE and load_final > 0.15) and add no threshold of their own: the 0.15
    is the schema's own soft-flag value. Clauses that no recorded receipt
    decides are kept on purpose, so the specializer's own record reports
    them as shadowed or unmatched rather than dropping them.
    """
    return (
        Clause("hold-run-not-successful", (Atom("success", "==", False),), "hold"),
        Clause(
            "close-deferred-holonomy-withheld",
            (Atom("thesis", "==", "DEFERRED"), Atom("SINK", "==", ["holonomy"])),
            "close",
        ),
        Clause(
            "close-live-empty-sink",
            (Atom("thesis", "==", "LIVE"), Atom("SINK", "==", [])),
            "close",
        ),
        Clause(
            "close-native-event-record", (Atom("R_event_gate", "==", "NATIVE"),), "close"
        ),
        Clause("close-pump-live", (Atom("pump_live", "==", True),), "close"),
        Clause(
            "hold-load-above-soft-threshold",
            (Atom("load_final", ">", PUMP_LIVE_LOAD),),
            "hold",
        ),
    )


# ---------------------------------------------------------------------------
# Deterministic records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResidualEntry:
    """One undecided row. state is 'held' or 'open'.

    pending lists the clauses the row still waits on, in order. then is the
    clause that decides the row once every pending clause is false, or None
    when nothing after them is true.
    """

    key: str
    state: str
    pending: tuple[str, ...]
    then: str | None


@dataclass(frozen=True)
class SpecializedResidual:
    """Record (a): what the rule set closed and left open on the data."""

    source: str
    n_rows: int
    n_closed: int
    n_held: int
    n_open: int
    closed_by: tuple[tuple[str, int], ...]
    held_by: tuple[tuple[str, int], ...]
    closed_keys: tuple[str, ...]
    residual: tuple[ResidualEntry, ...]
    input_sha256: str
    residual_sha256: str


@dataclass(frozen=True)
class SpecializerResidual:
    """Record (b): the remainder of the rule set itself on this data.

    unused: clauses that decided no row. shadowed: unused clauses true on at
    least one row when evaluated alone (an earlier clause always took the
    row or left it pending). unmatched: unused clauses true on no row when evaluated alone.
    undecidable: clauses left pending on at least one row, with the count.
    outside_schema: clauses naming a key outside mbcad.receipt.v0 (receipt
    runs only; never evaluated).
    """

    rules_sha256: str
    n_clauses: int
    fired: tuple[tuple[str, int], ...]
    unused: tuple[str, ...]
    shadowed: tuple[str, ...]
    unmatched: tuple[str, ...]
    undecidable: tuple[tuple[str, int], ...]
    outside_schema: tuple[str, ...]
    dynamic: tuple[str, ...]
    self_sha256: str


@dataclass(frozen=True)
class SpecializeRun:
    format: str
    specialized: SpecializedResidual
    specializer: SpecializerResidual


def canonical_json(obj: Any) -> str:
    """Deterministic JSON: sorted keys, no spaces, ASCII only."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(obj: Any) -> str:
    """SHA-256 hex digest of canonical_json(obj)."""
    return hashlib.sha256(canonical_json(obj).encode("ascii")).hexdigest()


def _residual_payload(entries: Sequence[ResidualEntry]) -> list[dict[str, Any]]:
    return [
        {"key": e.key, "state": e.state, "pending": list(e.pending), "then": e.then}
        for e in entries
    ]


def specialize(
    records: Mapping[str, Mapping[str, Any]],
    rules: Sequence[Clause],
    dynamic: Iterable[str] = (),
    source: str = "records",
    refused: Iterable[str] = (),
    outside: Iterable[str] = (),
) -> SpecializeRun:
    """Specialize rules against records (key -> field mapping).

    dynamic names fields treated as unknown at specialization time. refused
    names fields no clause may use (raises). outside names clauses reported
    as outside the schema and never evaluated. Records are read, never
    mutated. Keys are processed in sorted order, so the result does not
    depend on input order.
    """
    rules = _check_rules(rules, frozenset(refused))
    dyn = frozenset(dynamic)
    skip = frozenset(outside)
    active = tuple(c for c in rules if c.name not in skip)
    keys = sorted(records)
    fired = {c.name: 0 for c in rules}
    pending_count = {c.name: 0 for c in rules}
    alone_true = {c.name: 0 for c in rules}
    closed_keys: list[str] = []
    residual: list[ResidualEntry] = []
    n_held = 0
    for key in keys:
        rec = records[key]
        if not isinstance(rec, Mapping):
            raise SpecializeError(f"record {key!r} is not a mapping. No partial result.")
        values = {c.name: c.evaluate(rec, dyn) for c in active}
        for c in active:
            if values[c.name] is True:
                alone_true[c.name] += 1
        pending: list[str] = []
        decided: Clause | None = None
        for c in active:
            v = values[c.name]
            if v is False:
                continue
            if v is _UNKNOWN:
                pending.append(c.name)
                continue
            decided = c
            break
        for name in pending:
            pending_count[name] += 1
        if decided is not None and not pending:
            fired[decided.name] += 1
            if decided.verdict == "close":
                closed_keys.append(key)
            else:
                n_held += 1
                residual.append(ResidualEntry(key, "held", (), decided.name))
        else:
            residual.append(
                ResidualEntry(key, "open", tuple(pending), decided.name if decided else None)
            )
    input_payload = {
        k: {f: _plain(v) for f, v in sorted(records[k].items())} for k in keys
    }
    spec = SpecializedResidual(
        source=source,
        n_rows=len(keys),
        n_closed=len(closed_keys),
        n_held=n_held,
        n_open=len(residual) - n_held,
        closed_by=tuple(
            (c.name, fired[c.name]) for c in rules if c.verdict == "close" and fired[c.name]
        ),
        held_by=tuple(
            (c.name, fired[c.name]) for c in rules if c.verdict == "hold" and fired[c.name]
        ),
        closed_keys=tuple(closed_keys),
        residual=tuple(residual),
        input_sha256=digest(input_payload),
        residual_sha256=digest(_residual_payload(residual)),
    )
    unused = tuple(c.name for c in active if fired[c.name] == 0)
    self_body = {
        "rules": [c.to_dict() for c in rules],
        "dynamic": sorted(dyn),
        "fired": {c.name: fired[c.name] for c in rules},
        "pending": {c.name: pending_count[c.name] for c in rules if pending_count[c.name]},
        "outside_schema": sorted(skip & {c.name for c in rules}),
    }
    selfres = SpecializerResidual(
        rules_sha256=digest([c.to_dict() for c in rules]),
        n_clauses=len(rules),
        fired=tuple((c.name, fired[c.name]) for c in rules),
        unused=unused,
        shadowed=tuple(n for n in unused if alone_true[n] > 0 and pending_count[n] == 0),
        unmatched=tuple(n for n in unused if alone_true[n] == 0 and pending_count[n] == 0),
        undecidable=tuple(
            (c.name, pending_count[c.name]) for c in rules if pending_count[c.name]
        ),
        outside_schema=tuple(c.name for c in rules if c.name in skip),
        dynamic=tuple(sorted(dyn)),
        self_sha256=digest(self_body),
    )
    return SpecializeRun(FORMAT, spec, selfres)


# ---------------------------------------------------------------------------
# Wiring to the 136 ledger and to mbcad.receipt.v0 dictionaries
# ---------------------------------------------------------------------------


def ledger_records(rows: Sequence[LedgerRow]) -> dict[str, dict[str, Any]]:
    """Residual columns of each ledger row, keyed by instance. No solver_ms."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        d = asdict(row)
        out[row.instance] = {c: d[c] for c in RESIDUAL_COLUMNS}
    if len(out) != len(rows):
        raise SpecializeError("duplicate instance. No partial result.")
    return out


def specialize_ledger(
    rows: Sequence[LedgerRow],
    rules: Sequence[Clause] | None = None,
    dynamic: Iterable[str] = (),
    source: str = "harness/136/ledger.csv",
) -> SpecializeRun:
    """Specialize a rule set (default ledger_136_rules()) on ledger rows.

    A clause or a dynamic name on solver_ms is refused, and so is a dynamic
    name that is not a ledger column.
    """
    dyn = tuple(dynamic)
    bad = sorted(set(dyn) & NON_RESIDUAL_COLUMNS)
    if bad:
        raise SpecializeError(
            f"{bad} is non-residual and cannot be dynamic. No partial result."
        )
    unknown = sorted(set(dyn) - set(RESIDUAL_COLUMNS))
    if unknown:
        raise SpecializeError(f"unknown dynamic column(s) {unknown}. No partial result.")
    return specialize(
        ledger_records(rows),
        ledger_136_rules() if rules is None else rules,
        dynamic=dyn,
        source=source,
        refused=NON_RESIDUAL_COLUMNS,
    )


def specialize_receipts(
    receipts: Mapping[str, Mapping[str, Any]],
    rules: Sequence[Clause],
    dynamic: Iterable[str] = (),
    source: str = "mbcad.receipt.v0 dictionaries",
) -> SpecializeRun:
    """Specialize a rule set on mbcad.receipt.v0 receipt dictionaries.

    Each receipt must carry thesis, y_shape, SINK and R_event, with R_event
    equal to DIRTY (the keys pack_side_auditor checks); otherwise
    SpecializeError. A receipt that lacks an optional key (for example a
    detroit-receipt subset) leaves atoms on that key unknown. A clause naming
    a key outside the schema is never evaluated and is listed in
    outside_schema. Receipts are read, never mutated, and the output does not
    claim the receipt schema.
    """
    for key, rec in receipts.items():
        if not isinstance(rec, Mapping):
            raise SpecializeError(f"receipt {key!r} is not a mapping. No partial result.")
        missing = sorted(_RECEIPT_REQUIRED - set(rec))
        if missing:
            raise SpecializeError(
                f"receipt {key!r}: missing keys {missing}. No partial result."
            )
        if rec.get("R_event") != "DIRTY":
            raise SpecializeError(
                f"receipt {key!r}: R_event must be DIRTY. No partial result."
            )
    rules = tuple(rules)
    outside = tuple(
        c.name for c in rules if isinstance(c, Clause) and not c.fields <= RECEIPT_V0_KEYS
    )
    return specialize(receipts, rules, dynamic=dynamic, source=source, outside=outside)


_RECEIPT_META_KEYS: frozenset[str] = frozenset({"key", "receipt"})


def _receipt_items(text: str, suffix: str) -> list[Any]:
    try:
        if suffix == ".jsonl":
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        doc = json.loads(text)
    except ValueError as exc:
        raise SpecializeError(f"receipt file is not valid JSON: {exc}. No partial result.")
    if isinstance(doc, list):
        return doc
    if (
        isinstance(doc, dict)
        and doc
        and not (_RECEIPT_REQUIRED <= set(doc))
        and all(isinstance(v, dict) for v in doc.values())
    ):
        out = []
        for k, v in doc.items():
            if "key" in v and v["key"] != k:
                raise SpecializeError(
                    f"receipt {k!r}: inner key {v['key']!r} differs. No partial result."
                )
            out.append(dict(v, key=k))
        return out
    return [doc]


def load_receipts(path: str | Path) -> dict[str, dict[str, Any]]:
    """Read recorded mbcad.receipt.v0 dictionaries from a JSON or JSONL file.

    Accepted shapes, read-only:
    * JSONL (.jsonl): one object per non-blank line, either a receipt or a
      wrapper {"key": ..., "receipt": {...}};
    * JSON: an array of receipts or wrappers, an object mapping keys to
      receipts, or a single receipt.
    A receipt without a key is keyed by its 1-based position (r1, ...).
    A bare receipt that itself carries a key named "key" cannot be told from
    a wrapper; record such receipts as wrappers. Every receipt must carry
    thesis, y_shape, SINK and R_event with R_event equal to DIRTY, as in
    specialize_receipts. A key outside RECEIPT_V0_KEYS, a duplicate key, a
    wrapper with other fields, or an empty file raises SpecializeError.
    Nothing is written.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SpecializeError(f"receipt file not found: {path}. No partial result.")
    except UnicodeDecodeError:
        raise SpecializeError("receipt file is not UTF-8. No partial result.")
    items = _receipt_items(text, path.suffix.lower())
    if not items:
        raise SpecializeError("receipt file holds no receipts. No partial result.")
    out: dict[str, dict[str, Any]] = {}
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise SpecializeError(f"receipt {i}: not an object. No partial result.")
        if "receipt" in item:
            extra = sorted(set(item) - _RECEIPT_META_KEYS)
            if extra:
                raise SpecializeError(
                    f"receipt {i}: wrapper has fields {extra}. No partial result."
                )
            key = item.get("key", f"r{i}")
            rec = item["receipt"]
        elif "key" in item and (set(item) - {"key"}) <= RECEIPT_V0_KEYS:
            # An entry of a key-to-receipt mapping, keyed by the mapping.
            item = dict(item)
            key = item.pop("key")
            rec = item
        else:
            key, rec = f"r{i}", item
        if not isinstance(key, str) or key.strip() == "":
            raise SpecializeError(f"receipt {i}: key must be a non-empty str. No partial result.")
        if not isinstance(rec, dict):
            raise SpecializeError(f"receipt {key!r} is not an object. No partial result.")
        if key in out:
            raise SpecializeError(f"duplicate receipt key {key!r}. No partial result.")
        unknown = sorted(set(rec) - RECEIPT_V0_KEYS)
        if unknown:
            raise SpecializeError(
                f"receipt {key!r}: keys outside mbcad.receipt.v0 {unknown}. No partial result."
            )
        missing = sorted(_RECEIPT_REQUIRED - set(rec))
        if missing:
            raise SpecializeError(f"receipt {key!r}: missing keys {missing}. No partial result.")
        if rec.get("R_event") != "DIRTY":
            raise SpecializeError(f"receipt {key!r}: R_event must be DIRTY. No partial result.")
        out[key] = rec
    return out


def default_receipts_path() -> Path:
    """pack_side/receipts_v0_recorded.jsonl, next to this file."""
    return Path(__file__).resolve().parent / "receipts_v0_recorded.jsonl"


# ---------------------------------------------------------------------------
# Dual reading and closure
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FamilyDual:
    family: str
    n_closed: int
    n_residual: int
    charge_closed: int
    charge_residual: int


@dataclass(frozen=True)
class DualReading:
    """Re-description of the split (row L6). Charge is the count of reserved
    clause-list scans charged by the exact branching fallback; not a node
    count. Fractions are exact strings 'a/b'."""

    n_rows: int
    closed_fraction: str
    residual_fraction: str
    charge_total: int
    charge_closed: int
    charge_residual: int
    residual_charge_share: str
    families: tuple[FamilyDual, ...]


def dual_reading(rows: Sequence[LedgerRow], run: SpecializeRun) -> DualReading:
    """Closed against residual rows, by count and by fallback charge."""
    closed = set(run.specialized.closed_keys)
    covered = closed | {e.key for e in run.specialized.residual}
    if {row.instance for row in rows} != covered:
        raise SpecializeError("run does not match these rows. No partial result.")
    order: list[str] = []
    acc: dict[str, list[int]] = {}
    for row in rows:
        if row.family not in acc:
            order.append(row.family)
            acc[row.family] = [0, 0, 0, 0]
        slot = acc[row.family]
        if row.instance in closed:
            slot[0] += 1
            slot[2] += row.fallback_charge
        else:
            slot[1] += 1
            slot[3] += row.fallback_charge
    fams = tuple(FamilyDual(f, *acc[f]) for f in order)
    c_closed = sum(f.charge_closed for f in fams)
    c_res = sum(f.charge_residual for f in fams)
    n = len(rows)
    return DualReading(
        n_rows=n,
        closed_fraction=f"{len(closed)}/{n}",
        residual_fraction=f"{n - len(closed)}/{n}",
        charge_total=c_closed + c_res,
        charge_closed=c_closed,
        charge_residual=c_res,
        residual_charge_share=f"{c_res}/{c_closed + c_res}",
        families=fams,
    )


@dataclass(frozen=True)
class Closure:
    """Orbit of 'specialize the residual again', from the full key set."""

    closed: bool
    preperiod: int | None
    period: int | None
    idempotent: bool


def closure(
    records: Mapping[str, Mapping[str, Any]],
    rules: Sequence[Clause],
    dynamic: Iterable[str] = (),
    max_steps: int = 16,
) -> Closure:
    """Iterate specialization on its own residual and return the orbit.

    State: the sorted tuple of residual keys. Step: specialize the records
    with those keys and take the residual keys. Computed with
    residual_dual_order.residual_dual_order. idempotent is True when the
    orbit closes with period 1 after at most one step of tail.
    """
    dyn = tuple(dynamic)
    rules = tuple(rules)

    def step(state: tuple[str, ...]) -> tuple[str, ...]:
        run = specialize({k: records[k] for k in state}, rules, dynamic=dyn)
        return tuple(e.key for e in run.specialized.residual)

    r = residual_dual_order(tuple(sorted(records)), step, max_steps=max_steps)
    idem = bool(r.closed and r.period == 1 and r.preperiod is not None and r.preperiod <= 1)
    return Closure(r.closed, r.preperiod, r.period, idem)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def run_to_dict(
    run: SpecializeRun,
    dual: DualReading | None = None,
    clo: Closure | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "format": run.format,
        "specialized": asdict(run.specialized),
        "specializer": asdict(run.specializer),
    }
    if dual is not None:
        out["dual"] = asdict(dual)
    if clo is not None:
        out["closure"] = asdict(clo)
    return out


def quiet_center_line(run: SpecializeRun, date: str) -> str:
    """One line in the quiet-center log format. Returned, never written."""
    if (
        not isinstance(date, str)
        or len(date) != 10
        or date[4] != "-"
        or date[7] != "-"
        or not (date[:4] + date[5:7] + date[8:]).isdigit()
    ):
        raise SpecializeError("date must be YYYY-MM-DD. No partial result.")
    s, p = run.specialized, run.specializer
    unused = ", ".join(p.unused) or "none"
    pend = ", ".join(f"{n}={c}" for n, c in p.undecidable) or "none"
    return (
        f"[{date}] residual: specialization on {s.source}: closed {s.n_closed}/{s.n_rows}, "
        f"held {s.n_held}, open {s.n_open}; residual sha256 {s.residual_sha256[:12]}; "
        f"rule remainder: unused {unused}; pending {pend}."
    )


def _pairs(pairs: Sequence[tuple[str, int]]) -> str:
    return ", ".join(f"{n}={c}" for n, c in pairs) or "(none)"


def format_run(
    run: SpecializeRun,
    dual: DualReading | None = None,
    clo: Closure | None = None,
) -> str:
    s, p = run.specialized, run.specializer
    lines = [
        f"residual_dual_specialize ({run.format}; pack-side; closed is never certified)",
        f"source: {s.source}",
        f"rows: {s.n_rows}  closed: {s.n_closed}  held: {s.n_held}  open: {s.n_open}",
        f"closed by: {_pairs(s.closed_by)}",
        f"held by: {_pairs(s.held_by)}",
        f"input sha256:    {s.input_sha256}",
        f"residual sha256: {s.residual_sha256}",
        "specializer residual:",
        f"  rules sha256: {p.rules_sha256}",
        f"  dynamic: {', '.join(p.dynamic) or '(none)'}",
        f"  unused: {', '.join(p.unused) or '(none)'}",
        f"  shadowed: {', '.join(p.shadowed) or '(none)'}",
        f"  unmatched: {', '.join(p.unmatched) or '(none)'}",
        f"  undecidable: {_pairs(p.undecidable)}",
        f"  outside schema: {', '.join(p.outside_schema) or '(none)'}",
        f"  self sha256: {p.self_sha256}",
    ]
    if dual is not None:
        lines += [
            "dual reading (row L6; charge = reserved clause-list scans, not a node count):",
            f"  closed fraction {dual.closed_fraction}, residual fraction {dual.residual_fraction}",
            f"  charge closed {dual.charge_closed}, residual {dual.charge_residual}, "
            f"residual share {dual.residual_charge_share}",
        ]
        for f in dual.families:
            lines.append(
                f"  {f.family}: closed {f.n_closed} (charge {f.charge_closed}), "
                f"residual {f.n_residual} (charge {f.charge_residual})"
            )
    if clo is not None:
        lines.append(
            f"closure: closed={clo.closed} preperiod={clo.preperiod} "
            f"period={clo.period} idempotent={clo.idempotent}"
        )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Specialize the 136 rule set on a ledger and print both residual "
            "records (pack-side; closed is never certified)."
        )
    )
    parser.add_argument(
        "ledger",
        nargs="?",
        default=None,
        help="ledger CSV (default: ../harness/136/ledger.csv relative to this file)",
    )
    parser.add_argument(
        "--receipts",
        nargs="?",
        const=str(default_receipts_path()),
        default=None,
        metavar="FILE",
        help=(
            "specialize receipt_v0_rules() on recorded mbcad.receipt.v0 receipts "
            "(JSON or JSONL; default file: receipts_v0_recorded.jsonl next to this file)"
        ),
    )
    parser.add_argument(
        "--bound",
        type=int,
        default=DEFAULT_CHARGE_BOUND,
        help=f"declared fallback-charge bound (default {DEFAULT_CHARGE_BOUND})",
    )
    parser.add_argument(
        "--dynamic", default="", help="comma-separated columns treated as unknown"
    )
    parser.add_argument(
        "--date", default=None, help="also print a quiet-center line for this date"
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    args = parser.parse_args(list(argv) if argv is not None else None)
    dyn = tuple(c for c in (x.strip() for x in args.dynamic.split(",")) if c)
    if args.receipts is not None:
        return _main_receipts(args, dyn)
    path = Path(args.ledger) if args.ledger else default_ledger_path()
    try:
        rows = load_ledger(path)
        rules = ledger_136_rules(args.bound)
        run = specialize_ledger(rows, rules, dynamic=dyn)
        dual = dual_reading(rows, run)
        clo = closure(ledger_records(rows), rules, dynamic=dyn)
        line = quiet_center_line(run, args.date) if args.date else None
    except (ValueError, FileNotFoundError) as exc:
        print(f"residual_dual_specialize: {exc}", file=sys.stderr)
        return 1
    if args.json:
        out = run_to_dict(run, dual, clo)
        if line is not None:
            out["quiet_center_line"] = line
        json.dump(out, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_run(run, dual, clo))
        if line is not None:
            sys.stdout.write(line + "\n")
    return 0


def format_receipt_run(
    run: SpecializeRun,
    clo: Closure | None = None,
    receipts: Mapping[str, Mapping[str, Any]] | None = None,
) -> str:
    """Text report for a receipt run: the shared report, the absent schema
    keys, and every residual program."""
    lines = [format_run(run, None, clo).rstrip("\n")]
    if receipts is not None:
        absent = sorted(
            k for k in RECEIPT_V0_KEYS if all(k not in r for r in receipts.values())
        )
        lines.append(f"schema keys absent on every receipt: {', '.join(absent) or '(none)'}")
    lines.append("residual programs:")
    if not run.specialized.residual:
        lines.append("  (none)")
    for e in run.specialized.residual:
        pend = ", ".join(e.pending) or "(none)"
        lines.append(f"  {e.key}: {e.state}; pending {pend}; then {e.then or '(none)'}")
    return "\n".join(lines) + "\n"


def _main_receipts(args: argparse.Namespace, dyn: tuple[str, ...]) -> int:
    if args.ledger is not None:
        print(
            "residual_dual_specialize: give either a ledger or --receipts. No partial result.",
            file=sys.stderr,
        )
        return 1
    try:
        unknown = sorted(set(dyn) - RECEIPT_V0_KEYS)
        if unknown:
            raise SpecializeError(
                f"dynamic field(s) {unknown} are not keys of mbcad.receipt.v0. "
                "No partial result."
            )
        receipts = load_receipts(args.receipts)
        rules = receipt_v0_rules()
        run = specialize_receipts(
            receipts, rules, dynamic=dyn, source=Path(args.receipts).name
        )
        clo = closure(receipts, rules, dynamic=dyn)
        line = quiet_center_line(run, args.date) if args.date else None
    except (ValueError, OSError) as exc:
        print(f"residual_dual_specialize: {exc}", file=sys.stderr)
        return 1
    if args.json:
        out = run_to_dict(run, None, clo)
        if line is not None:
            out["quiet_center_line"] = line
        json.dump(out, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_receipt_run(run, clo, receipts))
        if line is not None:
            sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
