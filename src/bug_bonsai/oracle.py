"""Oracle execution: subprocess runner, timeout guard, signature matcher, and SHA-256 cache."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from bug_bonsai.models import Outcome


class MaxRunsExceeded(Exception):
    """Raised when an oracle reaches its configured max_runs limit."""


def _quote_path(path: str) -> str:
    """Quote a filesystem path for the active platform shell."""
    if os.name == "nt":
        return subprocess.list2cmdline([path])
    return shlex.quote(path)


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a timed-out subprocess and any child processes it spawned."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=1.0)
    except (subprocess.TimeoutExpired, OSError):
        pass


class Oracle:
    """Evaluates candidate inputs against a failing command and signature.

    Candidates are passed via ``stdin`` by default. If ``command`` contains the
    ``{input}`` placeholder, the candidate is written to a temporary file and the
    placeholder is replaced with the quoted path to that file.
    """

    def __init__(
        self,
        command: str,
        *,
        signature: str | None = None,
        use_regex: bool = False,
        timeout: float = 10.0,
        max_runs: int | None = 200,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        file_suffix: str = ".txt",
    ) -> None:
        self.command = command
        self.signature = signature
        self.use_regex = use_regex
        self.timeout = timeout
        self.max_runs = max_runs
        self.cwd = str(cwd) if cwd is not None else None
        self.env = env
        self.file_suffix = file_suffix

        self._pattern = (
            re.compile(signature, re.MULTILINE | re.DOTALL)
            if (use_regex and signature is not None)
            else None
        )

        self.test_runs: int = 0
        self.cache_hits: int = 0
        self.unresolved_runs: int = 0
        self.last_output: str = ""
        self._cache: dict[str, Outcome] = {}

    def _hash(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()

    def _matches_signature(self, output: str) -> bool:
        if self.signature is None:
            return True
        if self._pattern is not None:
            return bool(self._pattern.search(output))
        return self.signature in output

    def _execute(self, cmd: str, stdin_data: str | None) -> tuple[int, str] | None:
        """Run ``cmd`` and return ``(returncode, combined_output)``, or ``None`` on timeout/error."""
        popen_kwargs: dict[str, object] = {
            "shell": True,
            "stdin": subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "cwd": self.cwd,
            "env": self.env,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
        except OSError:
            return None

        try:
            stdout, stderr = proc.communicate(input=stdin_data, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            _terminate_process_tree(proc)
            return None

        combined = "\n".join(part for part in (stdout, stderr) if part)
        return proc.returncode, combined

    def test(self, content: str) -> Outcome:
        """Run the oracle on ``content`` and return its ``Outcome``."""
        digest = self._hash(content)
        cached = self._cache.get(digest)
        if cached is not None:
            self.cache_hits += 1
            return cached

        if self.max_runs is not None and self.test_runs >= self.max_runs:
            raise MaxRunsExceeded(f"Reached max_runs limit ({self.max_runs}).")

        self.test_runs += 1
        tmp_path: str | None = None

        try:
            if "{input}" in self.command:
                fd, tmp_path = tempfile.mkstemp(suffix=self.file_suffix)
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                    tmp_file.write(content)
                cmd = self.command.replace("{input}", _quote_path(tmp_path))
                result = self._execute(cmd, stdin_data=None)
            else:
                result = self._execute(self.command, stdin_data=content)
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        if result is None:
            self.last_output = ""
            outcome = Outcome.UNRESOLVED
        else:
            returncode, combined = result
            self.last_output = combined
            if returncode == 0:
                outcome = Outcome.PASS
            elif self._matches_signature(combined):
                outcome = Outcome.FAIL
            else:
                outcome = Outcome.UNRESOLVED

        if outcome is Outcome.UNRESOLVED:
            self.unresolved_runs += 1

        self._cache[digest] = outcome
        return outcome

    def __call__(self, content: str) -> Outcome:
        return self.test(content)

    def reset_stats(self) -> None:
        self._cache.clear()
        self.test_runs = 0
        self.cache_hits = 0
        self.unresolved_runs = 0
        self.last_output = ""


class CallableOracle:
    """In-memory oracle wrapper for unit tests and toy predicates."""

    def __init__(
        self,
        predicate: Callable[[str], Outcome],
        *,
        max_runs: int | None = 10_000,
    ) -> None:
        self._predicate = predicate
        self.max_runs = max_runs
        self.test_runs: int = 0
        self.cache_hits: int = 0
        self.unresolved_runs: int = 0
        self._cache: dict[str, Outcome] = {}

    def test(self, content: str) -> Outcome:
        digest = hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()
        cached = self._cache.get(digest)
        if cached is not None:
            self.cache_hits += 1
            return cached

        if self.max_runs is not None and self.test_runs >= self.max_runs:
            raise MaxRunsExceeded(f"Reached max_runs limit ({self.max_runs}).")

        self.test_runs += 1
        outcome = self._predicate(content)
        if outcome is Outcome.UNRESOLVED:
            self.unresolved_runs += 1

        self._cache[digest] = outcome
        return outcome

    def __call__(self, content: str) -> Outcome:
        return self.test(content)

    def reset_stats(self) -> None:
        self._cache.clear()
        self.test_runs = 0
        self.cache_hits = 0
        self.unresolved_runs = 0
