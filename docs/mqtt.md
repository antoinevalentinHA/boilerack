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
`offline` by itself if it loses Boilerack. It cannot if the broker itself was killed at the
same time: an old `online` may then remain, so check the date below too.

**`boiler/bridge/telemetry_status`** (QoS 1, retained), after every reading and normally at
least every `snapshot_period_s`. When `vclient` hangs, one cycle can last up to 45 seconds
without any message:

```json
{
  "schema": 1,
  "ts": "2026-09-05T08:00:30Z",
  "chain": {"status": "degraded", "cause": "timeout"},
  "measurements": {
    "dhw_setpoint": {
      "has_value": true, "fresh": true, "last_success": "2026-09-05T08:00:01Z",
      "age_s": 29, "last_result": "ok"
    }
  }
}
```

- `last_result` is `ok`, `timeout`, `daemon_unreachable`, `unusable_output`,
  `unsupported_command`, `transport_error`, or `null` before the first attempt.
- `fresh` is true while the last successful read is younger than three reading periods.
  **To know whether a reading is failing, use these two**, not `chain`.
- `chain` describes only the readings of the **last cycle**, which may be a single one:
  `ok` if all succeeded, `degraded` if some failed, `unavailable` if all failed or none was
  attempted yet. One command missing from `vito.xml` makes it alternate between `ok` and
  the others, `ok` most of the time. `cause` is a value of `last_result`, or `null`.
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
- `ts`, `expires_at`: ISO 8601 with a time zone. Boilerack does not start writing a command
  that has expired, even while waiting. Both clocks must therefore agree: use NTP.
- `source`: free text that identifies the sender.

| `role` | Range | Step | Writes with |
|---|---|---|---|
| `dhw_setpoint` | 10 to 60 °C | 1 | `setTempWWsoll` |
| `heating_setpoint` | 5 to 30 °C | 1 | `setTempRaumNorSollM1` |
| `heating_curve_shift` | −13 to 40 | 1 | `setNiveauM1` |
| `heating_curve_slope` | 0.2 to 3.5 | 0.1 | `setNeigungM1` |

These limits are Boilerack's own, inherited from the bridge it replaced. They are not
limits given by the manufacturer; your boiler may have narrower ones.

> **Within these limits, a value can still be harmful to your installation.** A high curve
> can send water too hot for underfloor heating. A high hot water setpoint can scald, a low
> one raises hygiene questions. Impose your own, narrower limits in your client.
>
> If a reading is ten times too large or too small, or never falls on the step above, your
> controller uses another unit: **do not enable writing**.

### Verdicts

Published on `boiler/ack/<role>`, or `boiler/ack/_unknown` if the message has no role that
can form a topic. QoS 1, **not retained**: subscribe before you publish.

| `status` | | Meaning |
|---|---|---|
| `accepted` | interim | understood and queued; nothing has been written yet |
| `applied` | final | after the write, the value read back **is** the requested one |
| `timeout` | final | **not confirmed**. The value may have been written, or not, or may still be: see below |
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
| `unsupported_command` | `permanent` | reserved; never sent today |

A final verdict comes 3 to 15 seconds after `accepted`. When `vcontrold` is stopped, the
verdict is `timeout`, not `bridge_unavailable`: Boilerack cannot be sure that nothing left.

What `applied` does not say: that this command changed the value, if it was already the
right one; that the house or the water will reach that temperature; that nobody changed the
value afterwards.

> **After `timeout`, the write can still happen.** Boilerack stops waiting for `vclient`
> after 5 seconds, but `vcontrold` may already hold the command, and it executes it when the
> link becomes free. This was reproduced with the real `vcontrold`: with another client
> occupying the link, a write took place 42 seconds after the `timeout` verdict, and after
> the expiry date. Do not let other programs hold a connection to `vcontrold`, and read the
> value again before sending another one.

### How long a command takes

Boilerack is single-threaded, like the link to the boiler. It handles **one command each time
it wakes up**, after any reading that is due, and it wakes up only when something is due.

| One command at a time, reads of 2 to 3 s | `accepted`: median, 95 % | verdict: median, 95 %, longest |
|---|---|---|
| default heartbeat, 30 s | 3 s, 9 s | 7 to 8 s, 14 s, 20 s |
| `heartbeat_period_s = 5` | 2 s, 6 s | 7 to 8 s, 12 s, 14 s |

These figures come from a simulation using the durations measured on the reference boiler,
where three recorded commands took 1.0, 4.3 and 4.6 s to be accepted. Expect up to 30 s
with a very fast `vclient`, and 45 s when `vcontrold` no longer answers. If you use
commands, set a shorter heartbeat. It costs one small MQTT message each time and adds no
traffic to the boiler:

```toml
[read_surface]
heartbeat_period_s = 5
```

**Send one command, wait for its verdict, then send the next.** Commands sent together wait
for each other, about 5 to 7 seconds each: with an expiry of 15 s, a third to a half of
three simultaneous commands expired in the simulation, and a shorter heartbeat hardly helps.

Then choose durations in this order:

1. **expiry**: longer than the longest wait you accept, but no more than about 60 s;
2. **your own waiting time**: longer than the expiry plus about 20 s. After that, Boilerack
   itself will no longer start the write.

### Writing a correct client

1. **Never publish a command as retained**, and never with an expiry date more than about a
   minute away. After a restart, Boilerack would take it for a new one and write it again.
2. Send only if `online`, the status is recent, and the role is `fresh` with `last_result`
   equal to `ok`.
3. Wait for a final verdict **with your own `request_id`**. Others may be using the topic.
4. Treat *no verdict* as a case of its own, distinct from `timeout`.
5. Do not retry `rejected` with class `permanent`: the answer will be the same.
6. After `timeout` or no verdict, read the value before deciding. If you retry, do it once,
   after a pause, with a new `request_id` and the value you want **now**, not the old one.
7. Keep a single writer per role. Boilerack does not arbitrate between two of them, and
   cannot see changes made at the boiler or through ViCare until the next reading.

Sending the same `request_id` again does not write again: the verdict is repeated. This
holds for 60 seconds and until Boilerack restarts. Beyond that, a command that has not
expired is written again.

At most 16 messages can wait. Beyond that they are dropped, with a line in the log and
**no verdict**.

## Stability

Topics, payload fields, statuses, reasons, configuration keys and exit codes are the public
interface. From version 0.1.0, an incompatible change is announced in the
[changelog](../CHANGELOG.md) and increases the minor version until 1.0.
Log messages are not part of it.
