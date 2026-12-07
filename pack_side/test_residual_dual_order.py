"""Tests for residual_dual_order (pack-side only). Run:
python -m unittest test_residual_dual_order   (from pack_side/)
"""

import copy
import unittest

from residual_dual_order import (
    EXAMPLES,
    bulgarian_step,
    freeze,
    period_factorization,
    residual_dual_order,
    return_word,
    tail_cycle_split,
)


class TestExamples(unittest.TestCase):
    def test_all_examples_match_declared(self):
        for ex in EXAMPLES:
            with self.subTest(ex.name):
                r = residual_dual_order(ex.config, ex.rule, ex.dual_map)
                self.assertTrue(r.closed)
                self.assertEqual((r.preperiod, r.period), ex.expected)

    def test_bulgarian_6_fixed_point(self):
        r = residual_dual_order((3, 2, 1), bulgarian_step)
        self.assertEqual((r.preperiod, r.period), (0, 1))
        self.assertEqual(r.cycle, ((3, 2, 1),))

    def test_bulgarian_6_from_one_pile(self):
        r = residual_dual_order((6,), bulgarian_step)
        self.assertEqual((r.preperiod, r.period), (3, 1))
        self.assertEqual(r.cycle, ((3, 2, 1),))

    def test_bulgarian_7_cycle(self):
        r = residual_dual_order((7,), bulgarian_step, tail_cycle_split)
        self.assertEqual((r.preperiod, r.period), (3, 4))
        self.assertEqual(r.dual, (3, 4))
        self.assertEqual(len(r.cycle), 4)

    def test_order_of_two_mod_243(self):
        r = residual_dual_order(1, lambda x: 2 * x % 243, period_factorization)
        self.assertEqual((r.preperiod, r.period), (0, 162))
        self.assertEqual(r.dual, ((2, 1), (3, 4)))
        self.assertEqual(pow(2, 162, 243), 1)
        self.assertIsInstance(r.cycle, int)  # 162 > cycle_keep, count only
        self.assertEqual(r.cycle, 162)

    def test_five_arm_rotation(self):
        r = residual_dual_order(0, lambda a: (a + 1) % 5, return_word(lambda a: 72 * a))
        self.assertEqual((r.preperiod, r.period), (0, 5))
        self.assertEqual(r.dual, (0, 72, 144, 216, 288))

    def test_ducci_reaches_zero(self):
        from residual_dual_order import ducci_step

        r = residual_dual_order((1, 2, 3, 4), ducci_step)
        self.assertEqual((r.preperiod, r.period), (5, 1))
        self.assertEqual(r.cycle, ((0, 0, 0, 0),))

    def test_factorization_values(self):
        from residual_dual_order import Trace

        self.assertEqual(period_factorization(Trace((), 0, 1)), ())
        self.assertEqual(period_factorization(Trace((), 0, 12)), ((2, 2), (3, 1)))
        self.assertEqual(period_factorization(Trace((), 0, 97)), ((97, 1),))


class TestFailClosed(unittest.TestCase):
    def test_max_steps_hit(self):
        r = residual_dual_order(1, lambda x: 2 * x % 243, period_factorization, max_steps=100)
        self.assertFalse(r.closed)
        self.assertIsNone(r.period)
        self.assertIsNone(r.preperiod)
        self.assertIsNone(r.cycle)
        self.assertIsNone(r.dual)
        self.assertEqual(r.steps, 100)

    def test_boundary_exact_closure(self):
        # period 162 needs exactly 162 applications to see the repeat of x=1
        ok = residual_dual_order(1, lambda x: 2 * x % 243, max_steps=162)
        self.assertTrue(ok.closed)
        self.assertEqual(ok.period, 162)
        short = residual_dual_order(1, lambda x: 2 * x % 243, max_steps=161)
        self.assertFalse(short.closed)

    def test_zero_steps(self):
        r = residual_dual_order(0, lambda x: x, max_steps=0)
        self.assertFalse(r.closed)
        self.assertIsNone(r.period)

    def test_dual_not_called_when_open(self):
        calls = []
        residual_dual_order(1, lambda x: x + 1, lambda t: calls.append(t), max_steps=10)
        self.assertEqual(calls, [])

    def test_bad_max_steps(self):
        with self.assertRaises(ValueError):
            residual_dual_order(0, lambda x: x, max_steps=-1)


class TestNoMutation(unittest.TestCase):
    def test_list_config_unchanged(self):
        cfg = [6]
        before = copy.deepcopy(cfg)
        r = residual_dual_order(cfg, bulgarian_step)
        self.assertEqual(cfg, before)
        self.assertEqual((r.preperiod, r.period), (3, 1))

    def test_nested_and_dict_config_unchanged(self):
        cfg = {"a": [1, 2], "b": {3}}
        before = copy.deepcopy(cfg)
        r = residual_dual_order(cfg, lambda s: s)
        self.assertEqual(cfg, before)
        self.assertEqual((r.preperiod, r.period), (0, 1))

    def test_freeze_forms(self):
        self.assertEqual(freeze([1, [2, 3]]), (1, (2, 3)))
        self.assertEqual(freeze({1, 2}), frozenset({1, 2}))
        with self.assertRaises(TypeError):
            freeze(object.__new__(type("U", (), {"__hash__": None})))

    def test_result_is_frozen(self):
        r = residual_dual_order(0, lambda x: x)
        with self.assertRaises(Exception):
            r.period = 99


if __name__ == "__main__":
    unittest.main()
