"""Campaign evidence sink: writes to disk, outside the adapter.

WHY THIS MODULE EXISTS, AND WHY IT IS OUTSIDE THE ADAPTER
    `g2-sortie-preuve-transport.md` §5.1, clause 2: "The adapter writes nothing.
    `FileEvidenceSink` lives outside the adapter, in its own module, wired at
    composition time." The write adapter stays synchronous and stateless beyond its
    configuration (W4-A §14); all capture I/O is here.

WHAT IT WRITES, AND NOTHING ELSE
    Three files per write invocation, in the form of W4-C §10:

        <NN>-ecriture.out    raw, complete `stdout` bytes
        <NN>-ecriture.err    raw, complete `stderr` bytes
        <NN>-ecriture.meta   invocation line, return code, duration, timestamp

    `.out` and `.err` are never merged: W4-A §18, obligation 5.

    The French file names (`ecriture`: write) and `.meta` keys (`rang`: rank,
    `horodatage`: timestamp) are part of the evidence format. Do not translate them.

THE EXCEPTION THAT ALLOWS IT
    W4-A §17 forbids the adapter to create a new observability system, "neither
    metric, nor counter, nor file". This sink exists only under the bounded
    exception recorded there: opt-in, inert by default, limited to the duration of a
    campaign, outside the adapter, without metric or counter, writes only, and with
    no effect on any verdict.

WHAT IT DOES NOT DO
    It publishes to no MQTT topic. It creates no observability metric or counter. It
    retains no observation: it writes and forgets. It is never wired into the read
    path.

THE ONLY STATE, AND WHY IT IS ACCEPTABLE
    A monotonic counter, scoped to the campaign, that numbers the captures. It does
    not contradict the non-retention clause, which is about the observation, not a
    rank. The number is never derived from a clock: W4-C §10 maintains a clock
    caveat, and a name derived from a clock that moved would give a wrong order, or a
    collision.
"""

from __future__ import annotations

from pathlib import Path

from boilerack._deprecation import renamed_parameter
from boilerack.clock import Clock
from boilerack.transport.vclient import WriteObservation

__all__ = ["FileEvidenceSink"]


class FileEvidenceSink:
    """Writes the raw signature of a write into a workspace directory.

    `directory` must be the workspace of `EI-1`..`EI-4`, outside any versioned
    repository (`g2-sortie-preuve-transport.md` §6.2). This module does not check it:
    that verification is a campaign act recorded by the operator, and inventing it here
    would turn evidence into an automatic check.

    `clock` is used only for the timestamp carried in `.meta`, where it is data. It
    plays no part in any file name.
    """

    @renamed_parameter("repertoire", "directory")
    def __init__(self, directory: str | Path, *, clock: Clock) -> None:
        self._directory = Path(directory)
        self._clock = clock
        self._rank = 0

    def record(self, observation: WriteObservation) -> None:
        """Writes the three files for `observation`. Returns nothing.

        This method may raise: the caller, `VClientCli.write`, intercepts the exception and
        logs it in bounded form, so that no verdict depends on it. That is the contract of
        `g2-sortie-preuve-transport.md` §5.1, clause 3, and it is better than failing
        silently here: a missing file is itself a finding.
        """
        self._rank += 1
        prefix = self._directory / f"{self._rank:02d}-ecriture"

        self._directory.mkdir(parents=True, exist_ok=True)
        # Raw bytes, in binary mode: no decoding, no substitution, no newline
        # normalisation. These are the bytes the transport returned, and they are what
        # the evidence is about.
        #
        # Exclusive creation: "x", never "w". An existing capture is never overwritten:
        # in an already populated workspace the write fails instead of destroying
        # evidence. The failure propagates to the adapter, which intercepts it and logs
        # it in bounded form; no verdict depends on it, and the missing file is itself a
        # finding.
        self._write_exclusive(prefix.with_suffix(".out"), observation.stdout)
        self._write_exclusive(prefix.with_suffix(".err"), observation.stderr)

        timestamp = self._clock.now().isoformat().replace("+00:00", "Z")
        # The invocation line is written verbatim, argument by argument, without quoting
        # or escaping: reconstructing it would be interpreting it.
        lines = [
            f"rang: {self._rank}",
            f"horodatage: {timestamp}",
            f"returncode: {observation.returncode}",
            f"duration_s: {observation.duration_s}",
            "args:",
            *(f"  {argument}" for argument in observation.args),
            "",
        ]
        self._write_exclusive(
            prefix.with_suffix(".meta"), "\n".join(lines).encode("utf-8")
        )

    @staticmethod
    def _write_exclusive(path: Path, content: bytes) -> None:
        """Creates the file, or raises. Never replaces an existing file.

        `"xb"` raises `FileExistsError` if the target already exists. This is intended:
        campaign evidence that overwrote another capture would be worse than missing, since
        it would be indistinguishable from complete evidence.
        """
        with open(path, "xb") as file:
            file.write(content)
