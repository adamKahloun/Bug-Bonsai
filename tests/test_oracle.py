"""Unit tests for subprocess oracle execution, timeouts, signatures, and SHA-256 caching."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from bug_bonsai.models import Outcome
from bug_bonsai.oracle import Oracle


def _py_cmd(code: str) -> str:
    return subprocess.list2cmdline([sys.executable, "-c", code])


def test_oracle_returns_fail_on_nonzero_exit_without_signature() -> None:
    cmd = _py_cmd("import sys; data = sys.stdin.read(); sys.exit(1 if 'BOOM' in data else 0)")
    oracle = Oracle(cmd)

    assert oracle.test("hello BOOM world") == Outcome.FAIL


def test_oracle_returns_pass_on_zero_exit() -> None:
    cmd = _py_cmd("import sys; data = sys.stdin.read(); sys.exit(1 if 'BOOM' in data else 0)")
    oracle = Oracle(cmd)

    assert oracle.test("all good") == Outcome.PASS


def test_oracle_matches_signature_in_stderr() -> None:
    code = (
        "import sys; data = sys.stdin.read(); "
        "sys.stderr.write('ValueError: negative tax rate\\n') if 'neg' in data else None; "
        "sys.exit(1 if 'neg' in data else 0)"
    )
    oracle = Oracle(_py_cmd(code), signature="negative tax rate")

    assert oracle.test("neg") == Outcome.FAIL
    assert oracle.test("ok") == Outcome.PASS


def test_oracle_matches_signature_in_stdout() -> None:
    code = (
        "import sys; data = sys.stdin.read(); "
        "print('FATAL: index out of range') if 'bad' in data else None; "
        "sys.exit(1 if 'bad' in data else 0)"
    )
    oracle = Oracle(_py_cmd(code), signature="FATAL: index out of range")

    assert oracle.test("bad") == Outcome.FAIL


def test_oracle_returns_unresolved_when_failure_signature_differs() -> None:
    code = (
        "import sys; data = sys.stdin.read(); "
        "sys.stderr.write('KeyError: missing id\\n'); "
        "sys.exit(1)"
    )
    oracle = Oracle(_py_cmd(code), signature="ValueError: negative tax rate")

    assert oracle.test("anything") == Outcome.UNRESOLVED


def test_oracle_returns_unresolved_on_timeout() -> None:
    cmd = _py_cmd("import time; time.sleep(5)")
    oracle = Oracle(cmd, timeout=0.2)

    assert oracle.test("slow") == Outcome.UNRESOLVED


def test_oracle_caches_identical_inputs_with_sha256(tmp_path: Path) -> None:
    counter_file = tmp_path / "runs.txt"
    counter_literal = repr(str(counter_file))
    code = (
        f"import pathlib, sys; p = pathlib.Path({counter_literal}); "
        "p.write_text(p.read_text() + 'x' if p.exists() else 'x'); "
        "data = sys.stdin.read(); "
        "sys.exit(1 if 'fail' in data else 0)"
    )
    oracle = Oracle(_py_cmd(code))

    assert oracle.test("fail payload") == Outcome.FAIL
    assert oracle.test("fail payload") == Outcome.FAIL
    assert len(counter_file.read_text()) == 1

    assert oracle.test("other payload") == Outcome.PASS
    assert len(counter_file.read_text()) == 2


def test_oracle_supports_input_file_placeholder() -> None:
    code = (
        "import pathlib, sys; "
        "text = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'); "
        "sys.exit(1 if 'TRIGGER' in text else 0)"
    )
    cmd = f"{_py_cmd(code)} {{input}}"
    oracle = Oracle(cmd)

    assert oracle.test("payload with TRIGGER") == Outcome.FAIL
    assert oracle.test("clean payload") == Outcome.PASS
