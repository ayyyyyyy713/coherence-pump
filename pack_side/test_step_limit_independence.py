"""Tests for the step-limit independence record (pack-side only). Run:
python -m unittest test_step_limit_independence   (from pack_side/)

Broken-target cases copy pack_side/ into a temporary directory outside the
repository and change only the copy.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import residual_dual_order as rdo
import verify_pack_computations as vpc

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

MIN_CLOSING = {
    "Bulgarian solitaire n=6 from (6,)": 4,
    "Bulgarian solitaire n=7 from (7,)": 7,
    "Order of 2 mod 243 from x=1": 162,
    "Five-arm rotation by 72 degrees from arm 0": 5,
    "Ducci on (1, 2, 3, 4)": 6,
}


def _cli(*args, cwd=HERE):
    return subprocess.run([sys.executable, "residual_dual_order.py", *args], cwd=cwd,
                          capture_output=True, text=True)


class TestBudgetStatus(unittest.TestCase):
    def test_closed_result_status(self):
        r = rdo.residual_dual_order((6,), rdo.bulgarian_step)
        self.assertTrue(r.closed)
        self.assertEqual(r.status, "closed")
        self.assertFalse(r.budget_exhausted)
        self.assertEqual(r.steps_taken, r.steps)
        self.assertEqual(r.steps_taken, 4)
        self.assertEqual(r.max_steps, rdo.DEFAULT_MAX_STEPS)

    def test_budget_hit_is_not_closed_within_budget(self):
        r = rdo.residual_dual_order(1, lambda x: 2 * x % 243, max_steps=100)
        self.assertFalse(r.closed)
        self.assertEqual(r.status, "not_closed_within_budget")
        self.assertTrue(r.budget_exhausted)
        self.assertEqual((r.steps, r.steps_taken, r.max_steps), (100, 100, 100))
        self.assertIsNone(r.period)

    def test_zero_steps_is_not_closed_within_budget(self):
        r = rdo.residual_dual_order(0, lambda x: x, max_steps=0)
        self.assertFalse(r.closed)
        self.assertEqual(r.status, "not_closed_within_budget")
        self.assertTrue(r.budget_exhausted)
        self.assertEqual((r.steps_taken, r.max_steps), (0, 0))

    def test_status_never_structural_not_closed(self):
        self.assertEqual(rdo.STATUS_NOT_CLOSED, "not_closed")
        for ex in rdo.EXAMPLES:
            for limit in (0, 1, 2, 1000):
                r = rdo.residual_dual_order(ex.config, ex.rule, max_steps=limit)
                self.assertIn(r.status, ("closed", "not_closed_within_budget"))
                self.assertNotEqual(r.status, rdo.STATUS_NOT_CLOSED)
        r = rdo.residual_dual_order(0, lambda x: x + 1, max_steps=50)
        self.assertEqual(r.status, "not_closed_within_budget")

    def test_positional_construction_still_works(self):
        r = rdo.OrbitResult(1, 2, None, None, True, 3)
        self.assertEqual((r.preperiod, r.period, r.closed, r.steps), (1, 2, True, 3))

    def test_default_output_labels_budget_status(self):
        p = _cli()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("fail-closed demo (max_steps=2): closed=False period=None "
                      "status=not_closed_within_budget", p.stdout)

    def test_unknown_argument_exits_2(self):
        p = _cli("--no-such-mode")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        p = _cli("--json")
        self.assertEqual(p.returncode, 2)


class TestStepLimitBoundary(unittest.TestCase):
    def test_every_example_has_expected_minimum(self):
        self.assertEqual([ex.name for ex in rdo.EXAMPLES], list(MIN_CLOSING))

    def test_min_minus_one_hits_budget_and_min_closes(self):
        for ex in rdo.EXAMPLES:
            m = MIN_CLOSING[ex.name]
            with self.subTest(ex.name):
                self.assertEqual(m, ex.expected[0] + ex.expected[1])
                below = rdo.residual_dual_order(ex.config, ex.rule, max_steps=m - 1)
                self.assertFalse(below.closed)
                self.assertTrue(below.budget_exhausted)
                self.assertEqual(below.status, "not_closed_within_budget")
                self.assertEqual(below.steps_taken, m - 1)
                self.assertIsNone(below.preperiod)
                self.assertIsNone(below.period)
                at = rdo.residual_dual_order(ex.config, ex.rule, max_steps=m)
                self.assertTrue(at.closed)
                self.assertEqual(at.status, "closed")
                self.assertFalse(at.budget_exhausted)
                self.assertEqual((at.preperiod, at.period), ex.expected)
                self.assertEqual(at.steps_taken, m)

    def test_deliberate_budget_exhaustion_on_every_example(self):
        for ex in rdo.EXAMPLES:
            m = MIN_CLOSING[ex.name]
            for limit in range(0, m):
                with self.subTest(ex.name, limit=limit):
                    r = rdo.residual_dual_order(ex.config, ex.rule, max_steps=limit)
                    self.assertFalse(r.closed)
                    self.assertEqual(r.status, "not_closed_within_budget")
                    self.assertTrue(r.budget_exhausted)
                    self.assertEqual(r.max_steps, limit)
                    self.assertIsNone(rdo.closure_orbit(ex.config, ex.rule, limit))

    def test_invariance_at_larger_limits(self):
        for ex in rdo.EXAMPLES:
            m = MIN_CLOSING[ex.name]
            base = rdo.closure_orbit(ex.config, ex.rule, m)
            self.assertIsNotNone(base)
            self.assertEqual(len(base), m)
            digest = rdo.orbit_digest(base)
            for limit in (m, m + 1, 2 * m, max(16, 4 * m), 1000, 100000):
                with self.subTest(ex.name, limit=limit):
                    r = rdo.residual_dual_order(ex.config, ex.rule, max_steps=limit)
                    self.assertTrue(r.closed)
                    self.assertEqual((r.preperiod, r.period), ex.expected)
                    self.assertEqual(r.steps_taken, m)
                    self.assertEqual(rdo.closure_orbit(ex.config, ex.rule, limit), base)
                    self.assertEqual(rdo.orbit_digest(rdo.closure_orbit(ex.config, ex.rule, limit)), digest)

    def test_record_rows(self):
        rec = rdo.step_limit_independence()
        self.assertEqual(rec["format"], "pack-side.step-limit-independence.v0")
        self.assertIn("not a schema", rec["format_note"])
        self.assertIn("mbcad.receipt.v0", rec["format_note"])
        self.assertTrue(rec["ok"])
        self.assertEqual(len(rec["examples"]), 5)
        for row in rec["examples"]:
            m = MIN_CLOSING[row["name"]]
            self.assertEqual(row["min_closing_steps"], m)
            self.assertEqual(row["below_min"]["max_steps"], m - 1)
            self.assertEqual(row["below_min"]["status"], "not_closed_within_budget")
            self.assertTrue(row["at_min_closes"])
            self.assertTrue(row["invariant"])
            self.assertTrue(row["ok"])
            limits = [run["max_steps"] for run in row["runs"]]
            self.assertEqual(limits[0], m)
            self.assertEqual(limits, sorted(set(limits)))
            self.assertIn(1000, limits)
            self.assertTrue(all(x > m for x in limits[1:]))

    def test_record_not_ok_when_example_does_not_close(self):
        bad = rdo.Example("never repeats", 0, lambda x: x + 1, rdo.tail_cycle_split, "x+1", (0, 0))
        rec = rdo.step_limit_independence((bad,))
        self.assertFalse(rec["ok"])
        self.assertFalse(rec["examples"][0]["ok"])


class TestStepLimitCli(unittest.TestCase):
    def test_json_repeat_runs_byte_identical(self):
        outs = []
        for _ in range(3):
            p = _cli("--step-limit-independence", "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            outs.append(p.stdout)
        self.assertEqual(len(set(outs)), 1)
        rec = json.loads(outs[0])
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["format"], "pack-side.step-limit-independence.v0")

    def test_text_mode_repeat_runs_byte_identical(self):
        a = _cli("--step-limit-independence")
        b = _cli("--step-limit-independence", )
        self.assertEqual(a.returncode, 0)
        self.assertEqual(a.stdout, b.stdout)
        self.assertIn("ok: True", a.stdout)
        for m in MIN_CLOSING.values():
            self.assertIn("min_closing_steps=%d" % m, a.stdout)

    def test_cli_writes_nothing(self):
        before = sorted(p.name for p in HERE.iterdir())
        _cli("--step-limit-independence", "--json")
        self.assertEqual(sorted(p.name for p in HERE.iterdir()), before)


class _CopyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="step-limit-")
        self.repo = Path(self._tmp.name) / "repo"
        ignore = shutil.ignore_patterns(".git", "__pycache__")
        shutil.copytree(REPO / "pack_side", self.repo / "pack_side", ignore=ignore)
        shutil.copytree(REPO / "harness", self.repo / "harness", ignore=ignore)
        self.pack = self.repo / "pack_side"

    def tearDown(self):
        self._tmp.cleanup()

    def edit_target(self, old, new):
        path = self.pack / "residual_dual_order.py"
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def failed(self):
        return [c for c in vpc.check_step_limit_independence(self.pack).items if not c["ok"]]


class TestSeparateVerifier(_CopyCase):
    def test_copy_passes(self):
        self.assertEqual(self.failed(), [])

    def test_live_passes_and_counts(self):
        items = vpc.check_step_limit_independence(HERE).items
        self.assertTrue(items)
        self.assertTrue(all(c["ok"] for c in items), [c for c in items if not c["ok"]])
        self.assertTrue(all(c["claim"] == "C01" for c in items))

    def test_floyd_minimum_matches(self):
        own = vpc.recompute_step_limit_record()
        for name, m in MIN_CLOSING.items():
            self.assertEqual(own[name]["min_closing_steps"], m)
            self.assertTrue(own[name]["ok"])

    def test_wrong_min_closing_steps_rejected(self):
        self.edit_target('"min_closing_steps": minimum,', '"min_closing_steps": minimum + 1,')
        failed = self.failed()
        self.assertTrue(any("min_closing_steps" in c["check"] for c in failed), failed)
        p = _cli("--step-limit-independence", "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 0)

    def test_drifted_period_rejected(self):
        self.edit_target('"preperiod": r.preperiod,\n                "period": r.period,\n                "orbit_sha256"',
                         '"preperiod": r.preperiod,\n                "period": r.period + 1,\n                "orbit_sha256"')
        failed = self.failed()
        self.assertTrue(any("printed runs" in c["check"] for c in failed), failed)

    def test_drifted_preperiod_in_row_rejected(self):
        self.edit_target('"preperiod": full.preperiod,', '"preperiod": full.preperiod + 1,')
        failed = self.failed()
        self.assertTrue(any("printed preperiod" in c["check"] for c in failed), failed)

    def test_drifted_orbit_digest_rejected(self):
        self.edit_target('"orbit_sha256": reference[2],', '"orbit_sha256": "0" * 64,')
        failed = self.failed()
        self.assertTrue(any("orbit_sha256" in c["check"] for c in failed), failed)

    def test_budget_status_reported_as_structural_rejected(self):
        self.edit_target('status=STATUS_NOT_CLOSED_WITHIN_BUDGET, budget_exhausted=True,',
                         'status=STATUS_NOT_CLOSED, budget_exhausted=True,')
        failed = self.failed()
        self.assertTrue(any("below_min" in c["check"] for c in failed), failed)

    def test_budget_exhausted_flag_dropped_rejected(self):
        self.edit_target('status=STATUS_NOT_CLOSED_WITHIN_BUDGET, budget_exhausted=True,',
                         'status=STATUS_NOT_CLOSED_WITHIN_BUDGET, budget_exhausted=False,')
        failed = self.failed()
        self.assertTrue(any("below_min" in c["check"] for c in failed), failed)

    def test_missing_row_rejected(self):
        self.edit_target("def step_limit_independence(examples: tuple[Example, ...] = EXAMPLES)",
                         "def step_limit_independence(examples: tuple[Example, ...] = EXAMPLES[:4])")
        failed = self.failed()
        self.assertTrue(any("example names" in c["check"] or "row missing" in c["check"] for c in failed), failed)

    def test_non_json_output_rejected(self):
        self.edit_target('json.dump(rec, sys.stdout, indent=2, sort_keys=True)',
                         'sys.stdout.write("not json")')
        failed = self.failed()
        self.assertTrue(any("JSON" in c["check"] for c in failed), failed)

    def test_target_crash_rejected(self):
        (self.pack / "residual_dual_order.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
        self.assertTrue(self.failed())

    def test_verifier_own_floyd_detects_drift(self):
        # A wrong step rule changes the recomputed minimum and pair.
        preperiod, period = vpc.floyd_closure(0, lambda arm: (arm + 1) % 4)
        self.assertEqual((preperiod, period), (0, 4))


class TestPredictedClosingBound(unittest.TestCase):
    EXPECTED = {
        "Bulgarian solitaire n=6 from (6,)": 11,
        "Bulgarian solitaire n=7 from (7,)": 15,
        "Order of 2 mod 243 from x=1": 243,
        "Five-arm rotation by 72 degrees from arm 0": 5,
        "Ducci on (1, 2, 3, 4)": 625,
    }

    def test_bounds_and_observations(self):
        rec = rdo.step_limit_independence()
        self.assertTrue(rec["ok"])
        for row in rec["examples"]:
            with self.subTest(row["name"]):
                self.assertEqual(row["predicted_closing_bound"], self.EXPECTED[row["name"]])
                self.assertLessEqual(row["min_closing_steps"], row["predicted_closing_bound"])
                self.assertEqual(row["prediction_status"], "not-yet-falsified")
                self.assertIn(str(row["predicted_closing_bound"]), row["bound_derivation"])

    def test_all_predictions_precede_every_run(self):
        events = []
        predict = rdo.predict_closing_bound
        run = rdo.residual_dual_order

        def traced_predict(rule, start):
            events.append("predict")
            return predict(rule, start)

        def traced_run(*args, **kwargs):
            events.append("run")
            return run(*args, **kwargs)

        with mock.patch.object(rdo, "predict_closing_bound", traced_predict), \
                mock.patch.object(rdo, "residual_dual_order", traced_run):
            rec = rdo.step_limit_independence()
        self.assertTrue(rec["ok"])
        self.assertEqual(events[:5], ["predict"] * 5)
        self.assertNotIn("predict", events[5:])

    def test_bound_follows_declared_rule_and_start(self):
        cases = [
            (rdo.DeclaredRule("bulgarian"), (5, 3), 22),
            (rdo.DeclaredRule("modular-multiply", modulus=11, operand=2), 1, 11),
            (rdo.DeclaredRule("modular-add", modulus=7, operand=2), 0, 7),
            (rdo.DeclaredRule("ducci"), (1, 3), 16),
            (rdo.DeclaredRule("modular-multiply", modulus=243, operand=2, tighter="gcd-class"), 1, 162),
            (rdo.DeclaredRule("modular-add", modulus=6, operand=2, tighter="additive-subgroup"), 0, 3),
            (rdo.DeclaredRule("ducci", tighter="difference-range"), (1, 2, 3, 4), 257),
        ]
        # Bulgarian partitions of 8 number 22.
        for rule, start, bound in cases:
            with self.subTest(rule=rule, start=start):
                prediction = rdo.predict_closing_bound(rule, start)
                self.assertEqual(prediction["predicted_closing_bound"], bound)
                self.assertEqual(
                    vpc.recompute_closing_bound(rule.as_dict(), list(start) if isinstance(start, tuple) else start),
                    prediction)
                ex = rdo.Example("derived", start, rule, rdo.tail_cycle_split, "declared", (0, 0))
                rec = rdo.step_limit_independence((ex,))
                self.assertTrue(rec["ok"], rec)
                self.assertEqual(rec["examples"][0]["predicted_closing_bound"], bound)

    def test_inequality_boundary(self):
        self.assertEqual(rdo.prediction_status(5, 5), "not-yet-falsified")
        self.assertEqual(rdo.prediction_status(4, 5), "not-yet-falsified")
        for minimum, bound in ((6, 5), (5, 0), (None, 5), (5, None), (True, 5), (5, 5.0)):
            self.assertEqual(rdo.prediction_status(minimum, bound), "falsified")
            self.assertEqual(vpc.recompute_prediction_status(minimum, bound), "falsified")

    def test_exceeded_bound_falsifies_row(self):
        original = rdo.predict_closing_bound

        def lowered(rule, start):
            prediction = original(rule, start)
            if rule.kind == "modular-add":
                prediction["predicted_closing_bound"] = 4
            return prediction

        with mock.patch.object(rdo, "predict_closing_bound", lowered):
            rec = rdo.step_limit_independence()
            argv = ["--step-limit-independence"]
            with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                code = rdo._main(argv)
        self.assertFalse(rec["ok"])
        self.assertEqual(code, 1)
        self.assertEqual(
            [row["prediction_status"] for row in rec["examples"]],
            ["not-yet-falsified"] * 3 + ["falsified", "not-yet-falsified"])
        self.assertFalse(rec["examples"][3]["ok"])
        self.assertIn("predicted closing bounds: 4/5 not-yet-falsified, 1 falsified", out.getvalue())

    def test_missing_or_invalid_declaration_fails_closed(self):
        free = rdo.Example("undeclared", 0, lambda x: (x + 1) % 3,
                           rdo.tail_cycle_split, "undeclared", (0, 3))
        invalid = [
            rdo.Example("invalid", (1, 2), rdo.DeclaredRule("bulgarian"),
                        rdo.tail_cycle_split, "unsorted", (0, 0)),
            rdo.Example("numeric tighter", 1,
                        rdo.DeclaredRule("modular-multiply", modulus=5, operand=2, tighter=3),
                        rdo.tail_cycle_split, "invalid", (0, 0)),
            rdo.Example("unknown", 0, rdo.DeclaredRule("unknown"),
                        rdo.tail_cycle_split, "unknown", (0, 0)),
        ]
        for ex in [free, *invalid]:
            with self.subTest(ex.name):
                rec = rdo.step_limit_independence((ex,))
                self.assertFalse(rec["ok"])
                self.assertEqual(rec["examples"][0]["prediction_status"], "falsified")
                self.assertFalse(rec["examples"][0]["ok"])

    def test_no_bound_argument(self):
        p = _cli("--step-limit-independence", "--predicted-closing-bound", "1000")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")

    def test_note_lists_each_bound(self):
        note = (HERE / "residual_dual_order_note.md").read_text(encoding="utf-8")
        for row in rdo.step_limit_independence()["examples"]:
            self.assertIn("| %d | %s | %d | not-yet-falsified |" % (
                row["predicted_closing_bound"], row["bound_derivation"], row["min_closing_steps"]), note)

    def test_c01_controls_rejected(self):
        import negative_control_record as nc
        import preregistered_checks as pc

        stored = {r["claim_id"]: r["expectation"]
                  for r in pc.load_stored(HERE / "preregistered_checks.json")["rows"]}
        controls = {c["claim_id"]: c for c in
                    json.loads((HERE / "negative_control_record.json").read_text(encoding="utf-8"))["controls"]}
        self.assertEqual(controls["C01"]["mutation"], "orbit_start")
        with tempfile.TemporaryDirectory(prefix="predicted-bound-") as tmp:
            copy = Path(tmp)
            shutil.copytree(HERE, copy / "pack_side", ignore=shutil.ignore_patterns("__pycache__"))
            baseline = nc.run_row(copy, stored["C01"], None)
            result = nc.run_row(copy, stored["C01"], controls["C01"])
            self.assertEqual(nc.classify(baseline, result), "rejected")
            self.assertEqual(result["exit_codes"], [0, 0])
            self.assertTrue(result["problems"])
            self.assertTrue(all("missing marker" in problem for problem in result["problems"]), result)
            target = copy / "pack_side" / "residual_dual_order.py"
            target.write_bytes(nc.mutate(target.read_bytes(), "orbit_start"))
            out = _cli(cwd=copy / "pack_side")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("closed=True preperiod=2 period=3", out.stdout)
            p = _cli("--step-limit-independence", "--json", cwd=copy / "pack_side")
            self.assertEqual(p.returncode, 0, p.stderr)
            first = json.loads(p.stdout)["examples"][0]
            self.assertEqual((first["preperiod"], first["period"]), (2, 3))
            self.assertEqual(first["predicted_closing_bound"], 7)


class TestPredictedBoundVerifier(_CopyCase):
    def test_lowered_bound_falsifies_and_is_rejected(self):
        self.edit_target('        "predicted_closing_bound": bound,',
                         '        "predicted_closing_bound": 0,')
        p = _cli("--step-limit-independence", "--json", cwd=self.pack)
        self.assertEqual(p.returncode, 1)
        rec = json.loads(p.stdout)
        self.assertFalse(rec["ok"])
        self.assertTrue(all(row["prediction_status"] == "falsified" for row in rec["examples"]))
        failed = self.failed()
        self.assertTrue(any("predicted_closing_bound" in c["check"] for c in failed), failed)

    def test_raised_printed_bound_rejected(self):
        # A larger bound still satisfies the inequality, but is not the derived bound.
        self.edit_target("        row.update(prediction)\n",
                         "        row.update(prediction)\n        row[\"predicted_closing_bound\"] += 1\n")
        failed = self.failed()
        self.assertTrue(any("predicted_closing_bound" in c["check"] for c in failed), failed)

    def test_rule_edit_changes_bound_and_is_rejected(self):
        old = 'DeclaredRule("modular-add", modulus=5, operand=1)'
        self.edit_target(old, 'DeclaredRule("modular-add", modulus=7, operand=1)')
        p = _cli("--step-limit-independence", "--json", cwd=self.pack)
        rec = json.loads(p.stdout)
        self.assertEqual(rec["examples"][3]["predicted_closing_bound"], 7)
        failed = self.failed()
        self.assertTrue(any("declared_rule" in c["check"] for c in failed), failed)
        self.assertTrue(any("predicted_closing_bound" in c["check"] for c in failed), failed)

    def test_missing_prediction_rejected(self):
        self.edit_target("        row.update(prediction)\n", "        pass\n")
        failed = self.failed()
        self.assertTrue(any("printed declaration" in c["check"] for c in failed), failed)



if __name__ == "__main__":
    unittest.main()
