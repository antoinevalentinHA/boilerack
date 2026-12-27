"""Concrete technical adapters of the bridge (lot C4).

This package connects the abstract boundaries of C2 (`MqttClient`, `VClient`) to
real implementations:

- `MqttConfig` / `VclientConfig`: immutable, validated configuration models;
- `PahoMqttClient`: real MQTT adapter built on Paho MQTT v2;
- `ProcessRunner` / `SubprocessRunner` / `ProcessResult`: generic, injectable
  boundary around a bounded subprocess, with no `vclient` dialect;
- `VClientCliReader` (C6): runs `vclient -J` and classifies the outcome using only
  the signatures characterised in C5.

`VClientCliReader` is deliberately read-only: it exposes no `write` method, does not
satisfy the full `VClient` protocol, and so cannot be plugged into the transactional
engine. See docs/design/c6-vclient-read-adapter.md.

The write side was added by W4-B in `boilerack.adapters.vclient_write`. It is not
re-exported here: `boilerack.lifecycle` imports it lazily, and only when the
transactional surface is enabled.
"""

from __future__ import annotations

from boilerack.adapters.config import MqttConfig, VclientConfig
from boilerack.adapters.mqtt_paho import PahoLike, PahoMqttClient
from boilerack.adapters.process_runner import (
    ProcessResult,
    ProcessRunner,
    SubprocessRunner,
)
from boilerack.adapters.vclient_cli import InvalidCommandName, VClientCliReader

__all__ = [
    "MqttConfig",
    "VclientConfig",
    "PahoMqttClient",
    "PahoLike",
    "ProcessResult",
    "ProcessRunner",
    "SubprocessRunner",
    "VClientCliReader",
    "InvalidCommandName",
]
