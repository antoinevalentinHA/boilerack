"""Narrow, generic and injectable boundary around a subprocess.

This module knows nothing of `vclient`, `vcontrold` or any command dialect: it runs
an already built argument list and reports the outcome in typed form. Building the
arguments and translating the output into a transport status belong to the `vclient`
adapters.

Launch safety guarantees:

- argument list only, never `shell=True`, no shell assembly;
- mandatory timeout, finite and strictly positive;
- stdout/stderr captured as raw bytes (no decoding here: explicit encoding is the
  concern of the adapter that interprets the output);
- no dependency on the current directory: the caller provides an executable path,
  and this module sets no implicit `cwd`;
- a launch failure (executable missing, not executable, permission denied) and a
  timeout are explicitly distinguished from normal completion.

The real implementation, `SubprocessRunner`, accepts an injectable `runner`
(`subprocess.run` by default): every test injects a fake runner and never executes a
real process.
"""

from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass
from typing import Callable, Mapping, Protocol, runtime_checkable


@dataclass(frozen=True)
class ProcessResult:
    """Typed outcome of a subprocess invocation.

    - `returncode`: return code of the process, or `None` if it did not complete
      normally (timeout or launch failure);
    - `stdout` / `stderr`: raw output bytes (never decoded here);
    - `timed_out`: the process exceeded its time budget;
    - `launch_failed`: the process could not be launched (so no command was sent);
    - `launch_error`: class name of the launch exception, for diagnosis (never the raw
      message, so that neither a path nor a secret is disclosed).

    `timed_out` and `launch_failed` are mutually exclusive, and both imply
    `returncode is None`.
    """

    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    launch_failed: bool = False
    launch_error: str = ""


@runtime_checkable
class ProcessRunner(Protocol):
    """Minimal boundary for running a subprocess."""

    def run(
        self,
        args: list[str],
        timeout: float,
        env: Mapping[str, str] | None = None,
    ) -> ProcessResult:
        ...


def _as_bytes(value: object) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        # Defensive: if an injected runner returns text, freeze it explicitly into UTF-8
        # bytes (the real runner already captures bytes).
        return value.encode("utf-8", "surrogatepass")
    raise TypeError(f"unexpected process output: {type(value).__name__}")


class SubprocessRunner:
    """Real `ProcessRunner`, built on `subprocess.run`, without a shell.

    The underlying callable is injectable (`runner`) to allow fully offline tests: it
    defaults to `subprocess.run`, which the test suite never calls.
    """

    def __init__(
        self,
        *,
        runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
    ) -> None:
        self._runner = runner

    def run(
        self,
        args: list[str],
        timeout: float,
        env: Mapping[str, str] | None = None,
    ) -> ProcessResult:
        if not isinstance(args, (list, tuple)) or len(args) == 0:
            raise ValueError("args must be a non-empty list of arguments")
        arg_list = list(args)
        if not all(isinstance(a, str) for a in arg_list):
            raise ValueError("all arguments must be strings")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
            raise ValueError(f"timeout must be numeric: {timeout!r}")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(f"timeout must be finite and strictly positive: {timeout!r}")

        try:
            completed = self._runner(
                arg_list,
                capture_output=True,
                timeout=timeout,
                shell=False,  # explicit: never a shell, never shell assembly
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            # The process was launched but did not respond within the budget: the outcome
            # is ambiguous (a command may have been sent). This is not a launch failure.
            return ProcessResult(
                returncode=None,
                stdout=_as_bytes(exc.stdout),
                stderr=_as_bytes(exc.stderr),
                timed_out=True,
            )
        except OSError as exc:
            # `FileNotFoundError`, `PermissionError` and other `OSError`s on launch: the
            # process did not start, so no command was sent. Only the exception class name
            # is exposed (no message, no path, no secret).
            return ProcessResult(
                returncode=None,
                stdout=b"",
                stderr=b"",
                launch_failed=True,
                launch_error=type(exc).__name__,
            )

        return ProcessResult(
            returncode=completed.returncode,
            stdout=_as_bytes(completed.stdout),
            stderr=_as_bytes(completed.stderr),
        )
