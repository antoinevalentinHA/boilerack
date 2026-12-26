# MQTT interface

This page is all you need to write a client. Topics are shown with the default prefix,
`boiler`. If `[read_surface] prefix` is `heating/main`, every topic below starts with
`heating/main`.

## Readings

QoS 1, retained. The payload is a plain decimal number such as `41.5`. A value is published
after each **successful** read; a failed read publishes nothing, and the retained value
stays as it was.

| Topic | `vcontrold` command | Period |
|---|---|---|
| `boiler/telemetry/temperatures/outdoor` | `getTempA` | 30 s |
| `boiler/telemetry/temperatures/supply` | `getTempKist` | 30 s |
| `boiler/telemetry/temperatures/dhw` | `getTempWWist` | 30 s |
| `boiler/telemetry/burner/modulation` | `getBrennerStatus` | 30 s |
| `boiler/telemetry/burner/state` | `getBrennerStatus`: `1.0` if above zero, else `0.0` | 30 s |
| `boiler/telemetry/dhw/setpoint` | `getTempWWsoll` | 60 s |
| `boiler/telemetry/heating/setpoint` | `getTempRaumNorSollM1` | 60 s |
| `boiler/telemetry/heating/reduced_reference` | `getTempRaumRedSollM1` | 60 s |
| `boiler/telemetry/heating/curve/slope` | `getNeigungM1` | 60 s |
| `boiler/telemetry/heating/curve/shift` | `getNiveauM1` | 60 s |

Temperatures are in °C. The unit of `burner/modulation` has **not** been established; it is
often displayed as a percentage, but we have no evidence for it.

Compare numbers as numbers: test `value > 0`, not `value == "1"`.

## Is a value current?

A retained value says nothing about its age. Three topics do.

**`boiler/bridge/online`** (QoS 1, retained): `online` or `offline`. The broker publishes
`offline` by itself if Boilerack disappears.

**`boiler/bridge/telemetry_status`** (QoS 1, retained), at least every `snapshot_period_s`:

```json
{
  "schema": 1,
  "ts": "2026-09-05T08:00:30.123456Z",
  "chain": {"status": "degraded", "cause": "timeout"},
  "measurements": {
    "dhw_setpoint": {
      "has_value": true, "fresh": true, "last_success": "2026-09-05T08:00:01.000000Z",
      "age_s": 29.1, "last_result": "ok"
    }
  }
}
```

- `chain.status` is `ok` when every read of the last cycle succeeded, `degraded` when some
  failed, and `unavailable` when all failed or none was attempted yet. `cause` is one of
  `daemon_unreachable`, `unknown_command`, `timeout`, `unusable_output`, `transport_error`,
  or `null`.
- `fresh` is true while the last successful read is younger than three reading periods.
- Check the age of `ts` as well. It is retained, so it outlives a Boilerack that hangs.

**`boiler/bridge/heartbeat`** (QoS 0, not retained): `{"ts": "…"}`. Receiving one proves
that the main loop is running now.

## Commands

> Nothing in this section is active unless `[transaction_surface] enabled = true`.

Publish on `boiler/command`, QoS 1, **never retained**, with exactly these six fields:

```json
{
  "request_id": "6f0c1c1e-3f0a-4c55-9a53-0f6f4f3b2a10",
  "ts": "2026-09-05T08:00:00Z",
  "expires_at": "2026-09-05T08:01:00Z",
  "source": "my-client",
  "role": "dhw_setpoint",
  "value": 50
}
```

- `request_id`: a **new** random UUID (version 4), in lower case, for every command.
- `ts`, `expires_at`: ISO 8601 with a time zone. An expired command is refused, never
  written, even if it expires while waiting. Both clocks must therefore agree: use NTP.
- `source`: free text that identifies the sender.

| `role` | Range | Step | Writes with |
|---|---|---|---|
| `dhw_setpoint` | 10 to 60 °C | 1 | `setTempWWsoll` |
| `heating_setpoint` | 5 to 30 °C | 1 | `setTempRaumNorSollM1` |
| `heating_curve_shift` | −13 to 40 | 1 | `setNiveauM1` |
| `heating_curve_slope` | 0.2 to 3.5 | 0.1 | `setNeigungM1` |

These limits are Boilerack's own, inherited from the bridge it replaced. They are not
limits given by the manufacturer; your boiler may have narrower ones.

### Verdicts

Published on `boiler/ack/<role>`, or `boiler/ack/_unknown` if the message has no readable
role. QoS 1, **not retained**: subscribe before you publish.

| `status` | | Meaning |
|---|---|---|
| `accepted` | interim | understood and queued; nothing has been written yet |
| `applied` | final | written, then read back with the requested value |
| `timeout` | final | written, or possibly written, but **not confirmed** within about 5 s |
| `rejected` | final | see `reason` |

```json
{"reason":"invalid_step","reason_class":"permanent","request_id":"6f0c…","status":"rejected"}
```

| `reason` | `reason_class` | |
|---|---|---|
| `invalid_payload` | `permanent` | not JSON, missing or extra field, invalid id or date |
| `invalid_type` | `permanent` | `value` is not a number |
| `invalid_value_non_finite` | `permanent` | NaN, infinite, or too large |
| `invalid_value_out_of_range` | `permanent` | outside the limits above |
| `invalid_step` | `permanent` | between two steps, such as `50.5` |
| `unsupported_role` | `permanent` | unknown or read-only role |
| `expired` | `temporal` | received or reached too late |
| `queue_full` | `transient` | too many commands waiting (not expected in practice) |
| `bridge_unavailable` | `transient` | the MQTT link failed before the write |

What `applied` does not say: that the house or the water will reach that temperature, or
that nobody changed the value afterwards.

### How long a command takes

Boilerack is single-threaded. It handles **one command each time it wakes up**, after any
reading that is due, and it wakes up only when something is due. With the default periods
a command can wait up to about 30 seconds before `accepted`.

If you use commands, set a shorter heartbeat. It costs one small MQTT message each time and
adds no traffic to the boiler:

```toml
[read_surface]
heartbeat_period_s = 5
```

Measured with the simulator: 27 s to `applied` with the defaults for a command sent just
after a cycle, 1 s with `heartbeat_period_s = 2`. On a real boiler, add the readings that
are due, one second or more each.

Then choose durations in this order:

1. **expiry**: longer than the longest wait you accept, but no more than about 60 s;
2. **your own waiting time**: longer than the expiry plus about 20 s. If no verdict has
   come by then, the command can no longer be written later without your knowing.

### Writing a correct client

1. Send only if `online`, `chain.status` is `ok`, the status is recent and the role is
   `fresh`.
2. Wait for a final verdict **with your own `request_id`**. Others may be using the topic.
3. Treat *no verdict* as a case of its own, distinct from `timeout`.
4. Do not retry `rejected` with class `permanent`: the answer will be the same.
5. After `timeout` or no verdict, read the value before deciding. If you retry, do it once,
   after a pause, with a new `request_id` and the value you want **now**, not the old one.
6. Keep a single writer per role. Boilerack does not arbitrate between two of them, and
   cannot see changes made at the boiler or through ViCare until the next reading.

Sending the same `request_id` again does not write again: the verdict is repeated. Boilerack
remembers a verdict for 60 seconds, and forgets everything when it restarts. Beyond that,
only the expiry date prevents a second write: do not set it further than about a minute.

At most 16 messages can wait. Beyond that they are dropped, with a line in the log and
**no verdict**.

## Stability

Topics, payload fields, statuses, reasons, configuration keys and exit codes are the public
interface. From version 0.1.0, an incompatible change is announced in the
[changelog](../CHANGELOG.md) and increases the minor version until 1.0.
Log messages are not part of it.
