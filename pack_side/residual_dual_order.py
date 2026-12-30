"""Residual dual-order utility (pack-side only).

Given a finite configuration and a documented deterministic step rule, return
the exact tail length (preperiod, mu) and minimal cycle length (period, lambda)
of the orbit, plus an optional dual reading supplied by the caller.

Scope
-----
* Pack-side utility and commentary. Standard library only. Python 3.10+.
* No import of the kernel or the stepper. No new face. No term enters
  \\(\\dot{E}\\). Schema remains ``mbcad.receipt.v0``.
* Fail-closed: if ``max_steps`` rule applications do not reach a repeated
  state, the result is ``closed=False`` with ``period=None`` (the analogue of
  the empty return). The function never guesses a period.
* Budget status: such a result also carries ``status="not_closed_within_budget"``
  and ``budget_exhausted=True``. It says only that no repeat was observed
  within the step limit. It is never a statement that the orbit does not
  close. A closed result carries ``status="closed"``.

Step-limit independence
-----------------------
``python residual_dual_order.py --step-limit-independence`` (optionally
``--json``) records, for every worked example, the smallest step limit at
which the orbit closes and re-runs the orbit at larger limits. Above that
limit, (preperiod, period) and the digest of the closure orbit must not
change. Before any run, each worked example gets a predicted closing bound
derived from its declared rule and start. The observed min_closing_steps must
be at most that bound; otherwise the row is falsified and the record fails.

Dual readings (row L6)
----------------------
A dual reading is a re-description of the same orbit. It follows from the
orbit by an exact rewrite (a factorization, a split of steps, a word of
labels) and therefore adds no independent residual. It is arithmetic by
construction. Anything beyond arithmetic or combinatorics (labor-hour,
holographic, or any narrative reading of a cycle) stays overlay and is not
provided here.

Run ``python residual_dual_order.py`` to print the worked examples.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Hashable

__all__ = [
    "Trace",
    "OrbitResult",
    "freeze",
    "residual_dual_order",
    "period_factorization",
    "tail_cycle_split",
    "return_word",
    "Example",
    "EXAMPLES",
    "STATUS_CLOSED",
    "STATUS_NOT_CLOSED_WITHIN_BUDGET",
    "STATUS_NOT_CLOSED",
    "STEP_LIMIT_FORMAT",
    "DeclaredRule",
    "predict_closing_bound",
    "closure_orbit",
    "orbit_digest",
    "step_limit_independence",
]

DEFAULT_MAX_STEPS = 1_000_000
DEFAULT_CYCLE_KEEP = 64

STATUS_CLOSED = "closed"
STATUS_NOT_CLOSED_WITHIN_BUDGET = "not_closed_within_budget"
# Reserved for a structural non-closure result. residual_dual_order never
# returns it: a finite step limit cannot show that an orbit never repeats.
STATUS_NOT_CLOSED = "not_closed"

STEP_LIMIT_FORMAT = "pack-side.step-limit-independence.v0"
STEP_LIMIT_CEILING = 1000


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------


def freeze(x: Any) -> Hashable:
    """Return a hashable copy of ``x``. The input is never mutated.

    list and tuple become tuple; set and frozenset become frozenset; dict
    becomes a frozenset of (key, frozen value) pairs. Everything else must
    already be hashable, otherwise ``TypeError`` is raised.
    """
    if isinstance(x, (list, tuple)):
        return tuple(freeze(v) for v in x)
    if isinstance(x, (set, frozenset)):
        return frozenset(freeze(v) for v in x)
    if isinstance(x, dict):
        return frozenset((freeze(k), freeze(v)) for k, v in x.items())
    hash(x)  # raises TypeError for unhashable objects
    return x


@dataclass(frozen=True)
class Trace:
    """The orbit as seen by a dual_map.

    states: the distinct states in visit order (tail first, then one cycle).
    preperiod: tail length mu. period: minimal cycle length lambda.
    The cycle is ``states[preperiod:]``.
    """

    states: tuple
    preperiod: int
    period: int


@dataclass(frozen=True)
class OrbitResult:
    """Result of :func:`residual_dual_order`.

    preperiod: tail length mu, or None when not closed.
    period: minimal cycle length lambda, or None when not closed.
    cycle: the cycle states (tuple) when period <= cycle_keep, else the count
        of cycle states (int). None when not closed.
    dual: output of dual_map, or None (also None when not closed).
    closed: True only if a repeated state was actually observed.
    steps: number of rule applications performed.
    status: "closed" when a repeated state was observed, otherwise
        "not_closed_within_budget". "not_closed" is never returned.
    budget_exhausted: True only when the step limit was reached without a
        repeated state.
    steps_taken: same number as steps, named for the budget record.
    max_steps: the step limit the run was given.
    """

    preperiod: int | None
    period: int | None
    cycle: tuple | int | None
    dual: Any
    closed: bool
    steps: int
    status: str = ""
    budget_exhausted: bool = False
    steps_taken: int = 0
    max_steps: int = DEFAULT_MAX_STEPS


def residual_dual_order(
    config: Any,
    rule: Callable[[Any], Any],
    dual_map: Callable[[Trace], Any] | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    cycle_keep: int = DEFAULT_CYCLE_KEEP,
) -> OrbitResult:
    """Exact orbit closure of a deterministic rule on a finite configuration.

    config: start state. It is frozen with :func:`freeze` into a hashable
        form; the original object is never mutated or returned.
    rule: deterministic one-step function. It receives the frozen form of a
        state and returns the next state, which is frozen again. The rule must
        depend only on its argument; a rule with hidden state voids the result.
    dual_map: optional function from :class:`Trace` to a dual reading. It is
        a re-description of the same orbit and adds no independent residual
        (row L6). It is called only when the orbit closes.
    max_steps: maximum number of rule applications. A repeat found on the
        last permitted application still counts as closed. Otherwise the
        result is ``closed=False`` with ``period=None``.
    cycle_keep: return the cycle states themselves when period <= cycle_keep,
        else only their count.

    The seen-state dictionary records the first visit index of every state, so
    the first repeat gives the minimal cycle length exactly. Memory is
    proportional to the number of steps taken.
    """
    if not isinstance(max_steps, int) or isinstance(max_steps, bool) or max_steps < 0:
        raise ValueError("max_steps must be a non-negative int")
    state = freeze(config)
    seen: dict[Hashable, int] = {state: 0}
    order: list[Hashable] = [state]
    steps = 0
    while steps < max_steps:
        state = freeze(rule(state))
        steps += 1
        if state in seen:
            mu = seen[state]
            lam = steps - mu
            trace = Trace(states=tuple(order), preperiod=mu, period=lam)
            cycle: tuple | int = trace.states[mu:] if lam <= cycle_keep else lam
            dual = dual_map(trace) if dual_map is not None else None
            return OrbitResult(
                mu, lam, cycle, dual, True, steps,
                status=STATUS_CLOSED, budget_exhausted=False,
                steps_taken=steps, max_steps=max_steps,
            )
        seen[state] = steps
        order.append(state)
    return OrbitResult(
        None, None, None, None, False, steps,
        status=STATUS_NOT_CLOSED_WITHIN_BUDGET, budget_exhausted=True,
        steps_taken=steps, max_steps=max_steps,
    )


# ---------------------------------------------------------------------------
# Built-in dual readings (arithmetic and combinatorics only)
# ---------------------------------------------------------------------------


def period_factorization(trace: Trace) -> tuple[tuple[int, int], ...]:
    """Prime factorization of the period as ((prime, exponent), ...).

    Exact rewrite of lambda (row L6). Trial division; intended for modest
    periods.
    """
    n = trace.period
    out: Counter[int] = Counter()
    p = 2
    while p * p <= n:
        while n % p == 0:
            out[p] += 1
            n //= p
        p += 1
    if n > 1:
        out[n] += 1
    return tuple(sorted(out.items()))


def tail_cycle_split(trace: Trace) -> tuple[int, int]:
    """(steps spent in the tail, steps spent on the cycle) = (mu, lambda).

    The honest stand-in for a "labor versus output" reading: a split of the
    visited states into those never returned to and those on the cycle. It is
    the same pair as the result's (preperiod, period) and adds nothing to it.
    """
    return (trace.preperiod, trace.period)


def return_word(label: Callable[[Any], Any]) -> Callable[[Trace], tuple]:
    """Build a dual_map that gives the word of observable labels per step.

    ``label`` is supplied by the caller and maps a state to an observable. The
    word lists the labels of ``states`` in visit order (tail first, then one
    pass of the cycle). It is a re-description of the orbit (row L6).
    """

    def _word(trace: Trace) -> tuple:
        return tuple(label(s) for s in trace.states)

    return _word


# ---------------------------------------------------------------------------
# EXAMPLES
# Every closing rule below is a documented deterministic map. The expected
# (preperiod, period) pairs were computed by running this module and are
# re-checked by test_residual_dual_order.py. No value is asserted from memory.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Example:
    name: str
    config: Any
    rule: Callable[[Any], Any]
    dual_map: Callable[[Trace], Any]
    closing_rule: str
    expected: tuple[int, int]  # (preperiod, period)


def bulgarian_step(partition: tuple[int, ...]) -> tuple[int, ...]:
    """Bulgarian solitaire: take one card from every pile, form a new pile of
    that many cards, drop empty piles, sort piles in descending order."""
    new_pile = len(partition)
    rest = [p - 1 for p in partition if p > 1]
    return tuple(sorted(rest + [new_pile], reverse=True))


def double_mod_243(x: int) -> int:
    """x -> 2x mod 243. From x = 1 the period is the multiplicative order of 2
    modulo 243 = 3^5. This is a label tie to the 3^5 number family in the
    owner's diagram stub under row L5 (a coincidence of labels, not an
    adjacency), and the period is arithmetic by construction (row L6)."""
    return (2 * x) % 243


def rotate_five(arm: int) -> int:
    """Five-arm rotation: arm -> arm + 1 mod 5. One step is 72 degrees."""
    return (arm + 1) % 5


def ducci_step(t: tuple[int, ...]) -> tuple[int, ...]:
    """Ducci map: (a, b, c, d) -> (|a-b|, |b-c|, |c-d|, |d-a|)."""
    n = len(t)
    return tuple(abs(t[i] - t[(i + 1) % n]) for i in range(n))



def _is_int(x: Any) -> bool:
    return type(x) is int


@dataclass(frozen=True)
class DeclaredRule:
    """A declared deterministic rule, used both to derive the closing bound
    and to run the worked example.

    tighter names an invariant subset that the rule declares. It is a method
    name, never a numeric bound. The bound is always computed from this
    declaration and the start.
    """
    kind: str
    modulus: int | None = None
    operand: int | None = None
    tighter: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "modulus": self.modulus,
            "operand": self.operand,
            "tighter": self.tighter,
        }

    def __call__(self, state: Any) -> Any:
        if self.kind == "bulgarian":
            return bulgarian_step(state)
        if self.kind == "modular-multiply":
            return (self.operand * state) % self.modulus
        if self.kind == "modular-add":
            return (state + self.operand) % self.modulus
        if self.kind == "ducci":
            return ducci_step(state)
        raise ValueError("unknown declared rule %r" % (self.kind,))


ALLOWED_TIGHTER = {
    "bulgarian": (),
    "modular-multiply": ("gcd-class",),
    "modular-add": ("additive-subgroup",),
    "ducci": ("difference-range",),
}


def predict_closing_bound(rule: Any, start: Any) -> dict[str, Any]:
    """Derive an upper bound on preperiod + period before running the rule.

    The bound is the number of states in a finite set that contains the start
    and is closed under the declared rule, or the size of a declared invariant
    subset. The rule itself is not applied here.
    """
    if not isinstance(rule, DeclaredRule):
        raise ValueError("no declared finite rule from which to derive a closing bound")
    kind = rule.kind
    if not isinstance(kind, str) or kind not in ALLOWED_TIGHTER:
        raise ValueError("unknown declared rule %r" % (kind,))
    if rule.tighter is not None and rule.tighter not in ALLOWED_TIGHTER[kind]:
        raise ValueError("declared tighter bound %r does not apply to %s" % (rule.tighter, kind))
    start = freeze(start)
    if kind in ("modular-multiply", "modular-add"):
        m = rule.modulus
        if not _is_int(m) or m < 1 or not _is_int(rule.operand):
            raise ValueError("modular rule needs a positive integer modulus and an integer operand")
        if not _is_int(start) or not 0 <= start < m:
            raise ValueError("modular start must be an integer residue in 0..modulus-1")
        bound = m
        derivation = "%d residues modulo %d" % (m, m)
        if rule.tighter == "gcd-class":
            if math.gcd(rule.operand, m) != 1:
                raise ValueError("gcd-class requires a multiplier coprime to the modulus")
            g = math.gcd(start, m)
            bound = sum(1 for x in range(m) if math.gcd(x, m) == g)
            derivation = "%d residues modulo %d with gcd %d" % (bound, m, g)
        elif rule.tighter == "additive-subgroup":
            bound = m // math.gcd(rule.operand, m)
            derivation = "%d / gcd(%d, %d) = %d residues in the additive subgroup coset" % (
                m, rule.operand, m, bound)
    else:
        if rule.modulus is not None or rule.operand is not None:
            raise ValueError("%s takes neither modulus nor operand" % kind)
        if (not isinstance(start, tuple) or not start
                or not all(_is_int(x) and x >= 0 for x in start)):
            raise ValueError("%s start must be a non-empty tuple of non-negative integers" % kind)
        if kind == "bulgarian":
            if any(x < 1 for x in start) or list(start) != sorted(start, reverse=True):
                raise ValueError("bulgarian start must be positive piles in nonincreasing order")
            n = sum(start)
            counts = [0] * (n + 1)
            counts[0] = 1
            for part in range(1, n + 1):
                for total in range(part, n + 1):
                    counts[total] += counts[total - part]
            bound = counts[n]
            derivation = "p(%d) = %d integer partitions of %d" % (n, bound, n)
        else:
            k = len(start)
            m = max(start)
            bound = (m + 1) ** k
            derivation = "(%d + 1)^%d = %d tuples with entries in 0..%d" % (m, k, bound, m)
            if rule.tighter == "difference-range":
                d = max(start) - min(start)
                extra = 0 if m <= d else 1
                tighter = (d + 1) ** k + extra
                if tighter < bound:
                    bound = tighter
                    derivation = "(%d + 1)^%d + %d = %d difference-range tuples and start" % (
                        d, k, extra, bound)
    return {
        "declared_rule": rule.as_dict(),
        "start": _plain(start),
        "predicted_closing_bound": bound,
        "bound_derivation": derivation,
    }


def prediction_status(minimum: Any, bound: Any) -> str:
    """not-yet-falsified only for an integer observation within an integer bound."""
    if _is_int(minimum) and _is_int(bound) and minimum >= 1 and bound >= 1 and minimum <= bound:
        return "not-yet-falsified"
    return "falsified"


EXAMPLES: tuple[Example, ...] = (
    Example(
        name="Bulgarian solitaire n=6 from (6,)",
        config=(6,),
        rule=DeclaredRule("bulgarian"),
        dual_map=tail_cycle_split,
        closing_rule="bulgarian_step; reaches the fixed point (3, 2, 1)",
        expected=(3, 1),
    ),
    Example(
        name="Bulgarian solitaire n=7 from (7,)",
        config=(7,),
        rule=DeclaredRule("bulgarian"),
        dual_map=tail_cycle_split,
        closing_rule="bulgarian_step; 7 is not triangular, so the cycle is longer than 1",
        expected=(3, 4),
    ),
    Example(
        name="Order of 2 mod 243 from x=1",
        config=1,
        rule=DeclaredRule("modular-multiply", modulus=243, operand=2),
        dual_map=period_factorization,
        closing_rule="x -> 2x mod 243; period is the multiplicative order of 2",
        expected=(0, 162),
    ),
    Example(
        name="Five-arm rotation by 72 degrees from arm 0",
        config=0,
        rule=DeclaredRule("modular-add", modulus=5, operand=1),
        dual_map=return_word(lambda arm: 72 * arm),
        closing_rule="arm -> arm + 1 mod 5; word lists the angle in degrees",
        expected=(0, 5),
    ),
    Example(
        name="Ducci on (1, 2, 3, 4)",
        config=(1, 2, 3, 4),
        rule=DeclaredRule("ducci"),
        dual_map=tail_cycle_split,
        closing_rule="ducci_step; reaches (0, 0, 0, 0)",
        expected=(5, 1),
    ),
)


# ---------------------------------------------------------------------------
# Step-limit independence record
# ---------------------------------------------------------------------------


def closure_orbit(config: Any, rule: Callable[[Any], Any], max_steps: int) -> tuple | None:
    """Distinct states in visit order (tail, then one cycle), or None.

    None is returned when no repeated state is observed within max_steps.
    The start state is first. The last entry is the state visited just before
    the first repeat.
    """
    if not isinstance(max_steps, int) or isinstance(max_steps, bool) or max_steps < 0:
        raise ValueError("max_steps must be a non-negative int")
    state = freeze(config)
    seen = {state}
    order = [state]
    steps = 0
    while steps < max_steps:
        state = freeze(rule(state))
        steps += 1
        if state in seen:
            return tuple(order)
        seen.add(state)
        order.append(state)
    return None


def _plain(x: Any) -> Any:
    if isinstance(x, tuple):
        return [_plain(v) for v in x]
    if isinstance(x, frozenset):
        return sorted((_plain(v) for v in x), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    return repr(x)


def orbit_digest(states: tuple) -> str:
    """SHA-256 of the canonical JSON of the closure orbit."""
    payload = json.dumps(_plain(tuple(states)), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def sweep_limits(min_steps: int) -> tuple[int, ...]:
    """The closing limit, then the larger limits 2x, max(16, 4x), and 1000."""
    out: list[int] = []
    for value in (min_steps, 2 * min_steps, max(16, 4 * min_steps), STEP_LIMIT_CEILING):
        if value >= min_steps and value not in out:
            out.append(value)
    return tuple(out)


def _budget_view(r: OrbitResult) -> dict[str, Any]:
    return {
        "max_steps": r.max_steps,
        "closed": r.closed,
        "status": r.status,
        "budget_exhausted": r.budget_exhausted,
        "steps_taken": r.steps_taken,
        "preperiod": r.preperiod,
        "period": r.period,
    }


def step_limit_independence(examples: tuple[Example, ...] = EXAMPLES) -> dict[str, Any]:
    """Deterministic step-limit independence record for the worked examples."""
    examples = tuple(examples)
    predictions: list[tuple[dict[str, Any], str | None]] = []
    for ex in examples:
        try:
            predictions.append((predict_closing_bound(ex.rule, ex.config), None))
        except (ValueError, TypeError) as exc:
            predictions.append(({
                "declared_rule": None,
                "start": None,
                "predicted_closing_bound": None,
                "bound_derivation": None,
            }, str(exc)))
    rows: list[dict[str, Any]] = []
    for ex, (prediction, prediction_problem) in zip(examples, predictions):
        row: dict[str, Any] = {"name": ex.name}
        row.update(prediction)
        if prediction_problem is not None and isinstance(ex.rule, DeclaredRule):
            row.update({
                "prediction_status": "falsified",
                "ok": False,
                "problem": "no predicted closing bound: " + prediction_problem,
            })
            rows.append(row)
            continue
        full = residual_dual_order(ex.config, ex.rule)
        if not full.closed:
            row["prediction_status"] = "falsified"
            row["ok"] = False
            row["problem"] = "example does not close at the default step limit"
            rows.append(row)
            continue
        minimum = full.preperiod + full.period
        below = residual_dual_order(ex.config, ex.rule, max_steps=minimum - 1)
        at_min = residual_dual_order(ex.config, ex.rule, max_steps=minimum)
        runs = []
        for limit in sweep_limits(minimum):
            r = residual_dual_order(ex.config, ex.rule, max_steps=limit)
            orbit = closure_orbit(ex.config, ex.rule, limit)
            runs.append({
                "max_steps": limit,
                "closed": r.closed,
                "status": r.status,
                "budget_exhausted": r.budget_exhausted,
                "steps_taken": r.steps_taken,
                "preperiod": r.preperiod,
                "period": r.period,
                "orbit_sha256": None if orbit is None else orbit_digest(orbit),
            })
        reference = (runs[0]["preperiod"], runs[0]["period"], runs[0]["orbit_sha256"])
        invariant = all(
            run["closed"] and (run["preperiod"], run["period"], run["orbit_sha256"]) == reference
            for run in runs
        )
        below_ok = (
            not below.closed
            and below.status == STATUS_NOT_CLOSED_WITHIN_BUDGET
            and below.budget_exhausted
            and below.steps_taken == minimum - 1
        )
        min_ok = at_min.closed and at_min.status == STATUS_CLOSED and at_min.steps_taken == minimum
        predicted_status = prediction_status(minimum, prediction["predicted_closing_bound"])
        row.update({
            "prediction_status": predicted_status,
            "preperiod": full.preperiod,
            "period": full.period,
            "min_closing_steps": minimum,
            "below_min": _budget_view(below),
            "at_min_closes": bool(min_ok),
            "runs": runs,
            "invariant": invariant,
            "orbit_sha256": reference[2],
            "ok": bool(below_ok and min_ok and invariant and reference[2] is not None
                       and predicted_status == "not-yet-falsified"),
        })
        if predicted_status == "falsified":
            row["problem"] = (
                "no predicted closing bound: " + prediction_problem
                if prediction_problem is not None else
                "min_closing_steps=%s exceeds or does not match predicted_closing_bound=%s"
                % (minimum, prediction["predicted_closing_bound"])
            )
        rows.append(row)
    return {
        "format": STEP_LIMIT_FORMAT,
        "format_note": "format label only, not a schema; schema remains mbcad.receipt.v0",
        "ok": bool(rows) and all(row["ok"] for row in rows),
        "examples": rows,
    }


def format_step_limit_record(rec: dict[str, Any]) -> str:
    lines = [
        "step-limit independence (%s; format label only, not a schema; schema remains mbcad.receipt.v0)"
        % rec["format"],
        "ok: %s" % rec["ok"],
    ]
    for row in rec["examples"]:
        if "min_closing_steps" not in row:
            lines.append("- %s: %s prediction_status=%s" % (
                row["name"], row.get("problem"), row.get("prediction_status")))
            continue
        below = row["below_min"]
        lines.append("- %s" % row["name"])
        lines.append(
            "    preperiod=%s period=%s min_closing_steps=%s"
            % (row["preperiod"], row["period"], row["min_closing_steps"])
        )
        lines.append(
            "    predicted_closing_bound=%s min_closing_steps=%s prediction_status=%s"
            % (row.get("predicted_closing_bound"), row["min_closing_steps"],
               row.get("prediction_status"))
        )
        lines.append(
            "    max_steps=%s: closed=%s status=%s budget_exhausted=%s"
            % (below["max_steps"], below["closed"], below["status"], below["budget_exhausted"])
        )
        lines.append(
            "    limits=%s invariant=%s orbit_sha256=%s"
            % (",".join(str(run["max_steps"]) for run in row["runs"]), row["invariant"], row["orbit_sha256"])
        )
    total = len(rec["examples"])
    held = sum(1 for row in rec["examples"] if row.get("prediction_status") == "not-yet-falsified")
    falsified = total - held
    lines.append("predicted closing bounds: %d/%d not-yet-falsified, %d falsified" % (
        held, total, falsified))
    return "\n".join(lines) + "\n"


def _main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        as_json = "--json" in args
        rest = [a for a in args if a != "--json"]
        if rest != ["--step-limit-independence"]:
            print("usage: residual_dual_order.py [--step-limit-independence [--json]]", file=sys.stderr)
            return 2
        rec = step_limit_independence()
        if as_json:
            json.dump(rec, sys.stdout, indent=2, sort_keys=True)
            sys.stdout.write("\n")
        else:
            sys.stdout.write(format_step_limit_record(rec))
        return 0 if rec["ok"] else 1
    print("residual_dual_order examples (pack-side; dual = re-description, row L6)")
    for ex in EXAMPLES:
        r = residual_dual_order(ex.config, ex.rule, ex.dual_map)
        print(f"- {ex.name}")
        print(f"    closing rule: {ex.closing_rule}")
        print(f"    closed={r.closed} preperiod={r.preperiod} period={r.period}")
        print(f"    cycle={r.cycle}")
        print(f"    dual={r.dual}")
    r = residual_dual_order((7,), bulgarian_step, max_steps=2)
    print(f"- fail-closed demo (max_steps=2): closed={r.closed} period={r.period} status={r.status}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
