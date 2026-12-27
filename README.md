# Boilerack

[![CI](https://github.com/antoinevalentinHA/boilerack/actions/workflows/ci.yml/badge.svg)](https://github.com/antoinevalentinHA/boilerack/actions/workflows/ci.yml)

**Confirmed boiler commands over MQTT, for people who already run
[vcontrold](https://github.com/openv/vcontrold) on a Viessmann boiler.**

English · [Deutsch](docs/de/README.md)

Most bridges send a value to the boiler and hope. Boilerack answers one question for
every command: *did the boiler controller take it?* Each command carries an identifier and
an expiry date, and normally ends with a verdict:

```text
→ boiler/command              {"request_id":"6f0c…","role":"dhw_setpoint","value":50, …}
← boiler/ack/dhw_setpoint     {"request_id":"6f0c…","status":"accepted"}
← boiler/ack/dhw_setpoint     {"request_id":"6f0c…","status":"applied"}
```

`applied` means that the requested value was **read back** from the controller. Otherwise the
verdict is `rejected`, with a reason, or `timeout`, when nothing could be confirmed.

It also publishes ten readings with their freshness, so that a consumer can tell a current
value from an old one.

## Is it for you?

**Yes, if** you have a working `vcontrold`, and automations that must know whether a
command was carried out: Home Assistant, Node-RED, AppDaemon, your own scripts.

**Probably not, if:**

- you want a full set of Home Assistant entities, schedules or climate cards;
- you use the ViCare app with a Vitoconnect, or want no local hardware;
- your boiler belongs to the E3 generation, or has no Optolink interface.

Other projects do that better: see [Alternatives](docs/alternatives.md). It also explains
what Boilerack shares with them, and the one thing we did not find elsewhere.

## What has been proven, and on what

Boilerack has been the only writer of **one** real boiler since 4 September 2026:
Vitodens 200-W B2HB, controller VScotHO1 (`20CB`), protocol P300, heating circuit M1 and
domestic hot water. **No compatibility is claimed beyond that installation.**

It speaks to `vcontrold`, not to the boiler, so other models may work if their `vito.xml`
defines the [required commands](docs/evidence.md#requirements-on-vcontrold). Nobody has
reported on one yet. [Evidence](docs/evidence.md) separates what was observed on the real
boiler from what was only simulated or read in documents.

## Try it without a boiler

You need git, Python 3.11 or later with `venv` (on Debian or Raspberry Pi OS:
`apt install git python3-venv`) and an MQTT broker. A simulator stands in for `vclient`:

```sh
git clone https://github.com/antoinevalentinHA/boilerack
cd boilerack
python3 -m venv .venv && .venv/bin/pip install .

cat > demo.toml <<'EOF'
[mqtt]
host = "localhost"
client_id = "boilerack-demo"
[read_surface]
prefix = "boiler-demo"
[vclient]
executable = "examples/simulator/vclient"
EOF

.venv/bin/boilerack --config demo.toml
```

In another terminal: `mosquitto_sub -h localhost -t 'boiler-demo/#' -v`. If your broker asks
for a login, add `username` under `[mqtt]` and set `BOILERACK_MQTT_PASSWORD`.

The demonstration has its own prefix and client id on purpose: simulated values must never
appear among real ones. To erase what it leaves on the broker:
`mosquitto_sub -h localhost -t 'boiler-demo/#' --remove-retained -W 2`.

## Install

There is no published release yet: install from the repository. `pip install .` gives the
`boilerack` command; `install.py` sets up a systemd service with its own user.

**[Installation and operation](docs/operations.md)** covers both, with verification,
troubleshooting, updating and removal.

## Documentation

| | |
|---|---|
| [Installation and operation](docs/operations.md) | install, start, verify, troubleshoot, update |
| [Configuration](docs/configuration.md) | every key, its default and its limits |
| [Home Assistant](docs/home-assistant.md) | optional discovery, supervision, confirmed commands |
| [MQTT interface](docs/mqtt.md) | topics, payloads, verdicts, how to write a client |
| [Evidence and compatibility](docs/evidence.md) | what was proven, where, and what was not |
| [Alternatives](docs/alternatives.md) | neighbouring projects, and when to choose them |
| [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) | |
| [Design archive](docs/design/README.md) | the original contracts and field records, in French |

## Safety

- **Writing is off by default.** A fresh installation only reads. Opening the command path
  is one explicit line of configuration.
- Four values can be written, within fixed limits. Out-of-range values are refused, never
  adjusted.
- Boilerack never retries a write by itself, and does not write a command twice while it
  runs. A **retained** command, or one with a distant expiry date, can be executed again
  after a restart: [never send those](docs/mqtt.md#writing-a-correct-client).
- Boilerack does not replace any safety function of the boiler, and must never be the only
  thing that protects a house from frost.

## Architecture

```text
boiler ⇄ Optolink ⇄ vcontrold ⇄ vclient ⇄ Boilerack ⇄ MQTT broker ⇄ your automations
         └──────── you provide ────────┘
```

Boilerack runs `vclient` as a subprocess. It does not install, configure or replace
`vcontrold`, and it contains no comfort logic: no schedule, no arbitration.

## Licence and trademarks

MIT, see [LICENSE](LICENSE). Independent project, neither affiliated with nor endorsed by
Viessmann. Viessmann, Vitodens, Vitoconnect, ViCare and Optolink are trademarks of their
respective owners, named here for identification only. Boilerack calls `vclient` without
redistributing it or deriving from it.
