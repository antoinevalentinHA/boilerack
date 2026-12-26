"""`vclient` write adapter (lot W4-B).

Complements `VClientCliReader`, which exposes only `read` and so does not satisfy
`VClient`, which requires both. `VClientCli`, here, adds `write` and is the only
`vclient` command-line adapter that satisfies the protocol.

WHY THIS MODULE AND NOT `vclient_cli.py`
    The reader is an audited, stable component whose docstring explains in detail why
    it does not write. Writing was added by another lot, based on other facts: field
    campaign W4-C. Keeping them apart keeps each line of reasoning readable and leaves
    the reader untouched.

TWO PARTS OF DIFFERENT NATURE (W4-A §8.1)
    A. Transport mechanics: name validation, budget, launch, capture, decoding,
       classification, no retry. Independent of the field: this is `VClientCli`.
    B. Invocation building: argument line and textual representation of the value.
       Depends on the field: this is `WriteInvocation`, an injected collaborator that
       a test double can replace.

    W4-A §8.1 required that B not be "resolved in production before W4-C", and
    obligation 20 of §18 forbade shipping a resolved factory "before W4-C". W4-C has
    taken place, so both conditions have lapsed, and `VclientWriteInvocation` is the
    resolution the campaign allows. B is nevertheless still injected, with no default
    value: shipping a part is not wiring it.

WHAT THIS ADAPTER DOES NOT DO
    It never decides that a value has been applied. W4-A §6: local success is not an
    applied write. Confirmation is a read-back, and it belongs to the core (C3). This
    adapter reads nothing back, retries nothing, validates no business bound, and knows
    neither MQTT nor the profile.

This module contacts no real system by itself: it delegates to the injected
`ProcessRunner`, like the reader.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, replace
from typing import Any, Final, Protocol, runtime_checkable

from boilerack.adapters.config import VclientConfig
from boilerack.adapters.process_runner import ProcessResult, ProcessRunner
from boilerack.adapters.vclient_cli import VClientCliReader
from boilerack.clock import Clock
from boilerack.decimal_form import format_scalar
from boilerack.transport.vclient import (
    EvidenceSink,
    TransportStatus,
    WriteObservation,
    WriteResult,
)

logger = logging.getLogger(__name__)

__all__ = [
    "Invocation",
    "UnrenderableValue",
    "VClientCli",
    "VclientWriteInvocation",
    "WriteInvocation",
]


#: Exact token observed in the `raw` field of a successful write during campaign W4-C of
#: 22 August 2026 (`w4c-write-capture-protocol.md` §16.3). W4-A §9.3 limits `OK` to this
#: string alone: "`raw` carrying ANOTHER string, whatever it is and however 'positive' it
#: may seem, is NOT this signature".
_RAW_SUCCESS: Final = "OK"

#: Maximum length of a diagnostic excerpt placed in `detail`. W4-A §17 allows a bounded
#: excerpt, never the whole output.
_EXCERPT_MAX: Final = 200


class UnrenderableValue(ValueError):
    """The value has no characterised textual representation.

    Raised by part B, never propagated out of `write()`: the adapter converts it into a
    transport outcome, in accordance with W4-A §7.2, which forbids raising for a transport
    outcome.
    """


@dataclass(frozen=True)
class Invocation:
    """What part B hands to part A.

    - `args`: the complete, already built argument line, without a shell;
    - `echo`: the string the response is expected to return in its `command` field. Part A
      cannot deduce it: it does not know the wire form, which belongs to B. B therefore
      declares it explicitly rather than have A guess.

    An empty `echo` means "no echo declared": the check is then skipped, without being
    replaced by an assumption.
    """

    args: list[str]
    echo: str = ""


@runtime_checkable
class WriteInvocation(Protocol):
    """Part B of W4-A §8.1: building the write invocation.

    Returns a complete `Invocation`, without shell or concatenation. Raises
    `UnrenderableValue` if the value has no characterised textual form: inventing one would
    amount to answering unknown I-8, which W4-C did not resolve.
    """

    def build(self, command: str, value: float) -> Invocation:
        ...


class VclientWriteInvocation:
    """Resolved factory, as characterised by campaign W4-C.

    The only form observed, on 22 August 2026:

        <executable> [-h <host>] [-p <port>] -J -c "<command> <value>"

    The `-c` argument carries the command and its value as a single shell word. This is what
    `03-ecriture-json.meta` recorded, and also what the `command` field of the response
    echoes back.

    Host, port and executable come from `VclientConfig`, as for reads. No site constant is
    written here.
    """

    def __init__(self, config: VclientConfig) -> None:
        self._config = config

    def build(self, command: str, value: float) -> Invocation:
        self._reject_inner_space(command)
        argument = f"{command} {self.render(value)}"
        # Order taken from the line actually executed on 22 August 2026, recorded in
        # `03-ecriture-json.meta`: `-J` precedes `-h` and `-p`. The reader puts `-J` last;
        # the two orders are equivalent to an option parser, but only this one has been
        # observed for a write, which is the sole reason for this choice.
        args = [self._config.executable, "-J"]
        if self._config.host is not None:
            args += ["-h", self._config.host]
        if self._config.port is not None:
            args += ["-p", str(self._config.port)]
        args += ["-c", argument]
        # The expected echo is the `-c` argument itself: that is what W4-C observed in the
        # `command` field of the response.
        return Invocation(args=args, echo=argument)

    @staticmethod
    def _reject_inner_space(command: str) -> None:
        """Refuses a name containing internal whitespace: a write-specific guard.

        The reader can afford to allow internal spaces: its `-c` carries only the name, so a
        fanciful name merely yields an unknown command. Here `-c` carries `"<command> <value>"`:
        an internal space inserts an extra word, and `setNiveauM1 99` with value `2` would send
        `setNiveauM1 99 2`.

        The response would probably be an error, but the faulty command would already have been
        sent, and that is precisely what must be prevented.

        This guard complements the inherited validation without rewriting it:
        `VClientCliReader._validate_command` is unchanged, since the needs of writing should not
        alter the rules of reading.
        """
        if any(char.isspace() for char in command):
            raise UnrenderableValue(
                "a command name with internal whitespace would insert an extra word "
                f"into the -c argument: {command!r}"
            )

    @staticmethod
    def render(value: float) -> str:
        """Renders the value: integer form if it is whole, decimal form otherwise.

        INTEGER FORM (unchanged since W4-B)
            `setNiveauM1 2` is the only write W4-C observed, on an `int` datapoint with step 1.
            Integer rendering is untouched: the three identity-conversion roles still receive
            `16`, never `16.0`.

        DECIMAL FORM (I-8 resolved for the domain of `setNeigungM1`)
            Unknown I-8 covered two things: the textual form, and how the daemon normalises the
            value. Both were examined on documentary evidence, without field work:

            - for the unit of the slope datapoint, the daemon definition gives
              `calc set="V*10"` into a `short`: the daemon expects a decimal value and applies
              the factor itself;
            - it parses the value with `atof`, hence with a point as separator;
            - the historical bridge sends this same form in production;
            - for the 34 admissible steps of the domain, `atof(text) * 10` lands exactly on the
              expected integer: truncation and rounding agree, so the daemon's normalisation is
              unambiguous. A test verifies this step by step rather than asserting it here.

            The form is produced by `format_scalar`, from the neutral module
            `boilerack.decimal_form` already used by the read surface: positional, `.`
            separator, no exponent or superfluous zeros, deterministic and locale-independent.
            W4-A §15 requires this, so it is not reimplemented here.

        STILL REFUSED
            Booleans, non-numeric and non-finite values. `UnrenderableValue` is raised rather
            than guessing a format: refusing is a fact, inventing would be a hypothesis.

        FIELD EVIDENCE
            The decimal form was confirmed by two real writes under protocol W4-T1, on the
            reference installation, on 4 September 2026: `1.9`, then `1.8` to restore the
            initial value (`w4t1-constat.md`). That campaign tested no other step; the rest
            of the domain relies on the documentary evidence above.
        """
        # `bool` is a subclass of `int`: excluding it explicitly prevents `True` from being
        # silently rendered as `"1"`.
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise UnrenderableValue(
                f"non-numeric value ({type(value).__name__}): {value!r}"
            )
        quantity = float(value)
        if not math.isfinite(quantity):
            raise UnrenderableValue(f"non-finite value: {value!r}")
        if not quantity.is_integer():
            return format_scalar(quantity).decode("ascii")
        return str(int(quantity))


class VClientCli(VClientCliReader):
    """Complete `vclient` adapter: inherited read, added write.

    It inherits from the reader rather than duplicating it: W4-A §8 requires the command
    name to be validated "by the same rules as `VClientCliReader._validate_command`", and
    inheritance makes that identity literal instead of copying it.

    SHIPPING IS NOT WIRING
        Importing this class activates nothing. The only production module that constructs it
        is `boilerack.lifecycle`, and only when the configuration enables the transactional
        surface (W4-E). Otherwise the transactional path stays closed.
    """

    def __init__(
        self,
        config: VclientConfig,
        runner: ProcessRunner,
        *,
        invocation: WriteInvocation,
        clock: Clock,
        evidence: EvidenceSink | None = None,
    ) -> None:
        """`clock` is used only to measure the duration of a write invocation.

        It is injected, like everything else: no standard library timer is called directly
        here, and `VirtualClock` makes the measurement deterministic in tests. The read path,
        inherited from `VClientCliReader`, does not use it.
        """
        super().__init__(config, runner)
        self._invocation = invocation
        self._clock = clock
        self._evidence = evidence

    # -- Write ---------------------------------------------------------------

    def write(self, command: str, value: float) -> WriteResult:
        """Performs at most one write invocation, and classifies its outcome.

        Never raises for a transport outcome (W4-A §7.2): every cause is carried by
        `WriteResult.status`. Only an invalid command name raises `InvalidCommandName`, before
        any process is invoked, exactly like `read()`.

        No retry of any kind (W4-A §13): a failure is an outcome, not an invitation to try again.
        """
        self._validate_command(command)
        try:
            invocation = self._invocation.build(command, value)
        except UnrenderableValue as exc:
            # No process was launched. The fallback is that of row 1 of W4-A §9, with the
            # same reasoning as `launch_failed`: nothing proves non-emission in the sense of
            # the active taxonomy, so stay conservative and let the core decide by read-back.
            return WriteResult(
                status=TransportStatus.TRANSPORT_ERROR,
                detail=f"cannot build invocation ({self._truncate(str(exc))})",
            )
        except (TypeError, ValueError) as exc:
            # An input the factory could not qualify: unexpected type, failed conversion.
            # The boundary stays narrow: only these two families are absorbed, not
            # `Exception`. A programming error in a substituted factory must propagate, not
            # masquerade as a transport outcome.
            return WriteResult(
                status=TransportStatus.TRANSPORT_ERROR,
                detail=(
                    f"cannot build invocation ({type(exc).__name__}: "
                    f"{self._truncate(str(exc))})"
                ),
            )

        # Measure around the invocation alone, and nothing else. The time budget is
        # untouched: `write_timeout_s` keeps its value and effect, and the measurement does
        # not influence it in any way.
        started_at = self._clock.monotonic()
        result = self._runner.run(
            invocation.args, timeout=self._config.write_timeout_s
        )
        span = self._clock.monotonic() - started_at

        # The classification is computed first, without knowledge of the observation, which
        # is attached afterwards. The closed table of W4-A §9 never sees this field, and no
        # verdict depends on it.
        verdict = self._classify_write(invocation.echo, result)
        observation = WriteObservation(
            args=tuple(invocation.args),
            stdout=result.stdout,
            stderr=result.stderr,
            returncode=result.returncode,
            duration_s=span,
        )
        self._record_evidence(observation)
        return replace(verdict, observation=observation)

    def _record_evidence(self, observation: WriteObservation) -> None:
        """Hands the observation to the evidence sink, if there is one.

        Inert by default (`g2-sortie-preuve-transport.md` §5.1, clause 1): without a sink there
        is no call at all.

        No effect on the verdict (clause 3). The sink may raise; the exception is intercepted
        here and logged in bounded form, `type(exc).__name__` and nothing more, as W4-A §17
        allows. Classification has already taken place, and the returned `WriteResult` is the
        same with or without a sink.

        `Exception` is deliberately caught broadly: missing evidence is a fact to be noted,
        never a cause for a verdict. Raising from here would make a transport outcome depend on
        the health of a file system.

        The duration does not depend on it: `duration_s` is measured around the invocation
        alone, and the evidence is recorded afterwards.
        """
        if self._evidence is None:
            return
        try:
            self._evidence.record(observation)
        except Exception as exc:  # noqa: BLE001 - reason given above
            logger.warning("evidence sink failed exc=%s", type(exc).__name__)

    # -- Classification -------------------------------------------------------

    def _classify_write(self, expected_echo: str, result: ProcessResult) -> WriteResult:
        """Closed table of W4-A §9, extended only by the exception of §9.3.

        Ordered from most to least certain, as in the read path. Two statuses deliberately
        appear nowhere: `DAEMON_UNREACHABLE` (§11.6) and `UNKNOWN_COMMAND` (§12.3) remain
        forbidden. No write failure signature has ever been observed, and the absence of
        failures is not knowledge of a failure signature.
        """
        # 1. Local launch failure: no command reached the daemon.
        if result.launch_failed:
            return WriteResult(
                status=TransportStatus.TRANSPORT_ERROR,
                detail=f"launch failed ({result.launch_error or 'unknown cause'})",
            )

        # 2. Budget exhausted. W4-A §10.1: says nothing about whether the write was sent.
        if result.timed_out:
            return WriteResult(
                status=TransportStatus.TIMEOUT, detail="time budget exhausted"
            )

        # 3. Strict, separate decoding, without silent substitution.
        try:
            stdout = result.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return WriteResult(
                status=TransportStatus.UNUSABLE_OUTPUT,
                detail="stdout not decodable as UTF-8",
            )
        try:
            stderr_text = result.stderr.decode("utf-8")
        except UnicodeDecodeError:
            stderr_text = "<undecodable stderr>"

        # 4. Structure. A mismatched echo is unusable output, not a typed failure: there
        #    is no way to know which invocation it refers to.
        thing, failure = self._extract_write_object(expected_echo, stdout)
        if failure is not None:
            return WriteResult(
                status=TransportStatus.UNUSABLE_OUTPUT,
                detail=self._diagnostic(failure, stdout, stderr_text),
            )
        assert thing is not None

        # 5. The success signature, literally (W4-A §9.3). Four joint conditions, and
        #    nothing else.
        #
        #    `value` is not one of them, even though §9.3 mentions it as observed: the
        #    clause following that mention forbids "deriving anything whatsoever" from it.
        #    Consulting it, even just to require `0.0`, would be deriving something. It is
        #    therefore knowingly ignored.
        if (
            result.returncode == 0
            and result.stderr == b""
            and thing["error"] == ""
            and thing["raw"] == _RAW_SUCCESS
        ):
            return WriteResult(
                status=TransportStatus.OK,
                detail="local success signature characterised by W4-C",
            )

        # 6. Everything else (W4-A §9, row 5), including a zero return code. A non-empty
        #    `error` is not classified: the only characterised structured error was
        #    characterised for reads, and §12.3 forbids transposing it.
        return WriteResult(
            status=TransportStatus.TRANSPORT_ERROR,
            detail=self._diagnostic(
                f"uncharacterised signature (rc={result.returncode}, "
                f"raw={self._truncate(repr(thing['raw']))}, "
                f"error={self._truncate(repr(thing['error']))})",
                stdout,
                stderr_text,
            ),
        )

    # -- Structured extraction -------------------------------------------------

    @staticmethod
    def _extract_write_object(
        expected_echo: str, stdout: str
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Returns the useful object, or the reason why the output is unusable.

        Same structural requirements as the read path: a list of a single object, all four keys
        present, `command` and `error` as strings.

        ONE DIFFERENCE, ESTABLISHED BY W4-C
            For a read, `command` returns the name alone. For a write, it returns the command and
            its argument: `"setNiveauM1 2"`. The expected echo is therefore the full invocation,
            not the name.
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
            return None, f"ambiguous response: {len(body)} objects for a single write"

        thing = body[0]
        if not isinstance(thing, dict):
            return None, f"JSON element is not an object ({type(thing).__name__})"

        missing_fields = [c for c in ("command", "value", "raw", "error") if c not in thing]
        if missing_fields:
            return None, f"missing fields: {', '.join(missing_fields)}"

        if not isinstance(thing["command"], str):
            return None, "command field is not a string"
        if expected_echo and thing["command"] != expected_echo:
            return None, (
                f"unexpected echo: {thing['command']!r} instead of {expected_echo!r}"
            )
        if not isinstance(thing["error"], str):
            return None, "error field is not a string"

        # `value` must be numeric. This is not a reading of its magnitude: the characterised
        # signature carries a number, and a string, `None`, a list or an object in its place
        # describes a response of a different form from the one observed. `bool` is excluded
        # explicitly, being a subclass of `int`.
        #
        # The magnitude itself is ignored: see the classification.
        value = thing["value"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, f"value field is not numeric ({type(value).__name__})"

        return thing, None

    # -- Diagnostics ------------------------------------------------------------

    @staticmethod
    def _diagnostic(message: str, stdout: str, stderr: str) -> str:
        """Assembles a bounded diagnostic for `detail`.

        DECISION OF W4-A §7.3, OBLIGATION 11: KEPT ON RECORD, THEN REOPENED

        The W4-B decision as originally made, kept because it was right at the time:

            "`detail` is enough, and no field is added. The only need that required the
            complete output of a write was the W4-C capture, and W4-C has taken place and
            captured it outside the code, in dedicated files. What remains useful at run time is
            a diagnostic, and a diagnostic is bounded. Adding a field to the transport taxonomy
            for a need now met elsewhere would be an extension without a consumer, and
            obligation 21 moreover forbids W4-B to modify the taxonomy."

        Reopened by `g2-observabilite-preuve.md`, because `G.2` makes Boilerack the one that
        executes the invocation. Capture "outside the code" becomes impossible, and the consumer
        exists: `G.2` §16, item 4. Both premises of the decision have fallen; W4-B could not have
        foreseen it.

        WHAT HAS NOT CHANGED
            "What remains useful at run time is a diagnostic, and a diagnostic is bounded." This
            still holds. `detail` remains bounded, by `_truncate`, and the complete output does
            not go through it.

            The `TransportStatus` taxonomy is untouched too: obligation 21 is respected. The
            added field is `WriteResult.observation`, optional, and it carries no status.

        WHERE THE COMPLETE OUTPUT NOW LIVES
            In `WriteObservation`, returned by `write()`. Never logged, never retained, never
            sent to the broker. See its docstring.
        """
        pieces = [message]
        excerpt_out = stdout.strip()
        if excerpt_out:
            pieces.append(f"stdout: {VClientCli._truncate(excerpt_out)}")
        excerpt_err = stderr.strip()
        if excerpt_err:
            pieces.append(f"stderr: {VClientCli._truncate(excerpt_err)}")
        return " | ".join(pieces)

    @staticmethod
    def _truncate(fragment: str) -> str:
        """Truncates a diagnostic fragment to the contractual bound.

        A single bounding policy, used for every fragment of external origin: the streams, but
        also `raw` and `error`, which come from the daemon and may be arbitrarily long. Bounding
        each one before composing them into a message is what makes `detail` bounded as a whole,
        not just in places.
        """
        if len(fragment) <= _EXCERPT_MAX:
            return fragment
        return fragment[:_EXCERPT_MAX] + "…"
