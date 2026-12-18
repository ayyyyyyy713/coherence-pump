"""Tests for residual_dual_specialize (pack-side only). Run:
python -m unittest test_residual_dual_specialize   (from pack_side/)
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
    RECEIPT_V0_KEYS,
    default_receipts_path,
    load_receipts,
    main,
    receipt_v0_rules,
    DERIVATION_FORMAT,
    SPEC_FORMAT,
    SPLIT_FORMAT,
    rule_set_spec,
    rules_from_spec,
    spec_digest,
    split_ledger,
    split_receipts,
    split_record,
    verify_derivation,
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


def _recorded():
    return load_receipts(default_receipts_path())


class TestRecordedReceipts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipts = _recorded()
        cls.rules = receipt_v0_rules()

    def test_fixture_shape(self):
        self.assertEqual(
            sorted(self.receipts),
            ["cold-deferred", "cold-live", "colder-deferred", "colder-live",
             "hot-deferred", "hot-live"],
        )
        for key, rec in self.receipts.items():
            self.assertTrue(set(rec) <= RECEIPT_V0_KEYS, key)
            self.assertEqual(len(rec), 25, key)
            self.assertNotIn("Qstar", rec)
            self.assertNotIn("center", rec)
            self.assertEqual(rec["schema"], "mbcad.receipt.v0")
            self.assertEqual(rec["R_event"], "DIRTY")
            self.assertIsInstance(rec["SINK"], list)
            self.assertIsInstance(rec["y_shape"], int)
            self.assertFalse(rec["pump_live"])
            self.assertTrue(rec["success"])
        self.assertEqual(
            sorted(r["y_shape"] for r in self.receipts.values()), [56, 56, 56, 59, 59, 59]
        )
        self.assertEqual(
            sorted(k for k, r in self.receipts.items() if r["R_event_gate"] == "NATIVE"),
            ["colder-deferred", "colder-live"],
        )

    def test_all_known_run(self):
        run = specialize_receipts(self.receipts, self.rules)
        s, p = run.specialized, run.specializer
        self.assertEqual((s.n_rows, s.n_closed, s.n_held, s.n_open), (6, 6, 0, 0))
        self.assertEqual(dict(s.closed_by),
                         {"close-deferred-holonomy-withheld": 3, "close-live-empty-sink": 3})
        self.assertEqual(s.residual, ())
        self.assertEqual(s.input_sha256,
                         "214f241b748b82413e2c51ac133b527491acf0a56bc0e426d0d5009d6bc54cfd")
        self.assertEqual(s.residual_sha256, digest([]))
        self.assertEqual(p.rules_sha256,
                         "45f67187aa38fadb5784786662ff636410aeb14146900629e407362050ca4093")
        self.assertEqual(p.shadowed, ("close-native-event-record",))
        self.assertEqual(p.unmatched, ("hold-run-not-successful", "close-pump-live",
                                       "hold-load-above-soft-threshold"))
        self.assertEqual(p.undecidable, ())
        self.assertEqual(p.outside_schema, ())
        self.assertEqual(p.self_sha256,
                         "06cb7fd38a87e57283f7ebdabb260879c19762eb9b45c8efeeac800016df3533")
        clo = closure(self.receipts, self.rules)
        self.assertEqual((clo.closed, clo.preperiod, clo.period, clo.idempotent),
                         (True, 1, 1, True))

    def test_dynamic_thesis_residual_programs(self):
        run = specialize_receipts(self.receipts, self.rules, dynamic=("thesis",))
        s, p = run.specialized, run.specializer
        self.assertEqual((s.n_closed, s.n_held, s.n_open), (0, 0, 6))
        self.assertEqual(s.residual_sha256,
                         "e86c80d4e8c2fd2dada47adecfecbaa168435d61045b7b11c8e69e4d7c749177")
        progs = {e.key: (e.pending, e.then) for e in s.residual}
        self.assertEqual(progs["colder-live"],
                         (("close-live-empty-sink",), "close-native-event-record"))
        self.assertEqual(progs["colder-deferred"],
                         (("close-deferred-holonomy-withheld",), "close-native-event-record"))
        self.assertEqual(progs["hot-live"], (("close-live-empty-sink",), None))
        self.assertEqual(dict(p.undecidable),
                         {"close-deferred-holonomy-withheld": 3, "close-live-empty-sink": 3})
        self.assertEqual(p.self_sha256,
                         "d36bccacdeb95f9c79e3e3712edf883c95c4307522f4dd116e50ab7137c1f473")
        clo = closure(self.receipts, self.rules, dynamic=("thesis",))
        self.assertEqual((clo.closed, clo.preperiod, clo.period), (True, 0, 1))

    def test_deterministic_and_order_free(self):
        a = specialize_receipts(self.receipts, self.rules, dynamic=("SINK",))
        b = specialize_receipts(dict(reversed(list(_recorded().items()))), self.rules,
                                dynamic=("SINK",))
        self.assertEqual(run_to_dict(a), run_to_dict(b))
        self.assertEqual(_recorded(), self.receipts)

    def test_receipts_not_mutated(self):
        before = copy.deepcopy(self.receipts)
        specialize_receipts(self.receipts, self.rules, dynamic=("thesis",))
        self.assertEqual(self.receipts, before)

    def test_outside_schema_clause_surfaced(self):
        rules = self.rules + (
            Clause("close-band", (Atom("holonomy_band", "==", "DEAD"),), "close"),
        )
        run = specialize_receipts(self.receipts, rules)
        self.assertEqual(run.specializer.outside_schema, ("close-band",))
        self.assertEqual(run.specialized.n_closed, 6)

    def test_internal_numeric_event_refused(self):
        # The kernel's internal residual dict carries R_event 0.0; the printed
        # receipt says DIRTY. The recorded file carries DIRTY; 0.0 is refused.
        bad = copy.deepcopy(self.receipts)
        bad["cold-live"]["R_event"] = 0.0
        with self.assertRaises(SpecializeError):
            specialize_receipts(bad, self.rules)

    def test_loader_shapes_and_fail_closed(self):
        rows = [{"key": k, "receipt": v} for k, v in self.receipts.items()]
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "array.json").write_text(json.dumps(rows))
            (d / "map.json").write_text(json.dumps(self.receipts))
            (d / "bare.jsonl").write_text(
                "\n".join(json.dumps(v) for v in self.receipts.values()) + "\n")
            self.assertEqual(load_receipts(d / "array.json"), self.receipts)
            self.assertEqual(load_receipts(d / "map.json"), self.receipts)
            self.assertEqual(sorted(load_receipts(d / "bare.jsonl")),
                             ["r1", "r2", "r3", "r4", "r5", "r6"])
            cases = {
                "dup.jsonl": "\n".join(json.dumps(rows[0]) for _ in range(2)),
                "extra.jsonl": json.dumps(dict(rows[0], note="x")),
                "unknown.jsonl": json.dumps(
                    {"key": "a", "receipt": dict(rows[0]["receipt"], holonomy_band="DEAD")}),
                "dirty.jsonl": json.dumps(
                    {"key": "a", "receipt": dict(rows[0]["receipt"], R_event=0.0)}),
                "missing.jsonl": json.dumps(
                    {"key": "a", "receipt": {k: v for k, v in rows[0]["receipt"].items()
                                             if k != "y_shape"}}),
                "empty.jsonl": "\n",
                "bad.jsonl": "{not json",
                "list.jsonl": "[1, 2]",
            }
            for name, text in cases.items():
                (d / name).write_text(text)
                with self.assertRaises(SpecializeError, msg=name):
                    load_receipts(d / name)
            with self.assertRaises(SpecializeError):
                load_receipts(d / "absent.jsonl")

    def test_cli_receipts(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--receipts"]), 0)
        text = out.getvalue()
        self.assertIn("closed: 6", text)
        self.assertIn("schema keys absent on every receipt: Qstar, center", text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--receipts", "--dynamic", "thesis", "--date", "2026-12-17"]), 0)
        text = out.getvalue()
        self.assertIn("undecidable: close-deferred-holonomy-withheld=3, close-live-empty-sink=3", text)
        self.assertIn("colder-live: open; pending close-live-empty-sink; then close-native-event-record", text)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(main(["--receipts", "--dynamic", "no_such_key"]), 1)
            self.assertEqual(main(["ledger.csv", "--receipts"]), 1)
        self.assertIn("No partial result.", err.getvalue())

    def test_import_has_no_kernel_and_no_side_effects(self):
        here = Path(__file__).resolve().parent
        code = (
            "import sys, os\n"
            "before = sorted(os.listdir('.'))\n"
            "import residual_dual_specialize as m\n"
            "assert 'coherence_pump' not in sys.modules\n"
            "assert 'scipy' not in sys.modules\n"
            "assert sorted(os.listdir('.')) == before\n"
            "assert len(m.load_receipts(m.default_receipts_path())) == 6\n"
            "print('ok')\n"
        )
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        res = subprocess.run([sys.executable, "-c", code], cwd=here, env=env,
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "ok")
        src = (here / "residual_dual_specialize.py").read_text()
        self.assertNotIn("import coherence_pump", src)
        self.assertNotIn("from coherence_pump", src)


def _reseal(split):
    """Recompute derivation_sha256 after a change, as a tamperer might."""
    der = split["derivation"]
    der["derivation_sha256"] = digest({k: v for k, v in der.items() if k != "derivation_sha256"})
    return split


_SYNTH_RULES = (
    Clause("hold-neg", (Atom("x", "<", 0),), "hold"),
    Clause("close-small", (Atom("x", "<=", 10), Atom("tag", "==", "a")), "close"),
    Clause("close-tagged", (Atom("tag", "in", ["b", "c"]),), "close"),
    Clause("close-never", (Atom("x", ">", 1000),), "close"),
)
_SYNTH = {
    "r1": {"x": -1, "tag": "a"},
    "r2": {"x": 3, "tag": "a"},
    "r3": {"x": 50, "tag": "b"},
    "r4": {"x": 50, "tag": "z"},
}


class TestSpecHashing(unittest.TestCase):
    def test_spec_shape_and_stability(self):
        spec = rule_set_spec(receipt_v0_rules())
        self.assertEqual(spec["format"], SPEC_FORMAT)
        self.assertEqual([c["name"] for c in spec["clauses"]],
                         [c.name for c in receipt_v0_rules()])
        again = rule_set_spec(rules_from_spec(json.loads(json.dumps(spec))))
        self.assertEqual(canonical_json(spec), canonical_json(again))
        self.assertEqual(spec_digest(spec), spec_digest(again))
        self.assertEqual(len(spec_digest(spec)), 64)

    def test_spec_is_order_and_content_sensitive(self):
        rules = receipt_v0_rules()
        base = spec_digest(rule_set_spec(rules))
        swapped = spec_digest(rule_set_spec((rules[1], rules[0]) + tuple(rules[2:])))
        changed = spec_digest(rule_set_spec(rules[:5] + (
            Clause("hold-load-above-soft-threshold", (Atom("load_final", ">", 0.2),), "hold"),)))
        self.assertNotEqual(base, swapped)
        self.assertNotEqual(base, changed)
        self.assertEqual(base, spec_digest(rule_set_spec(receipt_v0_rules())))

    def test_spec_holds_no_input(self):
        self.assertEqual(set(rule_set_spec(ledger_136_rules())), {"format", "clauses"})
        self.assertNotEqual(spec_digest(rule_set_spec(ledger_136_rules())),
                            spec_digest(rule_set_spec(ledger_136_rules(5))))

    def test_rules_from_spec_fail_closed(self):
        spec = rule_set_spec(_SYNTH_RULES)
        for bad in ({}, dict(spec, extra=1), dict(spec, format="other"),
                    dict(spec, clauses="x"), "spec"):
            with self.assertRaises(SpecializeError):
                rules_from_spec(bad)
        bad_atom = copy.deepcopy(spec)
        bad_atom["clauses"][0]["atoms"][0]["op"] = "~"
        with self.assertRaises(SpecializeError):
            rules_from_spec(bad_atom)


class TestSplitRecord(unittest.TestCase):
    def test_synthetic_split_and_verify(self):
        sp = split_record(_SYNTH, _SYNTH_RULES)
        self.assertEqual(sp["format"], SPLIT_FORMAT)
        self.assertEqual(set(sp), {"format", "spec", "inputs", "derivation"})
        der = sp["derivation"]
        self.assertEqual(der["spec_sha256"], spec_digest(sp["spec"]))
        self.assertEqual(der["input_sha256"], specialize(_SYNTH, _SYNTH_RULES).specialized.input_sha256)
        self.assertEqual([s["key"] for s in der["steps"]], ["r1", "r2", "r3", "r4"])
        self.assertEqual([s["outcome"] for s in der["steps"]], ["held", "closed", "closed", "open"])
        self.assertEqual(der["steps"][0]["residual"]["state"], "held")
        self.assertIsNone(der["steps"][1]["residual"])
        v = verify_derivation(json.loads(json.dumps(sp)))
        self.assertTrue(v.ok, v.problems)
        self.assertEqual([c for c, _ in v.checks],
                         ["shape", "spec_sha256", "input_sha256", "outside",
                          "derivation_sha256", "steps", "output"])

    def test_dynamic_steps_record_unknown(self):
        sp = split_record(_SYNTH, _SYNTH_RULES, dynamic=("x",))
        step = next(s for s in sp["derivation"]["steps"] if s["key"] == "r3")
        self.assertEqual(step["clauses"][0]["value"], "unknown")
        self.assertEqual(step["pending"], ["hold-neg"])
        self.assertEqual(step["residual"]["then"], "close-tagged")
        self.assertTrue(verify_derivation(sp).ok)

    def test_ledger_split(self):
        rows = load_ledger(default_ledger_path())
        sp = split_ledger(rows)
        self.assertEqual(sp["derivation"]["input_kind"], "ledger")
        self.assertIn("solver_ms", sp["derivation"]["refused"])
        self.assertTrue(all("solver_ms" not in r for r in sp["inputs"].values()))
        self.assertEqual(len(sp["derivation"]["steps"]), 97)
        self.assertEqual(sp["derivation"]["output"]["specialized"]["n_closed"], 41)
        self.assertTrue(verify_derivation(sp).ok)
        self.assertTrue(verify_derivation(split_ledger(rows, dynamic=("fallback_charge",))).ok)

    def test_split_is_deterministic_and_order_free(self):
        a = split_record(_SYNTH, _SYNTH_RULES)
        b = split_record(dict(reversed(list(_SYNTH.items()))), _SYNTH_RULES)
        self.assertEqual(canonical_json(a), canonical_json(b))

    def test_inputs_not_mutated(self):
        before = copy.deepcopy(_SYNTH)
        split_record(_SYNTH, _SYNTH_RULES, dynamic=("tag",))
        self.assertEqual(_SYNTH, before)


class TestRecordedReceiptSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipts = load_receipts(default_receipts_path())

    def test_all_known(self):
        sp = split_receipts(self.receipts, source="receipts_v0_recorded.jsonl")
        der = sp["derivation"]
        self.assertEqual(sorted(sp["inputs"]), sorted(self.receipts))
        self.assertEqual(der["input_sha256"],
                         "214f241b748b82413e2c51ac133b527491acf0a56bc0e426d0d5009d6bc54cfd")
        self.assertEqual(len(der["steps"]), 6)
        self.assertTrue(all(s["outcome"] == "closed" for s in der["steps"]))
        self.assertEqual(der["output"]["specialized"]["residual_sha256"],
                         "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945")
        v = verify_derivation(sp)
        self.assertTrue(v.ok, v.problems)

    def test_each_recorded_receipt_alone(self):
        for key, rec in self.receipts.items():
            sp = split_receipts({key: rec})
            self.assertEqual(len(sp["derivation"]["steps"]), 1, key)
            self.assertTrue(verify_derivation(sp).ok, key)

    def test_dynamic_thesis(self):
        sp = split_receipts(self.receipts, dynamic=("thesis",))
        steps = {s["key"]: s for s in sp["derivation"]["steps"]}
        self.assertTrue(all(s["outcome"] == "open" for s in steps.values()))
        self.assertEqual(steps["colder-live"]["residual"]["then"], "close-native-event-record")
        self.assertEqual(sp["derivation"]["output"]["specialized"]["residual_sha256"],
                         "e86c80d4e8c2fd2dada47adecfecbaa168435d61045b7b11c8e69e4d7c749177")
        self.assertTrue(verify_derivation(sp).ok)

    def test_outside_schema_clause_skipped(self):
        rules = receipt_v0_rules() + (
            Clause("close-band", (Atom("holonomy_band", "==", "DEAD"),), "close"),)
        sp = split_receipts(self.receipts, rules)
        self.assertEqual(sp["derivation"]["outside"], ["close-band"])
        self.assertEqual(sp["derivation"]["steps"][0]["clauses"][-1]["value"], "skipped")
        self.assertTrue(verify_derivation(sp).ok)


class TestTamperRejection(unittest.TestCase):
    def setUp(self):
        self.sp = split_receipts(load_receipts(default_receipts_path()),
                                 source="receipts_v0_recorded.jsonl")

    def assertRejected(self, sp, check=None):
        v = verify_derivation(sp)
        self.assertFalse(v.ok)
        self.assertTrue(v.problems)
        if check is not None:
            self.assertIn(check, [c for c, good in v.checks if not good], v.problems)
        return v

    def test_altered_rule(self):
        sp = copy.deepcopy(self.sp)
        sp["spec"]["clauses"][5]["atoms"][0]["value"] = 0.2
        self.assertRejected(sp, "spec_sha256")
        sp = _reseal(copy.deepcopy(sp))
        sp["derivation"]["spec_sha256"] = spec_digest(sp["spec"])
        _reseal(sp)
        self.assertRejected(sp)

    def test_mismatched_spec_sha256(self):
        sp = copy.deepcopy(self.sp)
        sp["derivation"]["spec_sha256"] = "0" * 64
        self.assertRejected(_reseal(sp), "spec_sha256")

    def test_altered_receipt(self):
        sp = copy.deepcopy(self.sp)
        sp["inputs"]["colder-live"]["R_event_gate"] = "ABSENT"
        self.assertRejected(_reseal(sp), "input_sha256")
        sp = copy.deepcopy(self.sp)
        sp["inputs"]["hot-live"]["thesis"] = "DEFERRED"
        sp["derivation"]["input_sha256"] = digest(sp["inputs"])
        sp["derivation"]["output"]["specialized"]["input_sha256"] = digest(sp["inputs"])
        self.assertRejected(_reseal(sp), "steps")

    def test_altered_outcome(self):
        sp = copy.deepcopy(self.sp)
        sp["derivation"]["steps"][0]["outcome"] = "open"
        self.assertRejected(sp, "derivation_sha256")
        self.assertRejected(_reseal(sp), "steps")
        sp = copy.deepcopy(self.sp)
        sp["derivation"]["output"]["specialized"]["n_closed"] = 5
        self.assertRejected(_reseal(sp), "output")

    def test_missing_step(self):
        sp = copy.deepcopy(self.sp)
        del sp["derivation"]["steps"][2]
        self.assertRejected(_reseal(sp), "steps")

    def test_extra_step(self):
        sp = copy.deepcopy(self.sp)
        sp["derivation"]["steps"].append(copy.deepcopy(sp["derivation"]["steps"][0]))
        self.assertRejected(_reseal(sp), "steps")

    def test_reordered_or_altered_step_values(self):
        sp = copy.deepcopy(self.sp)
        st = sp["derivation"]["steps"]
        st[0], st[1] = st[1], st[0]
        self.assertRejected(_reseal(sp), "steps")
        sp = copy.deepcopy(self.sp)
        sp["derivation"]["steps"][1]["clauses"][0]["value"] = "unknown"
        self.assertRejected(_reseal(sp), "steps")

    def test_dynamic_list_changed(self):
        sp = copy.deepcopy(self.sp)
        sp["derivation"]["dynamic"] = ["thesis"]
        self.assertRejected(_reseal(sp))

    def test_bad_shapes(self):
        for bad in (None, [], {}, {"format": SPLIT_FORMAT}, dict(self.sp, extra=1)):
            self.assertFalse(verify_derivation(bad).ok)
        sp = copy.deepcopy(self.sp)
        del sp["derivation"]["steps"]
        self.assertFalse(verify_derivation(sp).ok)


class TestSplitCli(unittest.TestCase):
    def test_emit_and_verify(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--receipts", "--emit-split"]), 0)
        sp = json.loads(out.getvalue())
        self.assertEqual(sp["format"], SPLIT_FORMAT)
        with tempfile.TemporaryDirectory() as d:
            good = Path(d) / "split.json"
            good.write_text(json.dumps(sp))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["--verify", str(good)]), 0)
            self.assertIn("verified: True", out.getvalue())
            sp["derivation"]["steps"] = sp["derivation"]["steps"][:-1]
            bad = Path(d) / "bad.json"
            bad.write_text(json.dumps(_reseal(sp)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["--verify", str(bad), "--json"]), 1)
            self.assertFalse(json.loads(out.getvalue())["ok"])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(main(["--verify", str(Path(d) / "absent.json")]), 1)
                self.assertEqual(main(["--receipts", "--verify", str(good)]), 1)

    def test_emit_ledger_split(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--emit-split"]), 0)
        self.assertTrue(verify_derivation(json.loads(out.getvalue())).ok)


if __name__ == "__main__":
    unittest.main()
