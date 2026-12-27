"""Technical configuration models of the concrete adapters (C4).

Immutable, minimal objects, validated on construction. They describe the
configuration surface the adapters need; they load nothing themselves (no YAML,
TOML or environment variables) and contain no secret.

`MqttConfig` never discloses the password: its representation masks it, so that an
accidental `repr()` or log line cannot leak it.

`VclientConfig` carries the configuration fields of the `vclient` adapters. It
defines no command format and no output mapping: those belong to the adapters.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

_MIN_PORT = 1
_MAX_PORT = 65535


def _check_port(port: int, field: str) -> None:
    if not isinstance(port, int) or isinstance(port, bool):
        raise ValueError(f"{field} must be an integer: {port!r}")
    if not (_MIN_PORT <= port <= _MAX_PORT):
        raise ValueError(f"{field} out of range 1..65535: {port!r}")


def _check_positive_finite(value: float, field: str) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{field} must be numeric: {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"{field} must be finite: {value!r}")
    if value <= 0:
        raise ValueError(f"{field} must be strictly positive: {value!r}")


def _check_non_empty(value: str, field: str) -> None:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{field} must be a non-empty string: {value!r}")


@dataclass(frozen=True, repr=False)
class MqttConfig:
    """Minimal configuration of the MQTT adapter.

    The password, if provided, is never included in `repr()`. No secret may be
    hard-coded in the repository: `username` and `password` are optional and supplied
    by the caller.
    """

    host: str
    port: int = 1883
    client_id: str = "boilerack"
    keepalive: int = 60
    username: str | None = None
    password: str | None = None
    tls: bool = False
    command_topic: str = "boilerack/command"
    ack_topic_prefix: str = "boilerack/ack"

    def __post_init__(self) -> None:
        _check_non_empty(self.host, "host")
        _check_port(self.port, "port")
        _check_non_empty(self.client_id, "client_id")
        if not isinstance(self.keepalive, int) or isinstance(self.keepalive, bool):
            raise ValueError(f"keepalive must be an integer: {self.keepalive!r}")
        if self.keepalive <= 0:
            raise ValueError(f"keepalive must be strictly positive: {self.keepalive!r}")
        _check_non_empty(self.command_topic, "command_topic")
        _check_non_empty(self.ack_topic_prefix, "ack_topic_prefix")

    def __repr__(self) -> str:
        # Mask the password explicitly: only its presence is exposed, never its value.
        secret = "***" if self.password is not None else None
        return (
            f"MqttConfig(host={self.host!r}, port={self.port!r}, "
            f"client_id={self.client_id!r}, keepalive={self.keepalive!r}, "
            f"username={self.username!r}, password={secret!r}, tls={self.tls!r}, "
            f"command_topic={self.command_topic!r}, "
            f"ack_topic_prefix={self.ack_topic_prefix!r})"
        )


@dataclass(frozen=True)
class VclientConfig:
    """Minimal configuration of the `vclient` adapters.

    Carries configuration fields only (executable path, optional daemon host and port,
    time budgets). Defines no command and no output translation: those follow from the
    actual `vclient` contract (see docs/design/c5-vclient-contract.md) and live in the
    adapters.
    """

    executable: str
    host: str | None = None
    port: int | None = None
    read_timeout_s: float = 5.0
    write_timeout_s: float = 5.0

    def __post_init__(self) -> None:
        _check_non_empty(self.executable, "executable")
        if self.host is not None:
            _check_non_empty(self.host, "host")
        if self.port is not None:
            _check_port(self.port, "port")
        _check_positive_finite(self.read_timeout_s, "read_timeout_s")
        _check_positive_finite(self.write_timeout_s, "write_timeout_s")
