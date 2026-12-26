# Home Assistant

Boilerack is not a Home Assistant integration: it speaks plain MQTT, and Home Assistant is
one possible client. Nothing here is required, and the three parts are independent.

| | What you get | Writes to the boiler |
|---|---|---|
| [Discovery](#1-readings-through-mqtt-discovery) | the readings as entities, with no YAML | never |
| [Supervision package](#2-supervision) | a "ready" sensor, the cause of a fault, an alert | never |
| [Command package](#3-confirmed-commands) | one script and four sliders, with the verdict | **yes** |

You need the MQTT integration, connected to the same broker as Boilerack.

**Status of these files.** They were run in Home Assistant 2026.2.3 against Boilerack and a
*simulated* `vclient`: entities, the four writes, refusals, an unconfirmed write,
simultaneous calls, stopping and restarting Boilerack. They have not been run as they are
against a real boiler. The mechanism (guard, correlated verdict) comes from the
maintainer's own Home Assistant configuration,
[Arsenal](https://github.com/antoinevalentinHA/arsenal) (in French), which has driven the
reference boiler since September 2026.

## 1. Readings through MQTT Discovery

In `boilerack.toml`, then restart Boilerack:

```toml
[home_assistant]
discovery = true
```

A *Boilerack* device appears with the ten readings and two diagnostic entities, *Bridge* and
*Read chain*. A value becomes *unavailable* when it stops being refreshed.

Discovery is off by default and only adds messages under `homeassistant/`. It changes no
other topic, never announces a writable entity and does not open the command path.
Burner modulation has no unit, because its unit has not been established.

To remove the entities, set `discovery = false`, restart, then delete the retained messages.
For the default prefix:

```sh
mosquitto_sub -h <broker> -t 'homeassistant/+/boilerack_boiler/+/config' \
  --remove-retained -W 5
```

## 2. Supervision

Copy [`boilerack_monitoring.yaml`](../examples/home-assistant/boilerack_monitoring.yaml) to
the `packages` folder of your Home Assistant configuration, and enable packages if needed:

```yaml
homeassistant:
  packages: !include_dir_named packages
```

| Entity | Meaning |
|---|---|
| `binary_sensor.boilerack_ready` | everything needed before sending a command is true |
| `binary_sensor.boilerack_online` | Boilerack is connected to the broker |
| `binary_sensor.boilerack_alive` | heartbeats are arriving: the main loop is running |
| `sensor.boilerack_status` | `ok`, `degraded` or `unavailable`, with every freshness as an attribute |
| `sensor.boilerack_chain_cause` | why the chain is not `ok` |

A notification appears when a fault lasts, and disappears when it ends.

`sensor.boilerack_status` changes at every snapshot. You may want to exclude it from the
recorder.

### Reading a fault

| You see | Look at |
|---|---|
| online `off` | the Boilerack service, then the broker |
| online `on`, alive `off` | Boilerack is stuck or in a long operation: its log |
| status `unavailable` or `degraded` | the cause, then `vcontrold`, then the Optolink head |
| everything `on`, ready `off` | the clocks: they differ by more than 90 seconds |

Boilerack reconnects to the broker, and resumes reading when `vcontrold` returns, without
being restarted.

## 3. Confirmed commands

> **This writes to your boiler.** Read [the command interface](mqtt.md#commands) first.

Prerequisites:

1. the supervision package above;
2. in `boilerack.toml`:

   ```toml
   [read_surface]
   heartbeat_period_s = 5      # commands start sooner

   [transaction_surface]
   enabled = true
   ```

3. clocks synchronised by NTP on both machines;
4. access rules on your broker, so that only Home Assistant can publish on
   `boiler/command`;
5. **no other automatic writer**: another bridge, a schedule in ViCare, a second automation.

Copy [`boilerack_commands.yaml`](../examples/home-assistant/boilerack_commands.yaml) next to
the first file. Remove the roles you do not want to write.

You get four sliders and one script, usable in your automations:

```yaml
- action: script.boilerack_set
  data:
    role: dhw_setpoint
    value: 50
  response_variable: result
- if: "{{ result.status != 'applied' }}"
  then:
    - action: notify.persistent_notification
      data:
        message: "Hot water setpoint: {{ result.status }} {{ result.reason }}"
```

| `result.status` | Meaning | What to do |
|---|---|---|
| `applied` | read back from the controller | nothing |
| `rejected` | refused, see `result.reason` | fix the value; do not repeat it |
| `timeout` | written, not confirmed | look at the next reading, then decide |
| `no_verdict` | no answer within 90 s | look at Boilerack; the command has expired |
| `not_sent` | Boilerack was not ready | wait for `binary_sensor.boilerack_ready` |

### Retrying

The script never retries. If an automation should, these rules have served the reference
installation well:

- once only, and only after `timeout` or `no_verdict`, never after `rejected`;
- after about 30 seconds, and only if `binary_sensor.boilerack_ready` is `on`;
- with the value wanted *at that moment*, through the same decision as the first time;
- cancelled if a newer command was sent meanwhile;
- not for the heating curve: a failure there deserves a look.

### Writing often

We do not know how many writes the controller's memory withstands. Write when a value must
change, not at every run of an automation, and do not use a setpoint as a fast regulator.
