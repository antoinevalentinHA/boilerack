"""Loading and validation of the user configuration (lot C10).

Turns a TOML file and the environment into a `RuntimeConfig` ready to run, or
refuses and names the mistake. Implements the contract
`docs/design/c10-user-interface.md`.

TWO DISJOINT SOURCES
    The file carries all of the durable configuration; the environment carries
    what does not belong there. There is therefore no precedence to arbitrate: a
    key can never come from both. Boilerack does not scan the environment, does
    not reject unknown variables in it, and reads no `.env` file: the process
    environment does not belong to it.

    Exactly two variables are read, each by name:

        BOILERACK_MQTT_PASSWORD      the MQTT SECRET
        BOILERACK_G2_EVIDENCE_DIR    the `G.2` CAMPAIGN SWITCH

    They differ in nature and are treated differently. The first is a secret: it
    is never logged nor included in a message. The second is not: it is a
    working path, ephemeral, inert when absent or empty, contracted by
    `docs/design/g2-sortie-preuve-transport.md` §5.2.

    Neither takes precedence over the other, and neither can come from the file:
    the closed TOML schema contains neither.

CLOSED SCHEMA
    Five tables, sixteen keys, and nothing else: `mqtt` (6), `vclient` (4),
    `read_surface` (3), `transaction_surface` (1), `home_assistant` (2). Any
    unknown table or key is refused. This strictness is legitimate because Boilerack fully owns its
    schema: it turns a silent typo, which would leave a setting without effect,
    into an immediate, named error.

TOML TYPES, NOT PYTHON TYPES
    TOML natively distinguishes integers, floats, booleans and strings. Checks
    therefore apply to the EXACT type: `type(v) is int`, not `isinstance`,
    because `bool` is a subclass of `int` in Python and `False == 0` is true.
    Otherwise `port = true` would pass as an integer and
    `heartbeat_period_s = false` would silently disable the heartbeat.

NO INFRASTRUCTURE I/O
    This module reads a file and the environment. It opens no socket, resolves
    no host name, launches no process and does not check that the `vclient`
    executable exists: those are infrastructure checks, and they would fail for
    the wrong reasons. It never starts the runtime.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Callable, Final, Mapping, TypeVar

from boilerack._deprecation import renamed_parameter
from boilerack.adapters.config import MqttConfig, VclientConfig
from boilerack.home_assistant import HomeAssistantConfig
from boilerack.read_surface.config import ReadSurfaceConfig
from boilerack.read_surface.measurements import check_snapshot_period
from boilerack.runtime import RuntimeConfig, TransactionSurfaceConfig

__all__ = [
    "ConfigurationError",
    "EVIDENCE_DIR_ENV_VAR",
    "PASSWORD_ENV_VAR",
    "load_config",
]

#: Environment variable holding the MQTT SECRET. The prefix is the distribution
#: name, which avoids collisions on a shared machine; the middle segment names the
#: subsystem. PUBLIC name: it will not change.
#:
#: One of the TWO variables read; the other is `EVIDENCE_DIR_ENV_VAR` below. See
#: TWO DISJOINT SOURCES at the top of the module.
PASSWORD_ENV_VAR: Final = "BOILERACK_MQTT_PASSWORD"

#: Environment variable of the `G.2` CAMPAIGN SWITCH. Its value is the working
#: directory where the evidence sink deposits the raw signature of writes; when
#: ABSENT, no sink is built and nothing is written.
#:
#: It is NOT a secret, nor durable configuration: hence the environment rather than
#: the TOML file, whose closed schema stays intact. See
#: `docs/design/g2-sortie-preuve-transport.md` §5.2.
EVIDENCE_DIR_ENV_VAR: Final = "BOILERACK_G2_EVIDENCE_DIR"

#: The five tables of the schema, and no other.
_TABLES: Final = (
    "mqtt", "vclient", "read_surface", "transaction_surface", "home_assistant"
)

#: The sixteen public keys, by table.
_MQTT_KEYS: Final = ("host", "port", "client_id", "keepalive", "username", "tls")
_VCLIENT_KEYS: Final = ("executable", "host", "port", "read_timeout_s")
_READ_SURFACE_KEYS: Final = ("prefix", "snapshot_period_s", "heartbeat_period_s")
_TRANSACTION_SURFACE_KEYS: Final = ("enabled",)
_HOME_ASSISTANT_KEYS: Final = ("discovery", "discovery_prefix")

#: Keys refused BY NAME in `[mqtt]`, with the reason. A dedicated message beats a
#: generic "unknown key": whoever writes them has a precise intent and deserves to
#: learn why it is refused.
_MQTT_REFUSALS: Final = {
    "password": (
        f"the password must never be put in a file; use the "
        f"environment variable {PASSWORD_ENV_VAR}"
    ),
    "command_topic": "this key is not user-configurable",
    "ack_topic_prefix": "this key is not user-configurable",
}

#: Integer value meaning "heartbeat disabled". TOML has no null value, so a
#: convention is needed, and this one is unambiguous: zero seconds has no useful
#: meaning as a period.
_HEARTBEAT_DISABLED: Final = 0


class ConfigurationError(Exception):
    """A user mistake in the configuration, never a runtime failure.

    A single category, no hierarchy: the entry point is its only consumer and has
    one decision to make, which is to show a readable message and return the
    usage error code.

    It is raised by this module only, and must never be used to wrap an exception
    raised AFTER the runtime has started.
    """


# ---------------------------------------------------------------------------
# Type checkers: TOML types, not Python types
# ---------------------------------------------------------------------------


def _where(table: str, key: str) -> str:
    return f"[{table}].{key}"


def _require_str(table: str, key: str, value: Any) -> str:
    if type(value) is not str:
        raise ConfigurationError(
            f"{_where(table, key)} must be a string, not {type(value).__name__}"
        )
    return value


def _require_int(table: str, key: str, value: Any) -> int:
    """Refuse booleans: `isinstance(True, int)` is `True` in Python."""
    if type(value) is not int:
        raise ConfigurationError(
            f"{_where(table, key)} must be an integer, not {type(value).__name__}"
        )
    return value


def _require_bool(table: str, key: str, value: Any) -> bool:
    if type(value) is not bool:
        raise ConfigurationError(
            f"{_where(table, key)} must be a boolean, not {type(value).__name__}"
        )
    return value


def _require_number(table: str, key: str, value: Any) -> float:
    """Accept a TOML integer or float, refuse booleans.

    Writing `10` for a round duration is natural; TOML distinguishes the two
    types when parsing, so this tolerance creates no ambiguity.
    """
    if type(value) is int or type(value) is float:
        return float(value)
    raise ConfigurationError(
        f"{_where(table, key)} must be a number, not {type(value).__name__}"
    )


# ---------------------------------------------------------------------------
# Reading the file and checking the schema
# ---------------------------------------------------------------------------


def _read_toml(path: Path) -> Mapping[str, Any]:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError:
        raise ConfigurationError(f"file not found: {path}") from None
    except IsADirectoryError:
        raise ConfigurationError(f"not a file: {path}") from None
    except PermissionError:
        raise ConfigurationError(f"file is not readable: {path}") from None
    except UnicodeDecodeError:
        raise ConfigurationError(f"{path} is not encoded in UTF-8") from None
    except tomllib.TOMLDecodeError as error:
        raise ConfigurationError(f"invalid TOML in {path}: {error}") from None
    except OSError as error:
        raise ConfigurationError(f"cannot read {path}: {error}") from None


def _table(document: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    """Return the requested table, or an empty one if it is absent."""
    value = document.get(name, {})
    if not isinstance(value, dict):
        raise ConfigurationError(f"[{name}] must be a table")
    return value


def _check_tables(document: Mapping[str, Any]) -> None:
    unknown = sorted(set(document) - set(_TABLES))
    if unknown:
        raise ConfigurationError(
            f"unknown table: {', '.join('[' + n + ']' for n in unknown)}"
        )


def _check_keys(table: str, content: Mapping[str, Any], known: tuple[str, ...]) -> None:
    for key in sorted(content):
        why = _MQTT_REFUSALS.get(key) if table == "mqtt" else None
        if why is not None:
            raise ConfigurationError(f"{_where(table, key)} is forbidden: {why}")
        if key not in known:
            raise ConfigurationError(f"unknown key: {_where(table, key)}")


def _require_present(table: str, content: Mapping[str, Any], key: str) -> None:
    if key not in content:
        raise ConfigurationError(f"{_where(table, key)} is required")


# ---------------------------------------------------------------------------
# Building the existing structures
# ---------------------------------------------------------------------------


#: Type returned by the factory passed to `_build`. Without it the function would
#: return `Any`, hidden by every caller that declares a concrete type.
_T = TypeVar("_T")


def _build(
    table: str, factory: Callable[..., _T], arguments: dict[str, Any]
) -> _T:
    """Delegate value validation to the existing structures.

    Their `__post_init__` methods remain the only authority on ranges, non-empty
    strings and the prefix format: revalidating here would duplicate rules and
    let them diverge. Only the table context is added; the original message
    already names the offending field.
    """
    try:
        return factory(**arguments)
    except ValueError as error:
        raise ConfigurationError(f"[{table}]: {error}") from None


def _read_evidence_dir() -> str | None:
    """Read the `G.2` campaign switch, once.

    Absent: `None`, and no evidence sink will be built, which is the case for all
    ordinary operation. Present: its value, as is, without interpretation. The
    existence of the directory is not checked here: this module performs no
    infrastructure I/O, and such a check would fail for the wrong reasons.

    An empty value counts as ABSENT: an empty switch enables nothing.
    """
    value = os.environ.get(EVIDENCE_DIR_ENV_VAR)
    return value or None


def _read_secret() -> str | None:
    """Read the environment variable holding the SECRET, once.

    Absent: no password. Present: its value, as is, without interpretation or
    decoding. It is never logged nor included in a message: the masking done by
    `MqttConfig.__repr__` remains the only possible representation of the field.
    """
    return os.environ.get(PASSWORD_ENV_VAR)


def _mqtt(content: Mapping[str, Any]) -> MqttConfig:
    _check_keys("mqtt", content, _MQTT_KEYS)
    _require_present("mqtt", content, "host")

    arguments: dict[str, Any] = {"host": _require_str("mqtt", "host", content["host"])}
    # Only keys that are PRESENT are passed on: absent ones let the default of the
    # structure apply, and that is the only place where it is written.
    if "port" in content:
        arguments["port"] = _require_int("mqtt", "port", content["port"])
    if "client_id" in content:
        arguments["client_id"] = _require_str("mqtt", "client_id", content["client_id"])
    if "keepalive" in content:
        arguments["keepalive"] = _require_int("mqtt", "keepalive", content["keepalive"])
    if "username" in content:
        arguments["username"] = _require_str("mqtt", "username", content["username"])
    if "tls" in content:
        arguments["tls"] = _require_bool("mqtt", "tls", content["tls"])
    arguments["password"] = _read_secret()

    return _build("mqtt", MqttConfig, arguments)


def _vclient(content: Mapping[str, Any]) -> VclientConfig:
    _check_keys("vclient", content, _VCLIENT_KEYS)
    _require_present("vclient", content, "executable")

    arguments: dict[str, Any] = {
        "executable": _require_str("vclient", "executable", content["executable"])
    }
    if "host" in content:
        arguments["host"] = _require_str("vclient", "host", content["host"])
    if "port" in content:
        arguments["port"] = _require_int("vclient", "port", content["port"])
    if "read_timeout_s" in content:
        arguments["read_timeout_s"] = _require_number(
            "vclient", "read_timeout_s", content["read_timeout_s"]
        )

    return _build("vclient", VclientConfig, arguments)


def _read_surface(content: Mapping[str, Any]) -> ReadSurfaceConfig:
    _check_keys("read_surface", content, _READ_SURFACE_KEYS)

    arguments: dict[str, Any] = {}
    if "prefix" in content:
        arguments["prefix"] = _require_str("read_surface", "prefix", content["prefix"])
    if "snapshot_period_s" in content:
        arguments["snapshot_period_s"] = _require_int(
            "read_surface", "snapshot_period_s", content["snapshot_period_s"]
        )
    if "heartbeat_period_s" in content:
        # ORDER MATTERS: type first, value second. Comparing to zero before
        # checking the type would accept `false`, since `False == 0`, and would
        # disable the heartbeat without the user having asked for it.
        period = _require_int(
            "read_surface", "heartbeat_period_s", content["heartbeat_period_s"]
        )
        arguments["heartbeat_period_s"] = (
            None if period == _HEARTBEAT_DISABLED else period
        )

    try:
        return ReadSurfaceConfig(**arguments)
    except ValueError as error:
        raise ConfigurationError(f"[read_surface]: {error}") from None


# ---------------------------------------------------------------------------
# Module entry point
# ---------------------------------------------------------------------------


def _home_assistant(content: Mapping[str, Any]) -> HomeAssistantConfig:
    """Opt-in MQTT Discovery. An absent table, or an absent key, means disabled."""
    _check_keys("home_assistant", content, _HOME_ASSISTANT_KEYS)

    arguments: dict[str, Any] = {}
    if "discovery" in content:
        arguments["discovery"] = _require_bool(
            "home_assistant", "discovery", content["discovery"]
        )
    if "discovery_prefix" in content:
        arguments["discovery_prefix"] = _require_str(
            "home_assistant", "discovery_prefix", content["discovery_prefix"]
        )

    return _build("home_assistant", HomeAssistantConfig, arguments)


def _transaction_surface(content: Mapping[str, Any]) -> TransactionSurfaceConfig:
    """Activation authority (W4-E1 §7.2, §14). CLOSED by default.

    Three kinds of absence mean closed, and none is an error: absent table, empty
    table, absent key. A file written before this lot therefore remains valid,
    and remains closed.

    No coercion: `_require_bool` refuses `"true"`, `1` and `0` like anything
    else. Write authority is not granted through a typing accident.
    """
    _check_keys("transaction_surface", content, _TRANSACTION_SURFACE_KEYS)

    arguments: dict[str, Any] = {}
    if "enabled" in content:
        arguments["enabled"] = _require_bool(
            "transaction_surface", "enabled", content["enabled"]
        )
    return _build("transaction_surface", TransactionSurfaceConfig, arguments)


@renamed_parameter("chemin", "path")
def load_config(path: str | os.PathLike[str]) -> RuntimeConfig:
    """Read, validate and assemble the configuration. Never starts the runtime.

    The whole sequence takes place before any startup:

        read the file -> known tables -> known keys -> exact types
        -> required keys -> values (existing structures) -> secret
        -> RuntimeConfig -> dynamic bound of the read surface

    Any mistake raises `ConfigurationError`, naming the table and the key. No
    other exception is expected; those of the existing structures are wrapped
    where the key concerned is known.
    """
    path = Path(path)
    document = _read_toml(path)
    _check_tables(document)

    config = RuntimeConfig(
        mqtt=_mqtt(_table(document, "mqtt")),
        vclient=_vclient(_table(document, "vclient")),
        read_surface=_read_surface(_table(document, "read_surface")),
        transaction_surface=_transaction_surface(
            _table(document, "transaction_surface")
        ),
        home_assistant=_home_assistant(_table(document, "home_assistant")),
        evidence_dir=_read_evidence_dir(),
    )
    _check_surface(config)
    return config


def _check_surface(config: RuntimeConfig) -> None:
    """Dynamic bound of §7.4, BEFORE any runtime is built.

    The rule is not copied here: it is delegated to `check_snapshot_period`, the
    same authority the publisher applies. Otherwise an out-of-bounds value would
    only be refused when building the runtime, as a failure, whereas it is an
    input mistake.
    """
    try:
        check_snapshot_period(config.specs, config.read_surface.snapshot_period_s)
    except ValueError as error:
        raise ConfigurationError(
            f"{_where('read_surface', 'snapshot_period_s')}: {error}"
        ) from None
