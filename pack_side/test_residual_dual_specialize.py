"""Tests for residual_dual_specialize (pack-side only). Run:
python -m unittest test_residual_dual_specialize   (from pack_side/)
"""

from __future__ import annotations

import copy
import json
import unittest

from residual_dual_specialize import (
    FORMAT,
    Atom,
    Clause,
    SpecializeError,
    canonical_json,
    closure,
    digest,
    dual_reading,
    format_run,
    ledger_136_rules,
    ledger_records,
    quiet_center_line,
    run_to_dict,
    specialize,
    specialize_ledger,
    specialize_receipts,
)
from residual_ledger import default_ledger_path, load_ledger


def _rules() -> tuple[Clause, ...]:
    return (
        Clause("hold-neg", (Atom("x", "<", 0),), "hold"),
        Clause("close-small", (Atom("x", "<=", 10), Atom("tag", "==", "a")), "close"),
        Clause("close-tagged", (Atom("tag", "in", ["b", "c"]),), "close"),
        Clause("close-never", (Atom("x", ">", 1000),), "close"),
    )


_RECORDS = {
    "r1": {"x": -1, "tag": "a"},
    "r2": {"x": 3, "tag": "a"},
    "r3": {"x": 50, "tag": "b"},
    "r4": {"x": 50, "tag": "z"},
}


def _receipt(**over):
    # Shape of the example in pack_side_auditor (required keys, R_event DIRTY).
    rec = {
        "schema": "mbcad.receipt.v0",
        "thesis": "LIVE",
        "y_shape": [3, 4],
        "SINK": "open",
        "R_event": "DIRTY",
        "load_final": 0.4,
        "gate_frac_on": 0.25,
        "pump_live": True,
    }
    rec.update(over)
    return rec


class TestSpecialize(unittest.TestCase):
    def test_static_split(self):
        run = specialize(_RECORDS, _rules())
        s, p = run.specialized, run.specializer
        self.assertEqual(run.format, FORMAT)
        self.assertEqual((s.n_rows, s.n_closed, s.n_held, s.n_open), (4, 2, 1, 1))
        self.assertEqual(s.closed_keys, ("r2", "r3"))
        self.assertEqual([(e.key, e.state, e.pending, e.then) for e in s.residual],
                         [("r1", "held", (), "hold-neg"), ("r4", "open", (), None)])
        self.assertEqual(p.unused, ("close-never",))
        self.assertEqual(p.unmatched, ("close-never",))
        self.assertEqual(p.shadowed, ())
        self.assertEqual(p.undecidable, ())

    def test_dynamic_field_leaves_pending_program(self):
        run = specialize(_RECORDS, _rules(), dynamic=("x",))
        s, p = run.specialized, run.specializer
        self.assertEqual(s.n_closed, 0)
        by = {e.key: e for e in s.residual}
        # r3: hold-neg pending, close-small false (tag), close-tagged true.
        self.assertEqual(by["r3"].pending, ("hold-neg",))
        self.assertEqual(by["r3"].then, "close-tagged")
        self.assertEqual(by["r2"].pending, ("hold-neg", "close-small", "close-never"))
        self.assertIsNone(by["r2"].then)
        self.assertIn(("hold-neg", 4), p.undecidable)
        self.assertEqual(p.dynamic, ("x",))

    def test_shadowed_clause(self):
        rules = (
            Clause("close-any-a", (Atom("tag", "==", "a"),), "close"),
            Clause("close-small", (Atom("x", "<=", 10), Atom("tag", "==", "a")), "close"),
        )
        p = specialize(_RECORDS, rules).specializer
        self.assertEqual(p.shadowed, ("close-small",))

    def test_deterministic_and_order_free(self):
        a = specialize(_RECORDS, _rules())
        rev = dict(reversed(list(_RECORDS.items())))
        b = specialize(rev, _rules())
        self.assertEqual(run_to_dict(a), run_to_dict(b))
        self.assertEqual(len(a.specialized.residual_sha256), 64)
        self.assertEqual(a.specialized.residual_sha256, digest([
            {"key": "r1", "state": "held", "pending": [], "then": "hold-neg"},
            {"key": "r4", "state": "open", "pending": [], "then": None},
        ]))

    def test_records_not_mutated(self):
        before = copy.deepcopy(_RECORDS)
        specialize(_RECORDS, _rules(), dynamic=("tag",))
        self.assertEqual(_RECORDS, before)

    def test_closure_idempotent(self):
        clo = closure(_RECORDS, _rules())
        self.assertTrue(clo.closed)
        self.assertEqual(clo.period, 1)
        self.assertTrue(clo.idempotent)

    def test_canonical_json(self):
        self.assertEqual(canonical_json({"b": 1, "a": [1, 2]}), '{"a":[1,2],"b":1}')


class TestFailClosed(unittest.TestCase):
    def test_bad_operator(self):
        with self.assertRaises(SpecializeError):
            Atom("x", "~", 1)

    def test_ordered_op_needs_number(self):
        with self.assertRaises(SpecializeError):
            Atom("x", "<", "a")

    def test_type_mismatch(self):
        with self.assertRaises(SpecializeError):
            specialize({"r": {"x": "five"}}, (Clause("c", (Atom("x", "==", 5),), "close"),))

    def test_bad_verdict_and_empty_clause(self):
        with self.assertRaises(SpecializeError):
            Clause("c", (Atom("x", "==", 1),), "maybe")
        with self.assertRaises(SpecializeError):
            Clause("c", (), "close")

    def test_duplicate_names(self):
        c = Clause("c", (Atom("x", "==", 1),), "close")
        with self.assertRaises(SpecializeError):
            specialize(_RECORDS, (c, c))

    def test_bad_bound(self):
        with self.assertRaises(SpecializeError):
            ledger_136_rules(-1)

    def test_quiet_center_date(self):
        run = specialize(_RECORDS, _rules())
        with self.assertRaises(SpecializeError):
            quiet_center_line(run, "17-12-2026")


class TestReceipts(unittest.TestCase):
    def test_receipt_run_and_outside_schema(self):
        rules = (
            Clause("close-live-pump", (Atom("pump_live", "==", True),), "close"),
            Clause("close-band", (Atom("holonomy_band", "==", "low"),), "close"),
        )
        receipts = {"a": _receipt(), "b": _receipt(pump_live=False)}
        run = specialize_receipts(receipts, rules)
        self.assertEqual(run.specialized.closed_keys, ("a",))
        self.assertEqual(run.specializer.outside_schema, ("close-band",))
        self.assertEqual(run.specialized.residual[0].pending, ())

    def test_subset_receipt_leaves_atoms_unknown(self):
        rules = (Clause("close-low-load", (Atom("load_final", "<", 0.5),), "close"),)
        rec = _receipt()
        del rec["load_final"]
        run = specialize_receipts({"a": rec}, rules)
        self.assertEqual(run.specialized.residual[0].pending, ("close-low-load",))

    def test_receipt_requires_dirty_and_keys(self):
        rules = (Clause("c", (Atom("SINK", "==", "open"),), "close"),)
        with self.assertRaises(SpecializeError):
            specialize_receipts({"a": _receipt(R_event="CLEAN")}, rules)
        rec = _receipt()
        del rec["y_shape"]
        with self.assertRaises(SpecializeError):
            specialize_receipts({"a": rec}, rules)


class TestLedger136(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load_ledger(default_ledger_path())

    def test_solver_ms_refused(self):
        rules = (Clause("c", (Atom("solver_ms", "<", 10),), "close"),)
        with self.assertRaises(SpecializeError):
            specialize_ledger(self.rows, rules)
        with self.assertRaises(SpecializeError):
            specialize_ledger(self.rows, dynamic=("solver_ms",))
        with self.assertRaises(SpecializeError):
            specialize_ledger(self.rows, dynamic=("no_such_column",))

    def test_records_exclude_solver_ms(self):
        recs = ledger_records(self.rows)
        self.assertEqual(len(recs), len(self.rows))
        self.assertTrue(all("solver_ms" not in r for r in recs.values()))

    def test_recorded_split(self):
        run = specialize_ledger(self.rows)
        s, p = run.specialized, run.specializer
        self.assertEqual((s.n_rows, s.n_closed, s.n_held, s.n_open), (97, 41, 0, 56))
        self.assertEqual(dict(s.closed_by),
                         {"close-pre-branch-exit": 25, "close-charge-within-bound": 16})
        self.assertEqual(p.shadowed, ("close-resolution-detector", "close-binary-detector"))
        self.assertEqual(p.unmatched,
                         ("hold-oracle-disagreement", "hold-status-not-ok", "close-local-detector"))
        self.assertTrue(all(e.state == "open" and e.then is None for e in s.residual))
        dual = dual_reading(self.rows, run)
        self.assertEqual(dual.charge_total, 241658968)
        self.assertEqual(dual.charge_closed + dual.charge_residual, dual.charge_total)
        self.assertEqual(dual.closed_fraction, "41/97")
        clo = closure(ledger_records(self.rows), ledger_136_rules())
        self.assertTrue(clo.idempotent)

    def test_dynamic_charge(self):
        run = specialize_ledger(self.rows, dynamic=("fallback_charge",))
        self.assertEqual(run.specialized.n_closed, 0)
        self.assertEqual(dict(run.specializer.undecidable),
                         {"close-pre-branch-exit": 25, "close-charge-within-bound": 72})

    def test_outputs_serialize(self):
        run = specialize_ledger(self.rows)
        dual = dual_reading(self.rows, run)
        out = run_to_dict(run, dual)
        self.assertEqual(json.loads(json.dumps(out))["format"], FORMAT)
        self.assertIn("closed fraction 41/97", format_run(run, dual))
        line = quiet_center_line(run, "2026-12-17")
        self.assertTrue(line.startswith("[2026-12-17] residual: "))
        self.assertNotIn("\n", line)


if __name__ == "__main__":
    unittest.main()
