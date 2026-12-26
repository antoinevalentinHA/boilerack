# Installation and operation

## Before you start

- `vcontrold` is running and can read your boiler. Boilerack does not install or configure
  it: see the [openv wiki](https://github.com/openv/openv/wiki).
- `vclient -h localhost -p 3002 -J -c getTempA` returns JSON containing a value.
- Your `vito.xml` defines the [required commands](evidence.md#requirements-on-vcontrold).
- You have an MQTT broker, and Python 3.11 or later on the machine that has `vclient`.

## Install the command only

No privileges needed. Suitable for a trial or for your own service manager.

```sh
git clone https://github.com/antoinevalentinHA/boilerack && cd boilerack
python3 -m venv .venv && .venv/bin/pip install .
cp docs/boilerack.example.toml boilerack.toml    # then edit it
.venv/bin/boilerack --config boilerack.toml
```

## Install as a systemd service

For Linux with systemd (exercised on Raspberry Pi OS). As root, from the checkout:

```sh
python3 install.py install --checkout "$PWD" --root / --allow-system-acts
```

This creates the user and group `boilerack`, a virtual environment in `/opt/boilerack/venv`,
the unit `/etc/systemd/system/boilerack.service` and, **only if they are missing**:

| File | Content | Mode |
|---|---|---|
| `/etc/boilerack/boilerack.toml` | the example configuration, to be edited | `0640 root:boilerack` |
| `/etc/boilerack/boilerack.env` | `BOILERACK_MQTT_PASSWORD=...` | `0640 root:boilerack` |

The `.env` file must exist even if it stays empty. The installer never starts anything. Edit
the [configuration](configuration.md), then:

```sh
systemctl daemon-reload
systemctl enable --now boilerack.service
```

## Verify

```sh
systemctl status boilerack.service       # active (running)
journalctl -u boilerack.service -f
mosquitto_sub -h <broker> -t 'boiler/#' -v
```

Expect `boiler/bridge/online online` at once, then the readings within a few seconds, then
`"chain":{"cause":null,"status":"ok"}` in `boiler/bridge/telemetry_status`.

## Open the command path

Only when the readings have been right for a while, and after comparing them with the
boiler's display.

1. Make sure nothing else writes to the boiler automatically.
2. Restrict who can publish on `boiler/command`. With Mosquitto, in the ACL file:

   ```text
   user boilerack
   topic readwrite boiler/#
   # only if you use Discovery:
   topic write homeassistant/#

   user homeassistant
   topic readwrite #
   ```

3. Synchronise the clocks (NTP) of Boilerack and of its clients.
4. Set `[transaction_surface] enabled = true` and, preferably, `heartbeat_period_s = 5`.
5. Restart, then send a first command that changes little and can be undone, such as a hot
   water setpoint one degree higher. Watch `boiler/ack/#`, check the boiler's display, and
   restore the original value.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| exit status `2`, no restart | invalid or missing configuration: the log names the key |
| exit status `1`, restarts every 10 s | failure, with its traceback. At startup, usually an unreachable broker |
| `bridge/online` is `offline` or missing | Boilerack is stopped, or cannot reach the broker |
| `online`, but chain `unavailable` | `vcontrold` is not answering: try `vclient` by hand, **as the user `boilerack`** |
| chain `degraded`, one role never `fresh` | that command is missing from your `vito.xml`, or your controller refuses it |
| `MQTT publication refused` in the log | the link to the broker is down; it is retried automatically |
| commands get no answer at all | the command path is closed, or the topic prefix differs |
| commands answered `expired` | clocks differ, or the expiry is too short: [how long a command takes](mqtt.md#how-long-a-command-takes) |
| commands answered `timeout` | written but not confirmed: look at the next reading |

More detail with `--log-level DEBUG`.

`vcontrold` serves one request at a time on the Optolink. Another program polling it heavily
will slow Boilerack down and may cause timeouts.

## Update

Note the version or commit you are running, so that you can return to it. Then, from the
updated checkout:

```sh
python3 install.py install --checkout "$PWD" --root / --allow-system-acts
systemctl daemon-reload
systemctl restart boilerack.service
```

The virtual environment and the unit are replaced; the configuration, the secret and your
systemd drop-ins are kept. Put your own changes to the unit in a drop-in
(`systemctl edit boilerack.service`), never in the unit itself.

To go back, check out the previous version and run the same three commands.

## Uninstall

```sh
systemctl disable --now boilerack.service
python3 install.py uninstall --root / --allow-system-acts
systemctl daemon-reload
```

`/etc/boilerack`, the user and the group are kept: remove them yourself if you wish. Stopping
Boilerack leaves the last written values in the boiler.

## Only one writer

If another bridge on the same machine can write to the boiler, make systemd prevent both
from running together, with a drop-in such as
`/etc/systemd/system/boilerack.service.d/10-exclusion.conf`:

```ini
[Unit]
Conflicts=the-other-bridge.service
```

The reference installation does this with the bridge Boilerack replaced:
[migration from boiler-bridge](migration-from-boiler-bridge.md).
