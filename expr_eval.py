#!/usr/bin/env python3
"""expr_eval - a small arithmetic expression evaluator.

Pipeline: tokenizer -> shunting-yard (to RPN) -> RPN evaluation.

No `eval` and no `ast` are used internally. Everything is done by hand.
Python's own semantics are matched deliberately (see README).
"""

from __future__ import annotations

import sys

__all__ = ["evaluate", "ExprError"]


class ExprError(Exception):
    """Raised for any malformed expression or evaluation error."""


# --------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------

# Multi-character operators must be tried before their single-char prefixes.
_TWO_CHAR_OPS = ("**", "//")
_ONE_CHAR_OPS = ("+", "-", "*", "/", "%")


class _Tok:
    NUM = "NUM"
    OP = "OP"
    LPAREN = "LPAREN"
    RPAREN = "RPAREN"

    def __init__(self, kind: str, value):
        self.kind = kind
        self.value = value

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"Tok({self.kind}, {self.value!r})"


def _tokenize(expr: str):
    tokens = []
    i = 0
    n = len(expr)
    while i < n:
        c = expr[i]

        # whitespace
        if c.isspace():
            i += 1
            continue

        # parentheses
        if c == "(":
            tokens.append(_Tok(_Tok.LPAREN, c))
            i += 1
            continue
        if c == ")":
            tokens.append(_Tok(_Tok.RPAREN, c))
            i += 1
            continue

        # numbers: integer, float, scientific notation
        if c.isdigit() or (c == "." and i + 1 < n and expr[i + 1].isdigit()):
            j, value = _read_number(expr, i)
            tokens.append(_Tok(_Tok.NUM, value))
            i = j
            continue

        # two-char operators
        if expr[i : i + 2] in _TWO_CHAR_OPS:
            tokens.append(_Tok(_Tok.OP, expr[i : i + 2]))
            i += 2
            continue

        # one-char operators
        if c in _ONE_CHAR_OPS:
            tokens.append(_Tok(_Tok.OP, c))
            i += 1
            continue

        raise ExprError(f"Ungueltiges Zeichen {c!r} an Position {i}")

    return tokens


def _read_number(expr: str, i: int):
    """Read a numeric literal starting at index i.

    Returns (next_index, python_number). Produces an int when the literal is a
    plain integer, otherwise a float. Supports forms like 12, 3.14, .5, 1e3,
    2.5E-4.
    """
    n = len(expr)
    start = i
    has_dot = False
    has_exp = False

    while i < n:
        c = expr[i]
        if c.isdigit():
            i += 1
        elif c == "." and not has_dot and not has_exp:
            has_dot = True
            i += 1
        elif c in "eE" and not has_exp:
            # exponent marker; must be followed by digits (optionally signed)
            has_exp = True
            i += 1
            if i < n and expr[i] in "+-":
                i += 1
            if i >= n or not expr[i].isdigit():
                raise ExprError(f"Ungueltige Zahl an Position {start}")
        else:
            break

    literal = expr[start:i]
    if has_dot or has_exp:
        return i, float(literal)
    return i, int(literal)


# --------------------------------------------------------------------------
# Shunting-yard: infix tokens -> RPN (Reverse Polish Notation)
# --------------------------------------------------------------------------

# For binary operators: (precedence, right_associative)
_BINARY = {
    "+": (1, False),
    "-": (1, False),
    "*": (2, False),
    "/": (2, False),
    "//": (2, False),
    "%": (2, False),
    "**": (4, True),
}

# Unary +/- sit between multiplication (2) and exponentiation (4).
# This makes `-2**2 == -4` (** binds tighter) while `-2*2 == -4` works too.
_UNARY_PREC = 3

# Internal marker tokens for unary operators in the output/op stack.
_U_MINUS = "u-"
_U_PLUS = "u+"


def _to_rpn(tokens):
    output = []
    ops = []  # operator stack; entries are operator strings or "("

    # Track whether the next token is in a position where a value/unary op is
    # expected (start of expression, after "(" or after a binary operator) or
    # whether a binary operator is expected (after a value or ")").
    expect_value = True

    for tok in tokens:
        if tok.kind == _Tok.NUM:
            if not expect_value:
                raise ExprError("Fehlender Operator vor einer Zahl")
            output.append(("num", tok.value))
            expect_value = False

        elif tok.kind == _Tok.LPAREN:
            if not expect_value:
                raise ExprError("Fehlender Operator vor '('")
            ops.append("(")
            expect_value = True

        elif tok.kind == _Tok.RPAREN:
            if expect_value:
                raise ExprError("Fehlender Operand vor ')'")
            while ops and ops[-1] != "(":
                output.append(("op", ops.pop()))
            if not ops:
                raise ExprError("Unausgeglichene Klammern: zu viele ')'")
            ops.pop()  # discard "("
            expect_value = False

        elif tok.kind == _Tok.OP:
            op = tok.value
            if expect_value:
                # Must be a unary + or -; anything else is a missing operand.
                if op == "-":
                    uop = _U_MINUS
                elif op == "+":
                    uop = _U_PLUS
                else:
                    raise ExprError(f"Fehlender Operand vor '{op}'")
                # Unary +/- are right-associative and lower precedence than **.
                # They never pop the operator stack when pushed: stacked unary
                # ops (--3) are right-associative, and a pending ** must remain
                # so it can bind its exponent. So we simply push and keep
                # expecting a value.
                ops.append(uop)
            else:
                prec, right_assoc = _BINARY[op]
                while ops and ops[-1] != "(":
                    top = ops[-1]
                    if top in (_U_MINUS, _U_PLUS):
                        top_prec = _UNARY_PREC
                        top_right = True
                    else:
                        top_prec, top_right = _BINARY[top]
                    if top_prec > prec or (top_prec == prec and not right_assoc):
                        output.append(("op", ops.pop()))
                    else:
                        break
                ops.append(op)
                expect_value = True
        else:  # pragma: no cover - defensive
            raise ExprError("Unbekannter Token")

    if expect_value:
        raise ExprError("Unerwartetes Ende des Ausdrucks: Operand fehlt")

    while ops:
        top = ops.pop()
        if top == "(":
            raise ExprError("Unausgeglichene Klammern: '(' nicht geschlossen")
        output.append(("op", top))

    return output


# --------------------------------------------------------------------------
# RPN evaluation
# --------------------------------------------------------------------------

def _apply_binary(op, a, b):
    try:
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return a / b
        if op == "//":
            return a // b
        if op == "%":
            return a % b
        if op == "**":
            result = a ** b
            if isinstance(result, complex):
                raise ExprError("Komplexes Ergebnis bei Potenzierung")
            return result
    except ZeroDivisionError as exc:
        raise ExprError("Division durch Null") from exc
    raise ExprError(f"Unbekannter Operator '{op}'")  # pragma: no cover


def _eval_rpn(rpn):
    stack = []
    for kind, val in rpn:
        if kind == "num":
            stack.append(val)
        elif val == _U_MINUS:
            if not stack:
                raise ExprError("Fehlender Operand fuer unaeres '-'")
            stack.append(-stack.pop())
        elif val == _U_PLUS:
            if not stack:
                raise ExprError("Fehlender Operand fuer unaeres '+'")
            stack.append(+stack.pop())
        else:
            if len(stack) < 2:
                raise ExprError(f"Fehlender Operand fuer '{val}'")
            b = stack.pop()
            a = stack.pop()
            stack.append(_apply_binary(val, a, b))

    if len(stack) != 1:
        raise ExprError("Ungueltiger Ausdruck: zu viele Operanden")
    return stack[0]


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def evaluate(expr: str):
    """Evaluate an arithmetic expression and return an int or float.

    Raises ExprError on any malformed input or division by zero.
    """
    if not isinstance(expr, str):
        raise ExprError("Ausdruck muss ein String sein")
    tokens = _tokenize(expr)
    if not tokens:
        raise ExprError("Leerer Ausdruck")
    rpn = _to_rpn(tokens)
    return _eval_rpn(rpn)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print('Verwendung: python expr_eval.py "2 + 3 * (4 - 1) ** 2"', file=sys.stderr)
        return 2
    expr = " ".join(argv)
    try:
        result = evaluate(expr)
    except ExprError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
