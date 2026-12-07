"""Tests for residual_ledger (pack-side only). Run:
python -m unittest test_residual_ledger   (from pack_side/)
"""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from residual_ledger import (
    COLUMNS,
    LedgerError,
    LedgerRow,
    compare,
    default_ledger_path,
    load_ledger,
    report,
    summarize,
    timing_diffs,
)


def _row(
    instance: str = "inst-a",
    family: str = "fam/one",
    vars: int = 3,
    clauses: int = 4,
    oracle: str = "UNSAT",
    solver: str = "UNSAT",
    agree: int = 1,
    path: str = "polynomial/pre-branch",
    fallback_charge: int = 0,
    det_binary: int = 0,
    det_local: int = 0,
    det_pair: int = 0,
    det_affine: int = 0,
    det_resolution: int = 1,
    solver_ms: int = 10,
    status: str = "ok",
) -> dict[str, object]:
    return dict(
        instance=instance,
        family=family,
        vars=vars,
        clauses=clauses,
        oracle=oracle,
        solver=solver,
        agree=agree,
        path=path,
        fallback_charge=fallback_charge,
        det_binary=det_binary,
        det_local=det_local,
        det_pair=det_pair,
        det_affine=det_affine,
        det_resolution=det_resolution,
        solver_ms=solver_ms,
        status=status,
    )


def _write_csv(
    directory: Path,
    name: str,
    rows: list[dict],
    header: list[str] | None = None,
) -> Path:
    path = directory / name
    fieldnames = header if header is not None else list(COLUMNS)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


class TestCleanLedger(unittest.TestCase):
    def test_clean_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_csv(
                Path(tmp),
                "clean.csv",
                [
                    _row(
                        "a",
                        family="fam/one",
                        fallback_charge=0,
                        path="polynomial/pre-branch",
                        det_resolution=1,
                        solver_ms=5,
                    ),
                    _row(
                        "b",
                        family="fam/one",
                        fallback_charge=0,
                        path="polynomial/pre-branch",
                        det_resolution=1,
                        solver_ms=7,
                    ),
                    _row(
                        "c",
                        family="fam/two",
                        fallback_charge=12,
                        path="exponential-fallback",
                        det_resolution=0,
                        det_binary=1,
                        solver_ms=9,
                    ),
                ],
            )
            rows = load_ledger(path)
            self.assertEqual(len(rows), 3)
            summary = summarize(rows)
            self.assertEqual(summary.residual_state, "executable-slice")
            self.assertNotEqual(summary.residual_state, "certified")
            self.assertEqual(summary.n_rows, 3)
            self.assertEqual(summary.agreement.n_agree, 3)
            self.assertEqual(summary.agreement.n_mismatch, 0)
            self.assertEqual(summary.agreement.mismatches, ())
            self.assertEqual(len(summary.families), 2)
            one = summary.families[0]
            self.assertEqual(one.family, "fam/one")
            self.assertEqual(one.count, 2)
            self.assertEqual(one.path_counts, (("polynomial/pre-branch", 2),))
            self.assertEqual(one.fallback_charge.count_positive, 0)
            self.assertEqual(one.fallback_charge.min, 0)
            self.assertEqual(one.fallback_charge.max, 0)
            self.assertEqual(one.fallback_charge.sum, 0)
            self.assertEqual(dict(one.detector_hits)["det_resolution"], 2)
            two = summary.families[1]
            self.assertEqual(two.fallback_charge.count_positive, 1)
            self.assertEqual(two.fallback_charge.min, 12)
            self.assertEqual(two.fallback_charge.max, 12)
            self.assertEqual(two.fallback_charge.sum, 12)
            self.assertEqual(dict(two.detector_hits)["det_binary"], 1)
            self.assertEqual(summary.totals.fallback_charge.count_positive, 1)
            self.assertEqual(summary.totals.fallback_charge.sum, 12)
            self.assertEqual(summary.timing.sum, 21)
            self.assertIn("non-residual", summary.timing.note)
            self.assertIn("wall-clock", summary.timing.note)
            self.assertEqual(summary.totals.fallback_charge.sum, 12)


class TestMismatch(unittest.TestCase):
    def test_mismatch_state_and_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_csv(
                Path(tmp),
                "mismatch.csv",
                [
                    _row("ok-one"),
                    _row(
                        "bad-one",
                        oracle="SAT",
                        solver="UNSAT",
                        agree=0,
                        path="exponential-fallback",
                        fallback_charge=4,
                        det_resolution=0,
                    ),
                    _row("ok-two"),
                ],
            )
            rows = load_ledger(path)
            summary = summarize(rows)
            self.assertEqual(summary.residual_state, "mismatch")
            self.assertEqual(summary.agreement.n_agree, 2)
            self.assertEqual(summary.agreement.n_mismatch, 1)
            self.assertEqual(summary.agreement.mismatches, ("bad-one",))
            self.assertNotIn("certified", summary.residual_state)


class TestBadHeader(unittest.TestCase):
    def test_missing_column_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            header = [c for c in COLUMNS if c != "fallback_charge"]
            path = _write_csv(Path(tmp), "missing.csv", [_row()], header=header)
            with self.assertRaises(LedgerError) as ctx:
                load_ledger(path)
            msg = str(ctx.exception)
            self.assertIn("missing columns", msg)
            self.assertIn("fallback_charge", msg)
            self.assertIn("No partial result", msg)

    def test_unknown_column_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            header = list(COLUMNS) + ["extra_col"]
            row = _row()
            row["extra_col"] = "nope"
            path = _write_csv(Path(tmp), "extra.csv", [row], header=header)
            with self.assertRaises(LedgerError) as ctx:
                load_ledger(path)
            msg = str(ctx.exception)
            self.assertIn("unknown columns", msg)
            self.assertIn("extra_col", msg)
            self.assertIn("No partial result", msg)

    def test_empty_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.csv"
            path.write_text("", encoding="utf-8")
            with self.assertRaises(LedgerError) as ctx:
                load_ledger(path)
            self.assertIn("missing header", str(ctx.exception))


class TestCompare(unittest.TestCase):
    def test_ignores_solver_ms_but_catches_path_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = [
                _row("a", path="polynomial/pre-branch", fallback_charge=0, solver_ms=11),
                _row(
                    "b",
                    path="exponential-fallback",
                    fallback_charge=8,
                    det_resolution=0,
                    solver_ms=22,
                ),
            ]
            other_rows = [
                _row("a", path="polynomial/pre-branch", fallback_charge=0, solver_ms=99),
                _row(
                    "b",
                    path="exponential-fallback",
                    fallback_charge=8,
                    det_resolution=0,
                    solver_ms=1,
                ),
            ]
            path_a = _write_csv(Path(tmp), "a.csv", base)
            path_b = _write_csv(Path(tmp), "b.csv", other_rows)
            a = load_ledger(path_a)
            b = load_ledger(path_b)
            self.assertEqual(compare(a, b), ())
            self.assertEqual(timing_diffs(a, b), ("a", "b"))

            changed = [
                _row("a", path="polynomial/pre-branch", fallback_charge=0, solver_ms=99),
                _row(
                    "b",
                    path="polynomial/pre-branch",
                    fallback_charge=8,
                    det_resolution=0,
                    solver_ms=1,
                ),
            ]
            path_c = _write_csv(Path(tmp), "c.csv", changed)
            c = load_ledger(path_c)
            self.assertEqual(compare(a, c), (("b", "path"),))

    def test_presence_diff(self):
        ra = LedgerRow(**_row("only-left"))  # type: ignore[arg-type]
        rb = LedgerRow(**_row("only-right"))  # type: ignore[arg-type]
        self.assertEqual(
            compare((ra,), (rb,)),
            (("only-left", "presence"), ("only-right", "presence")),
        )


class TestAbsent(unittest.TestCase):
    def test_absent_state_for_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "no-such-ledger.csv"
            rep = report(path)
            self.assertEqual(rep.residual_state, "absent")
            self.assertIsNone(rep.summary)
            self.assertNotIn("certified", rep.residual_state)


class TestRealRepoLedger(unittest.TestCase):
    def test_repo_ledger_when_present(self):
        path = default_ledger_path()
        if not path.is_file():
            self.skipTest(f"repo ledger not present at {path}")
        rows = load_ledger(path)
        summary = summarize(rows)
        self.assertEqual(summary.n_rows, 97)
        self.assertEqual(summary.agreement.n_mismatch, 0)
        self.assertEqual(summary.agreement.n_agree, 97)
        self.assertEqual(summary.residual_state, "executable-slice")
        self.assertEqual(len(summary.families), 8)
        self.assertTrue(all(row.status == "ok" for row in rows))
        self.assertEqual(compare(rows, rows), ())
        self.assertIn("non-residual", summary.timing.note)
        self.assertTrue(all(isinstance(row.solver_ms, int) for row in rows))


if __name__ == "__main__":
    unittest.main()
