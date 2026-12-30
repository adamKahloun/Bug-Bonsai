"""Tests for safe shared runner, Typer CLI, and FastMCP server tool."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from typer.testing import CliRunner

from bug_bonsai.cli import app
from bug_bonsai.runner import extract_signature, extract_signature_spec, shrink_file
from bug_bonsai.server import prune_repro


def _py_cmd(code: str) -> str:
    return subprocess.list2cmdline([sys.executable, "-c", code])


def test_extract_signature_prefers_error_line() -> None:
    tb = (
        "Traceback (most recent call last):\n"
        '  File "app.py", line 12, in main\n'
        "    calc(-0.02)\n"
        "ValueError: negative tax rate\n"
    )
    assert extract_signature(tb) == "ValueError: negative tax rate"
    assert extract_signature("   \n\n  ") is None
    assert extract_signature("plain final line") == "plain final line"


def test_shrink_file_auto_signature_and_never_modifies_input(tmp_path: Path) -> None:
    payload = {
        "meta": {"id": "abc", "region": "us"},
        "orders": [{"id": 1, "tax": 0.05}, {"id": 2, "tax": -0.02, "note": "bad"}],
    }
    raw = json.dumps(payload, indent=2)
    input_file = tmp_path / "webhook.json"
    input_file.write_text(raw, encoding="utf-8")

    cmd = _py_cmd(
        "import json, sys; p = json.load(sys.stdin); "
        "bad = any(o.get('tax', 0) < 0 for o in p.get('orders', [])); "
        "sys.stderr.write('ValueError: negative tax rate\\n') if bad else None; "
        "sys.exit(1 if bad else 0)"
    )

    result, payload_dict = shrink_file(input_file, cmd)

    assert result is not None
    assert payload_dict["status"] == "ok"
    assert payload_dict["strategy"] == "hdd_json"
    assert payload_dict["matched_error"] == "ValueError: negative tax rate"
    assert json.loads(payload_dict["minimized_input"]) == {"orders": [{"tax": -0.02}]}
    assert payload_dict["metadata"]["auto_signature"] is True
    # Original file must remain byte-for-byte unchanged, and no extra files in tmp_path.
    assert input_file.read_text(encoding="utf-8") == raw
    assert list(tmp_path.iterdir()) == [input_file]


def test_shrink_file_falls_back_on_invalid_json(tmp_path: Path) -> None:
    input_file = tmp_path / "broken.json"
    input_file.write_text("line 1\nTRIGGER_BOOM\nline 3\nline 4\n", encoding="utf-8")

    cmd = _py_cmd("import sys; d = sys.stdin.read(); sys.exit(1 if 'TRIGGER_BOOM' in d else 0)")
    result, payload_dict = shrink_file(input_file, cmd)

    assert result is not None
    assert payload_dict["strategy"] == "probdd"
    assert payload_dict["mode"] == "lines"
    assert "fallback_reason" in payload_dict["metadata"]
    assert payload_dict["minimized_input"].strip() == "TRIGGER_BOOM"


def test_shrink_file_progressive_fallback_spills_to_os_temp_not_user_dir(tmp_path: Path) -> None:
    input_file = tmp_path / "big.txt"
    content = "TRIGGER " + ("x" * 200) + "\n"
    input_file.write_text(content, encoding="utf-8")

    cmd = _py_cmd(
        "import sys; d = sys.stdin.read(); "
        "sys.stderr.write('RuntimeError: big boom\\n') if 'TRIGGER' in d else None; "
        "sys.exit(1 if 'TRIGGER' in d else 0)"
    )

    _, payload_dict = shrink_file(input_file, cmd, max_return_chars=50)
    meta = payload_dict["metadata"]

    assert meta.get("minimized_truncated") is True
    min_path = Path(meta["minimized_path"])
    try:
        assert min_path.exists()
        assert Path(tempfile.gettempdir()).resolve() in min_path.resolve().parents
        assert list(tmp_path.iterdir()) == [input_file]
    finally:
        min_path.unlink(missing_ok=True)


def test_shrink_file_stopped_early_includes_error_output(tmp_path: Path) -> None:
    input_file = tmp_path / "many.txt"
    lines = [f"noise-{i}" for i in range(40)] + ["TRIGGER"]
    input_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cmd = _py_cmd(
        "import sys; d = sys.stdin.read(); "
        "sys.stderr.write('RuntimeError: stopped early boom\\n') if 'TRIGGER' in d else None; "
        "sys.exit(1 if 'TRIGGER' in d else 0)"
    )

    result, payload_dict = shrink_file(input_file, cmd, max_runs=2)

    assert result is not None
    assert payload_dict["status"] == "stopped_early"
    assert payload_dict["stopped_early"] is True
    assert "stopped early boom" in payload_dict["metadata"]["error_output"]


def test_shrink_file_handles_non_failing_and_missing_inputs(tmp_path: Path) -> None:
    ok_file = tmp_path / "ok.txt"
    ok_file.write_text("hello\n", encoding="utf-8")

    res, payload_dict = shrink_file(ok_file, _py_cmd("import sys; sys.exit(0)"))
    assert res is None
    assert payload_dict["status"] == "no_failure"

    res2, payload_dict2 = shrink_file(tmp_path / "missing.txt", _py_cmd("import sys; sys.exit(1)"))
    assert res2 is None
    assert payload_dict2["status"] == "file_not_found"

    res3, payload_dict3 = shrink_file(ok_file, "   ")
    assert res3 is None
    assert payload_dict3["status"] == "invalid_command"


def test_cli_json_and_refuses_in_place_overwrite(tmp_path: Path) -> None:
    input_file = tmp_path / "log.txt"
    input_file.write_text("info 1\nERROR: boom\ninfo 2\n", encoding="utf-8")
    cmd = _py_cmd("import sys; d = sys.stdin.read(); sys.exit(1 if 'ERROR: boom' in d else 0)")

    runner = CliRunner()
    res = runner.invoke(app, [str(input_file), cmd, "--json"])
    assert res.exit_code == 0
    data = json.loads(res.stdout)
    assert data["status"] == "ok"
    assert data["minimized_input"].strip() == "ERROR: boom"

    overwrite_attempt = runner.invoke(app, [str(input_file), cmd, "--output", str(input_file)])
    assert overwrite_attempt.exit_code == 2
    assert input_file.read_text(encoding="utf-8") == "info 1\nERROR: boom\ninfo 2\n"


def test_extract_signature_spec_pins_deepest_python_frame() -> None:
    tb = (
        "Traceback (most recent call last):\n"
        '  File "app.py", line 42, in main\n'
        "    average_item_price(subtotal, 0)\n"
        '  File "app.py", line 18, in average_item_price\n'
        "    return total_price / item_count\n"
        "ZeroDivisionError: division by zero\n"
    )
    pattern, use_regex, frame = extract_signature_spec(tb)

    assert use_regex is True
    assert frame == "average_item_price"
    assert pattern is not None
    compiled = re.compile(pattern, re.MULTILINE | re.DOTALL)

    # Still matches even if line number shifts after shrinking.
    shifted = (
        "Traceback (most recent call last):\n"
        '  File "tmp.py", line 2, in average_item_price\n'
        "    return a / b\n"
        "ZeroDivisionError: division by zero\n"
    )
    assert compiled.search(shifted) is not None

    # Must NOT match the same error coming from a different function.
    wrong_frame = (
        "Traceback (most recent call last):\n"
        '  File "tmp.py", line 2, in other_func\n'
        "    return 1 / 0\n"
        "ZeroDivisionError: division by zero\n"
    )
    assert compiled.search(wrong_frame) is None


def test_extract_signature_spec_handles_module_frame() -> None:
    tb = (
        "Traceback (most recent call last):\n"
        '  File "script.py", line 5, in <module>\n'
        "    1 / 0\n"
        "ZeroDivisionError: division by zero\n"
    )
    pattern, use_regex, frame = extract_signature_spec(tb)

    assert use_regex is True
    assert frame == "<module>"
    assert pattern is not None
    assert re.search(pattern, tb, re.MULTILINE | re.DOTALL) is not None


def test_shrink_file_python_adds_frame_pin_and_code_warning(tmp_path: Path) -> None:
    script = tmp_path / "drift_guard.py"
    script.write_text(
        "def helper():\n"
        "    return 1\n\n"
        "def real_bug():\n"
        "    raise ValueError('bad input')\n\n"
        "helper()\n"
        "real_bug()\n",
        encoding="utf-8",
    )
    cmd = f"{subprocess.list2cmdline([sys.executable])} {{input}}"

    result, payload = shrink_file(script, cmd)

    assert result is not None
    assert payload["strategy"] == "python_ast"
    meta = payload["metadata"]
    assert meta["signature_frame"] == "real_bug"
    assert meta["signature_exception"] == "ValueError: bad input"
    assert "code_file_warning" in meta
    assert "real_bug" in payload["minimized_input"]
    assert "helper" not in payload["minimized_input"]


def test_mcp_prune_repro_tool_returns_compact_dict(tmp_path: Path) -> None:
    input_file = tmp_path / "sample.txt"
    input_file.write_text("ok 1\nok 2\nFATAL: crash\nok 3\n", encoding="utf-8")
    cmd = _py_cmd(
        "import sys; d = sys.stdin.read(); "
        "sys.stderr.write('FATAL: crash\\n') if 'FATAL: crash' in d else None; "
        "sys.exit(1 if 'FATAL: crash' in d else 0)"
    )

    payload = prune_repro(input_path=str(input_file), command=cmd)

    assert payload["status"] == "ok"
    assert payload["matched_error"] == "FATAL: crash"
    assert payload["minimized_input"].strip() == "FATAL: crash"
    assert "original_input" not in payload


def test_cli_mcp_flag_invokes_server_main(monkeypatch) -> None:
    import bug_bonsai.server as server_mod

    called = False

    def _fake_main() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(server_mod, "main", _fake_main)
    runner = CliRunner()
    res = runner.invoke(app, ["--mcp"])

    assert res.exit_code == 0
    assert called is True
