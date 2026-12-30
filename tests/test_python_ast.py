"""Unit tests for AST/block-level Python shrinking."""

from __future__ import annotations

import ast
import textwrap

import pytest

from bug_bonsai.algorithms.python_ast import shrink_python_ast
from bug_bonsai.models import Outcome


def test_python_ast_removes_unused_functions_and_imports() -> None:
    source = textwrap.dedent(
        """\
        import os
        import math
        import json

        CONSTANT = 42

        def unused_helper(x):
            y = x + 1
            return y * 2

        class UnusedConfig:
            debug = True

        def buggy():
            return 1 / 0

        buggy()
        """
    )

    def test(code: str) -> Outcome:
        try:
            exec(compile(code, "<test>", "exec"), {})
        except ZeroDivisionError:
            return Outcome.FAIL
        except Exception:
            return Outcome.UNRESOLVED
        return Outcome.PASS

    minimized = shrink_python_ast(source, test)
    tree = ast.parse(minimized)

    assert "unused_helper" not in minimized
    assert "UnusedConfig" not in minimized
    assert "import os" not in minimized
    assert "import math" not in minimized
    assert "import json" not in minimized
    assert "CONSTANT" not in minimized
    assert test(minimized) == Outcome.FAIL
    assert len(tree.body) <= 2


def test_python_ast_shrinks_statements_inside_function_body() -> None:
    source = textwrap.dedent(
        """\
        def run():
            a = 1
            b = 2
            c = 3
            d = 4
            bad = 10 / 0
            e = 5
            return bad

        run()
        """
    )

    def test(code: str) -> Outcome:
        try:
            exec(compile(code, "<test>", "exec"), {})
        except ZeroDivisionError:
            return Outcome.FAIL
        except Exception:
            return Outcome.UNRESOLVED
        return Outcome.PASS

    minimized = shrink_python_ast(source, test)

    assert "a = 1" not in minimized
    assert "b = 2" not in minimized
    assert "c = 3" not in minimized
    assert "d = 4" not in minimized
    assert "e = 5" not in minimized
    assert "10 / 0" in minimized
    assert test(minimized) == Outcome.FAIL


def test_python_ast_preserves_interacting_statements() -> None:
    source = textwrap.dedent(
        """\
        noise_1 = 'hello'
        x = 0
        noise_2 = 'world'
        if x == 0:
            raise ValueError('boom')
        noise_3 = 'bye'
        """
    )

    def test(code: str) -> Outcome:
        try:
            exec(compile(code, "<test>", "exec"), {})
        except ValueError as exc:
            return Outcome.FAIL if "boom" in str(exc) else Outcome.UNRESOLVED
        except Exception:
            return Outcome.UNRESOLVED
        return Outcome.PASS

    minimized = shrink_python_ast(source, test)

    assert "noise_1" not in minimized
    assert "noise_2" not in minimized
    assert "noise_3" not in minimized
    assert "x = 0" in minimized
    assert "boom" in minimized
    assert test(minimized) == Outcome.FAIL


def test_python_ast_raises_on_syntax_error() -> None:
    with pytest.raises(ValueError, match="not valid Python"):
        shrink_python_ast("def broken(:\n", lambda _: Outcome.FAIL)


@pytest.mark.parametrize("outcome", [Outcome.PASS, Outcome.UNRESOLVED])
def test_python_ast_raises_when_initial_source_does_not_fail(outcome: Outcome) -> None:
    with pytest.raises(ValueError, match="does not reproduce"):
        shrink_python_ast("x = 1\n", lambda _: outcome)


def test_python_ast_always_produces_valid_python() -> None:
    source = textwrap.dedent(
        """\
        try:
            a = 1
            b = 2
            raise KeyError('missing')
        except ValueError:
            pass
        except KeyError:
            raise RuntimeError('repro')
        """
    )

    def test(code: str) -> Outcome:
        try:
            exec(compile(code, "<test>", "exec"), {})
        except RuntimeError as exc:
            return Outcome.FAIL if "repro" in str(exc) else Outcome.UNRESOLVED
        except Exception:
            return Outcome.UNRESOLVED
        return Outcome.PASS

    minimized = shrink_python_ast(source, test)
    ast.parse(minimized)
    assert "a = 1" not in minimized
    assert "b = 2" not in minimized
    assert test(minimized) == Outcome.FAIL
