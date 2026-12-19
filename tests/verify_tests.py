# SPDX-License-Identifier: GPL-3.0-only
"""Run solver-level regression tests against Z3; no LLVM dependency."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from verify import encode, run, verify

Z3 = sys.argv.pop(1) if len(sys.argv) > 1 else "z3"


def evidence(*held):
    return {"root": "unknown:worker", "function": "worker",
            "location": "test.cpp:1", "held": list(held)}


def candidate(cycle, *rows):
    return {"cycle": cycle, "alternatives": list(rows)}


class VerificationTests(unittest.TestCase):
    def check_status(self, expected, c):
        result = verify(c, Z3, 5000)
        self.assertEqual(expected, result["status"], result)
        return result

    def test_inversion(self):
        r = self.check_status("SAT", candidate(["A", "B", "A"],
                              [evidence("A")], [evidence("B")]))
        self.assertEqual(["B", "A"], [e["waits_for"] for e in r["witness"]])

    def test_gate(self):
        self.check_status("UNSAT", candidate(["A", "B", "A"],
                          [evidence("A", "G")], [evidence("B", "G")]))

    def test_alternative_evidence(self):
        r = self.check_status("SAT", candidate(["A", "B", "A"],
                              [evidence("A", "G"), evidence("A")],
                              [evidence("B", "G")]))
        self.assertEqual(1, r["witness"][0]["evidence_index"])

    def test_three_participants(self):
        self.check_status("SAT", candidate(["A", "B", "C", "A"],
                          [evidence("A")], [evidence("B")], [evidence("C")]))
        self.check_status("UNSAT", candidate(["A", "B", "C", "A"],
                          [evidence("A", "C")], [evidence("B")], [evidence("C")]))

    def test_nonrecursive_self(self):
        self.check_status("SAT", candidate(["A", "A"], [evidence("A")]))

    def test_invalid_evidence(self):
        with self.assertRaises(ValueError):
            encode(candidate(["A", "B", "A"], [evidence("B")], [evidence("B")]), 5000)

    def test_missing_solver(self):
        r = verify(candidate(["A", "A"], [evidence("A")]), "/no-such-z3", 5000)
        self.assertEqual("UNKNOWN", r["status"])

    def test_replayable_formula(self):
        model = {"schema_version": 1, "limitations": ["opaque calls"],
                 "candidates": [candidate(["A", "A"], [evidence("A")])]}
        with tempfile.TemporaryDirectory() as tmp:
            report = run(model, Z3, 5000, pathlib.Path(tmp))
            self.assertEqual({"SAT": 1, "UNSAT": 0, "UNKNOWN": 0}, report["summary"])
            self.assertFalse(report["deadlock_freedom_proven"])
            self.assertIn("(check-sat)", (pathlib.Path(tmp) / "cycle-0000.smt2").read_text())


if __name__ == "__main__":
    unittest.main()
