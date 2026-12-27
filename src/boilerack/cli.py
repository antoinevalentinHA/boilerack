"""Boilerack user entry point (lot C10).

Two public, strictly equivalent paths, served by the same function:

    boilerack --config /path/to/boilerack.toml
    python -m boilerack --config /path/to/boilerack.toml

The `__main__` module carries no logic of its own: it delegates to `main` and
turns its result into the exit code.

THIS MODULE IS THE PROCESS ROOT
    For that reason alone, it configures logging. A library must never impose its
    logging policy on its caller, and C9 explicitly refused to. Importing this
    module touches nothing: only calling `main` takes ownership of the process.

`main` RETURNS AN INTEGER
    It never exits the process. The installed script runs `sys.exit(main())` (the
    standard template), `__main__` does the same, and a test can write
    `assert main([...]) == 0` without catching an exception.

    One accepted caveat: the argument parser raises `SystemExit` from inside
    `main` for an invalid option (`2`) and for `--help` (`0`). These exits pass
    through deliberately. Intercepting them for uniformity would mean treating
    `--help` as an error.

CONFIGURATION / EXECUTION BOUNDARY
    Anything before `run_lifecycle` may become a configuration error, shown
    without a traceback and returned as `2`. From `run_lifecycle` onwards, no
    exception is translated: a failure keeps its traceback and native exit code.
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Final, Sequence

from boilerack.config import ConfigurationError, load_config
from boilerack.lifecycle import run_lifecycle

__all__ = ["LOG_LEVELS", "CODE_CONFIGURATION", "build_parser", "main"]

#: CLOSED set of accepted levels. `logging` would accept many others (arbitrary
#: integers, custom levels), none of which makes sense here.
LOG_LEVELS: Final = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

#: Unix convention for a usage error. It is also the code the argument parser already
#: returns by itself: choosing another one for the configuration file would be
#: inconsistent with "bad option".
CODE_CONFIGURATION: Final = 2

#: Timestamp, level, logger, message. No colours, no dependency. A bridge that runs
#: continuously produces lines that must be placed in time, and a manual launch adds
#: no timestamp of its own.
_LOG_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s %(message)s"

_PROG: Final = "boilerack"


def build_parser() -> argparse.ArgumentParser:
    """Argument parser. No side effects."""
    parser = argparse.ArgumentParser(
        prog=_PROG,
        description="MQTT bridge for Viessmann boilers via vcontrold.",
    )
    parser.add_argument(
        "--config",
        required=True,
        metavar="PATH",
        help=(
            "path to the TOML configuration file (required; no default "
            "location is searched)"
        ),
    )
    parser.add_argument(
        "--log-level",
        choices=LOG_LEVELS,
        default="INFO",
        help="logging level for this run (default: INFO)",
    )
    return parser


def _configure_logging(level: str) -> None:
    """Take ownership of the process's logging.

    `force` is essential: without it, `basicConfig` DOES NOTHING when the root
    logger already has a handler. Two successive invocations with different levels
    would then silently keep the first one.

    Consequence to be aware of: existing handlers are removed AND CLOSED. That is
    legitimate here, since this function is the process root, but it requires
    tests to restore the state of the root logger.
    """
    logging.basicConfig(
        level=getattr(logging, level),
        stream=sys.stderr,
        format=_LOG_FORMAT,
        force=True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Parse, configure, load, then run. Returns the logical result.

    Sequence:

        parse arguments
        configure logging
        load and validate the configuration
        ================= BOUNDARY =================
        run_lifecycle(config)

    Results: `0` for a normal stop or one requested by `SIGTERM`, `130` for a stop
    requested by `SIGINT`, `2` for a usage or configuration mistake. A failure is
    not returned: it propagates with its traceback, and Python turns it into a
    `1`.
    """
    arguments = build_parser().parse_args(argv)
    _configure_logging(arguments.log_level)

    try:
        config = load_config(arguments.config)
    except ConfigurationError as error:
        # No traceback: the mistake is in the file, and a stack trace would point
        # at the code and teach nothing to someone editing a TOML file.
        print(f"{_PROG}: invalid configuration: {error}", file=sys.stderr)
        return CODE_CONFIGURATION

    logging.getLogger(__name__).info(
        "starting topic_prefix=%r vclient=%r",
        config.read_surface.prefix,
        config.vclient.executable,
    )

    # From here on nothing is translated: any exception is a failure of the program
    # or its environment, and keeps its traceback and native exit code.
    return run_lifecycle(config)
