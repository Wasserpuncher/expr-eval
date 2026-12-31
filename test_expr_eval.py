#!/usr/bin/env python3
"""Hermetic tests for expr_eval.

The fuzz test uses Python's own `eval` ONLY as a reference oracle to check that
our hand-written evaluator agrees with Python's semantics. `eval` is never used
inside expr_eval itself.
"""

import math
import random
import unittest

from expr_eval import ExprError, evaluate


# --------------------------------------------------------------------------
# Random valid-expression generator
# --------------------------------------------------------------------------

_BINARY_OPS = ["+", "-", "*", "/", "//", "%", "**"]


class _ExprGen:
    """Builds a random arithmetic expression tree and renders it to a string.

    Constraints keep the generated expressions valid and well-behaved:
      * `**` exponents are restricted to small non-negative integers (0..4)
        with small bases, avoiding overflow / absurd magnitudes.
      * `/`, `//`, `%` never get a literal-zero right operand at generation
        time; a runtime zero divisor is still handled identically in both
        paths (see the test) so nothing is swept under the rug.
    """

    def __init__(self, rng):
        self.rng = rng

    def number(self):
        r = self.rng.random()
        if r < 0.6:
            return str(self.rng.randint(1, 20))
        elif r < 0.85:
            # a float literal
            return f"{self.rng.uniform(0.1, 20):.3f}"
        else:
            # scientific / dotted forms
            return self.rng.choice([".5", "1e1", "2.5e0", "1e0", ".25"])

    def expr(self, depth):
        if depth <= 0 or self.rng.random() < 0.35:
            atom = self.number()
            # occasionally wrap in a unary chain
            k = self.rng.choice([0, 0, 0, 1, 1, 2])
            for _ in range(k):
                atom = self.rng.choice(["-", "+"]) + atom
            return atom

        op = self.rng.choice(_BINARY_OPS)

        if op == "**":
            base = self._small_base(depth)
            exp = str(self.rng.randint(0, 4))
            return f"({base} ** {exp})"

        left = self.expr(depth - 1)
        right = self.expr(depth - 1)
        if op in ("/", "//", "%"):
            right = self._nonzero(depth)
        return f"({left} {op} {right})"

    def _small_base(self, depth):
        """A small-magnitude base for `**` to avoid overflow."""
        if self.rng.random() < 0.7:
            return str(self.rng.randint(1, 6))
        return f"({self.rng.choice(['-', ''])}{self.rng.randint(1, 5)})"

    def _nonzero(self, depth):
        """A subexpression guaranteed non-zero at generation time."""
        # Use a plain non-zero literal to keep divisors safe and simple.
        val = self.rng.randint(1, 20)
        if self.rng.random() < 0.3:
            val = -val
        return f"({val})"


# --------------------------------------------------------------------------
# Fuzz test against Python's eval oracle
# --------------------------------------------------------------------------

class TestFuzzAgainstPython(unittest.TestCase):
    def test_fuzz_matches_python(self):
        rng = random.Random(20260722)
        gen = _ExprGen(rng)
        count = 5000
        checked = 0
        for _ in range(count):
            s = gen.expr(depth=rng.randint(1, 5))

            # Reference oracle: Python's own evaluation (test-only).
            try:
                expected = eval(s, {"__builtins__": {}}, {})  # noqa: S307
                oracle_err = None
            except ZeroDivisionError:
                oracle_err = ZeroDivisionError
            except Exception as exc:  # pragma: no cover - generator shouldn't
                self.fail(f"Generator produced expr Python rejects: {s!r} ({exc})")

            if oracle_err is ZeroDivisionError:
                # Both paths must reject division by zero identically.
                with self.assertRaises(ExprError, msg=f"expr={s!r}"):
                    evaluate(s)
                checked += 1
                continue

            got = evaluate(s)

            if isinstance(expected, int) and isinstance(got, int):
                self.assertEqual(got, expected, msg=f"expr={s!r}")
            else:
                self.assertTrue(
                    math.isclose(got, expected, rel_tol=1e-9, abs_tol=1e-12),
                    msg=f"expr={s!r} got={got!r} expected={expected!r}",
                )
            checked += 1

        self.assertEqual(checked, count)


# --------------------------------------------------------------------------
# Targeted semantics
# --------------------------------------------------------------------------

class TestSemantics(unittest.TestCase):
    def test_unary_minus_vs_power(self):
        self.assertEqual(evaluate("-2**2"), -4)

    def test_power_right_associative(self):
        self.assertEqual(evaluate("2**3**2"), 512)

    def test_powers_stay_real(self):
        with self.assertRaises(ExprError):
            evaluate("(-1)**0.5")
        self.assertEqual(evaluate("(-2)**3"), -8)
        self.assertEqual(evaluate("4**0.5"), 2)

    def test_power_negative_exponent(self):
        self.assertAlmostEqual(evaluate("2**-2"), 0.25)

    def test_floor_division(self):
        self.assertEqual(evaluate("7//2"), 3)

    def test_floor_division_negative(self):
        self.assertEqual(evaluate("-7//2"), -4)

    def test_modulo_python_semantics(self):
        self.assertEqual(evaluate("7 % -3"), -2)
        self.assertEqual(evaluate("-7 % 3"), 2)

    def test_nested_parens(self):
        self.assertEqual(evaluate("2 + 3 * (4 - 1) ** 2"), 29)
        self.assertEqual(evaluate("((1 + 2) * (3 + 4))"), 21)

    def test_unary_chains(self):
        self.assertEqual(evaluate("--3"), 3)
        self.assertEqual(evaluate("-(-3)"), 3)
        self.assertEqual(evaluate("---3"), -3)
        self.assertEqual(evaluate("+-+3"), -3)

    def test_precedence_and_assoc(self):
        self.assertEqual(evaluate("2 + 3 * 4"), 14)
        self.assertEqual(evaluate("10 - 2 - 3"), 5)  # left assoc
        self.assertEqual(evaluate("2 * -3"), -6)
        self.assertEqual(evaluate("100 / 10 / 2"), 5.0)

    def test_float_literals(self):
        self.assertAlmostEqual(evaluate(".5 + 1e3"), 1000.5)
        self.assertAlmostEqual(evaluate("2.5E-1"), 0.25)

    def test_matches_python_spot(self):
        for s in ["3+4*2", "-2**2", "2**3**2", "7//2", "-7//2",
                  "7 % -3", "(1+2)*3", "2*-3", "10/4", "5%3"]:
            self.assertEqual(evaluate(s), eval(s), msg=s)  # noqa: S307


# --------------------------------------------------------------------------
# Error handling
# --------------------------------------------------------------------------

class TestErrors(unittest.TestCase):
    def test_trailing_operator(self):
        with self.assertRaises(ExprError):
            evaluate("2 +")

    def test_unbalanced_open(self):
        with self.assertRaises(ExprError):
            evaluate("(1+2")

    def test_unbalanced_close(self):
        with self.assertRaises(ExprError):
            evaluate("1+2)")

    def test_division_by_zero(self):
        with self.assertRaises(ExprError):
            evaluate("1/0")
        with self.assertRaises(ExprError):
            evaluate("5 % 0")
        with self.assertRaises(ExprError):
            evaluate("5 // 0")

    def test_trailing_power(self):
        with self.assertRaises(ExprError):
            evaluate("2 ** ")

    def test_invalid_char(self):
        with self.assertRaises(ExprError):
            evaluate("@")
        with self.assertRaises(ExprError):
            evaluate("2 & 3")

    def test_empty(self):
        with self.assertRaises(ExprError):
            evaluate("")
        with self.assertRaises(ExprError):
            evaluate("   ")

    def test_missing_operand_between(self):
        with self.assertRaises(ExprError):
            evaluate("2 3")
        with self.assertRaises(ExprError):
            evaluate("(1+2)(3)")

    def test_lone_operator(self):
        with self.assertRaises(ExprError):
            evaluate("*")

    def test_non_string(self):
        with self.assertRaises(ExprError):
            evaluate(123)


if __name__ == "__main__":
    unittest.main()
