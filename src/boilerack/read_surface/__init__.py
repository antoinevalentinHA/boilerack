"""MQTT read surface.

Implements `c7-mqtt-read-contract.md`:

- **C7-C1**: topic construction (§3.2 to §3.4) and scalar payload serialisation
  (§4.5);
- **C7-C2**: declaration of the ten measurements (§4.2), read state (§6.5),
  freshness policy (§7.2, §7.3), cycle completion and chain status (§8.2),
  `bridge/telemetry_status` snapshot (§6.2, §6.6);
- **C7-C3A**: prefix configuration (§3.1, §3.3), MQTT will, `bridge/online`
  presence and startup snapshot (§5, §7.3);
- **C7-C3B**: reading of due measurements, scalar publication (§4.4, §4.5),
  per-measurement ordering (§4.6), cycle completion (§8.2), deadlines and
  periodic snapshot republication (§7.2, §7.4), heartbeat (§9).

The C7-C1 and C7-C2 modules are **pure**: no process, no socket, no MQTT client,
no `vclient` reader. `publisher` is the only module in the package that talks to
an MQTT client and a reader, both **injected** and never constructed here. The
clock is always injected; no system clock is read. There is no loop, no thread
and no sleep: the caller drives.

No scalar value is retained: it goes from the `ReadResult` to the payload without
passing through the state, which is a **projection of outcomes**. See `state.py`
and docs/design/c7c2-read-surface-state.md.

Deliberately absent from this package: any composition root, CLI, service,
reconnection policy or write path.
"""

from __future__ import annotations

from boilerack.read_surface.config import ReadSurfaceConfig
from boilerack.read_surface.measurements import (
    V1_MEASUREMENTS,
    MeasurementSpec,
    default_fresh_max,
)
from boilerack.read_surface.publisher import MeasurementReader, ReadSurfacePublisher
from boilerack.read_surface.payload import format_scalar
from boilerack.read_surface.snapshot import (
    PublicResult,
    build_snapshot,
    snapshot_to_json,
)
from boilerack.read_surface.state import (
    ChainStatus,
    MeasurementState,
    ReadSurfaceState,
    complete_cycle,
    record_result,
)
from boilerack.read_surface.topics import (
    BRIDGE_SUFFIXES,
    TELEMETRY_SUFFIXES,
    V1_SUFFIXES,
    InvalidMqttTopic,
    build_topic,
    normalize_prefix,
)

__all__ = [
    # C7-C1: topics
    "InvalidMqttTopic",
    "normalize_prefix",
    "build_topic",
    "TELEMETRY_SUFFIXES",
    "BRIDGE_SUFFIXES",
    "V1_SUFFIXES",
    # C7-C1: payload
    "format_scalar",
    # C7-C2: declaration
    "MeasurementSpec",
    "default_fresh_max",
    "V1_MEASUREMENTS",
    # C7-C2: state and cycles
    "MeasurementState",
    "ReadSurfaceState",
    "ChainStatus",
    "record_result",
    "complete_cycle",
    # C7-C2: snapshot
    "PublicResult",
    "build_snapshot",
    "snapshot_to_json",
    # C7-C3A/B: configuration, presence and publisher
    "ReadSurfaceConfig",
    "MeasurementReader",
    "ReadSurfacePublisher",
]
