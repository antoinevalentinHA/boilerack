# Configuration

Boilerack reads one TOML file, given by `--config`. No default location is searched.
Start from [`boilerack.example.toml`](boilerack.example.toml): only two values are required.

Unknown tables and keys are refused with a named error, so a typo never goes unnoticed.
Types are strict: `port = "1883"` is an error.

## `[mqtt]`

| Key | Default | |
|---|---|---|
| `host` | **required** | broker name or address, without `mqtt://` or port |
| `port` | `1883` | |
| `client_id` | `"boilerack"` | must be unique on the broker |
| `keepalive` | `60` | seconds |
| `username` | none | |
| `tls` | `false` | TLS with the system certificate store. Also set `port`, usually `8883`. A private authority must be added to the system store |

The password is never written in this file, and a `password` key is refused. Set the
environment variable `BOILERACK_MQTT_PASSWORD` instead. It is ignored without `username`.

## `[vclient]`

| Key | Default | |
|---|---|---|
| `executable` | **required** | path or name of `vclient`. If it is a script around it, end the script with `exec vclient "$@"`: otherwise a call that timed out may go on |
| `host` | none | `vcontrold` host, if remote |
| `port` | none | `vcontrold` port, if not the default of `vclient` |
| `read_timeout_s` | `5.0` | time allowed for one read, in seconds |

## `[read_surface]`

| Key | Default | |
|---|---|---|
| `prefix` | `"boiler"` | root of **all** topics, commands and verdicts included |
| `snapshot_period_s` | `30` | period of `bridge/telemetry_status`; at most 90 |
| `heartbeat_period_s` | `30` | period of `bridge/heartbeat`; `0` disables it |

Reading periods are fixed: 30 s for temperatures and burner, 60 s for setpoints and curve.

Neither period adds any traffic to the boiler. They do set how often Boilerack wakes up,
and therefore how soon it looks at a command: see
[how long a command takes](mqtt.md#how-long-a-command-takes).

## `[transaction_surface]`

| Key | Default | |
|---|---|---|
| `enabled` | `false` | **`true` lets MQTT commands write to the boiler** |

When it is `false`, Boilerack does not even subscribe to the command topic. Before opening
it, read [the command interface](mqtt.md#commands) and protect the topic with your
broker's access rules: whoever can publish there can change your boiler's settings.

## `[home_assistant]`

| Key | Default | |
|---|---|---|
| `discovery` | `false` | announce the readings through MQTT Discovery |
| `discovery_prefix` | `"homeassistant"` | must match the prefix set in Home Assistant |

Discovery announces readings only, never a writable entity. See
[Home Assistant](home-assistant.md).

## Exit codes

| Code | Meaning | Restarted by the systemd unit |
|---|---|---|
| `0` | normal stop, or `SIGTERM` | no |
| `130` | `SIGINT` (Ctrl-C) | no |
| `2` | wrong usage or invalid configuration | no |
| `1` | failure, with its traceback | yes, after 10 s |
