"""Command-line `vclient` reader: read-only.

Translates a `vclient -J` invocation into a `ReadResult`, relying exclusively on:

- `ProcessRunner` and `VclientConfig`, delivered in C4;
- the signatures actually observed and versioned in C5
  (`docs/design/c5-vclient-contract.md`, `tests/fixtures/vclient/`);
- the six current values of `TransportStatus`, unchanged.

DELIBERATE ABSENCE OF WRITE
    This component exposes `read` and nothing else. It has no `write` method and
    therefore does not satisfy the `VClient` protocol, which requires both. This is
    not an oversight but the conclusion of an analysis of the transactional engine.

    The engine sets `write_invoked = True` before calling `write`, and treats any
    ambiguous or unexpected status (like any exception raised from the invocation
    onwards) as "possibly sent", and so attempts a confirmation read-back. A stub
    `write` method, whatever its form, would therefore lead to a read-back; if the
    boiler's current value happened to equal the target, the engine would conclude
    `applied` for a write that was never attempted. The only status that would avoid
    this is `DAEMON_UNREACHABLE`, which would be a typed lie.

    A missing method is honest; a stub method would be dangerous. `VClient`
    conformance had to wait for the write to be characterised for real.

    That has since happened. Campaign W4-C observed an accepted write, from which
    W4-B derived `adapters.vclient_write.VClientCli`, which extends this class and
    adds `write`. This reader deliberately stays read-only: the reasoning above still
    holds for it, and writing lives elsewhere.

This module contacts no real system by itself: it delegates to the injected
`ProcessRunner`.
"""

from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Final

from boilerack.adapters.config import VclientConfig
from boilerack.adapters.process_runner import ProcessResult, ProcessRunner
from boilerack.transport.vclient import ReadResult, TransportStatus

__all__ = ["VClientCliReader", "InvalidCommandName"]

logger = logging.getLogger(__name__)

#: Bound on the diagnostic text copied to the log.
_LOGGED_DETAIL_MAX: Final = 200


#: The only structured error signal actually observed in C5. Any other non-empty
#: `error` value maps to `TRANSPORT_ERROR`: nothing else has been characterised, and
#: guessing would be inventing.
_UNKNOWN_COMMAND_ERROR: Final = "ERR: command unknown"

#: Command name: at least one character, no control character, and no comma. `-c`
#: accepts a comma-separated list, so a comma would allow several commands to be
#: executed.
_CONTROL_CHARS: Final = re.compile(r"[\x00-\x1f\x7f]")


class InvalidCommandName(ValueError):
    """Command name refused before any process is invoked."""


class VClientCliReader:
    """`vclient -J` reader, read-only.

    Exposes only `read`. See the module docstring for the reason, which is the safety of
    the transactional engine and not an arbitrary scope decision.
    """

    def __init__(self, config: VclientConfig, runner: ProcessRunner) -> None:
        self._config = config
        self._runner = runner
        self._last_status: dict[str, TransportStatus] = {}

    # -- Argument construction ---------------------------------------------

    def build_args(self, command: str) -> list[str]:
        """Builds the argument line, without shell or concatenation.

        The form used, identical to the one observed in production:
            <executable> [-h <host>] [-p <port>] -J -c <command>

        `-J` (long JSON) is the only output option used: C5 established that its `error`
        field is the discriminator, and that `raw` carries the value and its unit without
        lexical analysis.
        """
        self._validate_command(command)
        args = [self._config.executable]
        if self._config.host is not None:
            args += ["-h", self._config.host]
        if self._config.port is not None:
            args += ["-p", str(self._config.port)]
        args += ["-J", "-c", command]
        return args

    @staticmethod
    def _validate_command(command: str) -> None:
        """Minimal protection, with no boiler-specific grammar.

        The project defines no grammar for command names: `CommandSpec` only requires a
        non-empty string, and names are explicitly "opaque to the transport". The checks are
        therefore limited to what is strictly needed to stop a name from changing the
        meaning of the argument line.

        No datapoint allowlist is defined here: it belongs to the profile, not to the
        transport.
        """
        if not isinstance(command, str) or command == "":
            raise InvalidCommandName("command name must be a non-empty string")
        if command.strip() != command:
            raise InvalidCommandName("command name must not have leading or trailing whitespace")
        if _CONTROL_CHARS.search(command):
            raise InvalidCommandName("command name contains a control character")
        if "," in command:
            raise InvalidCommandName(
                "a comma would allow several commands to be passed to -c"
            )
        if command.startswith("-"):
            raise InvalidCommandName(
                "a name starting with '-' would be ambiguous with an option"
            )

    # -- Read ---------------------------------------------------------------

    def read(self, command: str) -> ReadResult:
        """Performs a read and classifies its outcome.

        Never raises for a transport outcome: every cause is carried by `ReadResult.status`.
        Only an invalid command name raises `InvalidCommandName`, before any process is
        invoked.
        """
        args = self.build_args(command)
        result = self._runner.run(args, timeout=self._config.read_timeout_s)
        outcome = self._classify(command, result)
        self._log_change(command, outcome)
        return outcome

    def _log_change(self, command: str, outcome: ReadResult) -> None:
        """Log an outcome that differs from the previous one for this command.

        One line per change, not per read: a lasting outage must not fill the journal. This is
        a trace for diagnosis; nothing is decided from it.
        """
        previous = self._last_status.get(command, TransportStatus.OK)
        self._last_status[command] = outcome.status
        if outcome.status is previous:
            return
        if outcome.ok:
            logger.info("read recovered command=%s", command)
        else:
            logger.warning(
                "read failed command=%s status=%s detail=%r",
                command,
                outcome.status.value,
                outcome.detail[:_LOGGED_DETAIL_MAX],
            )

    # -- Classification -----------------------------------------------------

    def _classify(self, command: str, result: ProcessResult) -> ReadResult:
        """Decision order, from most to least certain.

        Each step uses only signals established in C5. Whatever is not proven falls into a
        conservative status, never into `OK`.
        """
        # 1. Local launch failure: no command reached the daemon.
        #    C6 does not ratify `CLIENT_UNAVAILABLE`, so stay conservative.
        #    Rely on the typed `launch_failed` flag rather than on the `launch_error`
        #    string, which defaults to "" and not to `None`.
        if result.launch_failed:
            return ReadResult(
                status=TransportStatus.TRANSPORT_ERROR,
                detail=f"launch failed ({result.launch_error or 'unknown cause'})",
            )

        # 2. Time budget exhausted: do not try to use partial output as a success.
        if result.timed_out:
            return ReadResult(status=TransportStatus.TIMEOUT, detail="time budget exhausted")

        # 3. Daemon unreachable: the exact signature observed in C5. Not generalised to
        #    every non-zero return code.
        if result.returncode == 1 and result.stdout == b"" and result.stderr == b"":
            return ReadResult(
                status=TransportStatus.DAEMON_UNREACHABLE,
                detail="return code 1, no output on either stream",
            )

        # 4. Strict, separate decoding. No silent substitution.
        try:
            stdout = result.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return ReadResult(
                status=TransportStatus.UNUSABLE_OUTPUT, detail="stdout not decodable as UTF-8"
            )
        try:
            # `stderr` is decoded for diagnosis only. It never takes part in the
            # classification: C5 showed that an error message may appear there while
            # `stdout` remains formally well-formed.
            stderr = result.stderr.decode("utf-8")
        except UnicodeDecodeError:
            stderr = "<undecodable stderr>"

        # 5. Expected JSON structure.
        thing, failure = self._extract_object(command, stdout)
        if failure is not None:
            return ReadResult(
                status=TransportStatus.UNUSABLE_OUTPUT, raw=stdout, detail=failure
            )
        assert thing is not None

        error = thing["error"]
        if error != "":
            # 6. Unknown command: only the exact signal observed.
            if error == _UNKNOWN_COMMAND_ERROR:
                return ReadResult(
                    status=TransportStatus.UNKNOWN_COMMAND,
                    raw=stdout,
                    detail=self._with_stderr("unknown command", stderr),
                )
            # 7. Any other structured error: no new classification.
            return ReadResult(
                status=TransportStatus.TRANSPORT_ERROR,
                raw=stdout,
                detail=self._with_stderr(f"structured error: {error}", stderr),
            )

        # 8. Success: only if the value is a finite number.
        value = thing["value"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return ReadResult(
                status=TransportStatus.UNUSABLE_OUTPUT,
                raw=stdout,
                detail=f"non-numeric value ({type(value).__name__})",
            )
        if not math.isfinite(value):
            return ReadResult(
                status=TransportStatus.UNUSABLE_OUTPUT,
                raw=stdout,
                detail=f"non-finite value ({value!r})",
            )

        # `raw` keeps the observed output, without re-parsing the unit.
        return ReadResult(status=TransportStatus.OK, value=float(value), raw=stdout)

    # -- Structured extraction ---------------------------------------------

    @staticmethod
    def _extract_object(command: str, stdout: str) -> tuple[dict[str, Any] | None, str | None]:
        """Returns the useful object, or the reason why the output is unusable.

        Any structural ambiguity is a failure: the first object of a multi-element response
        is never silently accepted.
        """
        try:
            body = json.loads(stdout)
        except (json.JSONDecodeError, ValueError):
            return None, "invalid JSON"

        if not isinstance(body, list):
            return None, f"JSON root is not a list ({type(body).__name__})"
        if len(body) == 0:
            return None, "empty JSON list"
        if len(body) > 1:
            return None, f"ambiguous response: {len(body)} objects for a single read"

        thing = body[0]
        if not isinstance(thing, dict):
            return None, f"JSON element is not an object ({type(thing).__name__})"

        missing_fields = [c for c in ("command", "value", "raw", "error") if c not in thing]
        if missing_fields:
            return None, f"missing fields: {', '.join(missing_fields)}"

        if not isinstance(thing["command"], str):
            return None, "command field is not a string"
        if thing["command"] != command:
            return None, f"unexpected command: {thing['command']!r} instead of {command!r}"
        if not isinstance(thing["error"], str):
            return None, "error field is not a string"

        return thing, None

    @staticmethod
    def _with_stderr(message: str, stderr: str) -> str:
        """Appends `stderr` to the diagnostic, without ever letting it decide the verdict."""
        excerpt = stderr.strip()
        if not excerpt:
            return message
        return f"{message} | stderr: {excerpt[:200]}"
