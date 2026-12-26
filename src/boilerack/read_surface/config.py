"""Configuration of the MQTT read surface.

Implements §3.1 and §3.3 of the `c7-mqtt-read-contract.md` contract (an
`mqtt_prefix` parameter, contractual default `boiler`, normalised and validated
**when the configuration is constructed**, before any connection) as well as the
cadences of §7.4 (snapshot) and §9 (heartbeat).

Single authority for the prefix
    `boilerack.adapters.config.MqttConfig` is neither modified nor reused. It
    carries the broker connection and the topics of the transactional surface
    (`command_topic`, `ack_topic_prefix`); putting the read prefix there would
    create a second authority and reopen the namespace convergence debt recorded
    in §14, which is not for this lot to settle.

No complete topic is stored: every topic is derived from the prefix and a
contractual suffix through `build_topic` (§3.2).

Pure module: no clock, no network, no process, no state.
"""

from __future__ import annotations

from dataclasses import dataclass

from boilerack.read_surface.topics import normalize_prefix

__all__ = ["ReadSurfaceConfig"]

#: Contractual default for the prefix (§3.1), chosen to stay compatible with the
#: legacy consumer.
_DEFAULT_PREFIX = "boiler"

#: §7.4: the snapshot republication period **SHOULD** equal the smallest target
#: period of the surface, i.e. 30 s for the three temperatures (§4.2).
_DEFAULT_SNAPSHOT_PERIOD_S = 30

#: §9: configured cadence of the legacy heartbeat. The contract sets no normative
#: cadence for it; 30 s simply carries over the existing value.
_DEFAULT_HEARTBEAT_PERIOD_S = 30


def _check_period(value: int, field_label: str) -> int:
    """Require a strictly positive integer. Booleans are rejected explicitly."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_label} must be an integer: {value!r}")
    if value <= 0:
        raise ValueError(f"{field_label} must be strictly positive: {value!r}")
    return value


@dataclass(frozen=True)
class ReadSurfaceConfig:
    """Configuration of the read surface.

    `prefix` is normalised at construction and only the normalised form is kept:
    §3.3 requires that "the rejection **MUST** occur when the configuration is
    constructed, before any connection". Invalid input therefore raises
    `InvalidMqttTopic` here, never later.

    `snapshot_period_s`: snapshot republication period (§7.4). Its upper bound
    ("**MUST** be less than or equal to the smallest `fresh_max` of the surface")
    depends on the measurements actually injected into the publisher, which this
    configuration does not know. It is therefore checked in
    `ReadSurfacePublisher.__init__`, where both are available; only what is
    independent of the specs is checked here.

    `heartbeat_period_s`: heartbeat cadence (§9), or `None` to disable it. §9: "A
    producer **MAY** omit it if it documents the break." The contract sets no
    normative cadence; the default carries over the legacy one.
    """

    prefix: str = _DEFAULT_PREFIX
    snapshot_period_s: int = _DEFAULT_SNAPSHOT_PERIOD_S
    heartbeat_period_s: int | None = _DEFAULT_HEARTBEAT_PERIOD_S

    def __post_init__(self) -> None:
        # `normalize_prefix` already rejects non-text input, the empty string,
        # wildcards, control characters and a prefix starting with `$`. Those
        # checks are not duplicated here.
        object.__setattr__(self, "prefix", normalize_prefix(self.prefix))
        _check_period(self.snapshot_period_s, "snapshot_period_s")
        if self.heartbeat_period_s is not None:
            _check_period(self.heartbeat_period_s, "heartbeat_period_s")

    @property
    def heartbeat_enabled(self) -> bool:
        """True if the heartbeat must be published."""
        return self.heartbeat_period_s is not None
