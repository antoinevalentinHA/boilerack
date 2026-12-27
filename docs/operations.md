# Installation and operation

## Before you start

- `vcontrold` is running and can read your boiler. Boilerack does not install or configure
  it: see the [openv wiki](https://github.com/openv/openv/wiki).
- `vclient -h localhost -p 3002 -J -c getTempA` returns JSON containing a value.
- Your `vito.xml` defines the [required commands](evidence.md#requirements-on-vcontrold).
- You have an MQTT broker and its credentials.
- The machine that has `vclient` offers Python 3.11 or later: Raspberry Pi OS 12
  (Bookworm) or later; version 11 is too old. Install the tools with
  `sudo apt install git python3-venv`.
- That machine has Internet access during installation **and updates**: `pip` downloads
  what it needs.

## Install the command only

No privileges needed. Suitable for a trial or for your own service manager.

```sh
git clone https://github.com/antoinevalentinHA/boilerack && cd boilerack
python3 -m venv .venv && .venv/bin/pip install .
cp docs/boilerack.example.toml boilerack.toml    # then edit it
.venv/bin/boilerack --config boilerack.toml
```

## Install as a systemd service

For Linux with systemd. As root, from the checkout:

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

Expect `boiler/bridge/online online` at once, then the ten readings one after the other: two
to four seconds each on a real boiler, so up to half a minute. In
`boiler/bridge/telemetry_status`, every measurement must then have `"last_result":"ok"`.

## Open the command path

Only when the readings have been right for a while, and after comparing them with the
boiler's display.

Read [the command interface](mqtt.md#commands) first, in particular the warning about units
and limits. The configuration opens the four values together: there is no switch per value.

1. Make sure nothing else writes to the boiler automatically.
2. Restrict who can publish on `boiler/command`: `allow_anonymous false`, one account per
   program, and access rules. With Mosquitto, in the file named by `acl_file`:

   ```text
   user boilerack
   topic readwrite boiler/#
   # only if you use Discovery:
   topic write homeassistant/#

   user homeassistant
   topic readwrite #
   ```

   **As soon as an ACL file exists, accounts it does not list lose all access.** Add your
   other programs (Zigbee2MQTT, Tasmota devices...) before restarting the broker.

3. Synchronise the clocks (NTP) of Boilerack and of its clients.
4. Set `[transaction_surface] enabled = true` and, preferably, `heartbeat_period_s = 5`.
5. Restart. The log says `command path OPEN`.
6. **Test each value separately**, at a moment when no heat is demanded. Note the current
   value first. Then change it by one step, for example the hot water setpoint from 50 to 51:

   ```sh
   B="-h <broker> -u <user> -P <password>"
   mosquitto_sub $B -t 'boiler/ack/#' -v &
   mosquitto_pub $B -q 1 -t boiler/command -m "{
     \"request_id\": \"$(cat /proc/sys/kernel/random/uuid)\",
     \"ts\": \"$(date -u +%FT%TZ)\",
     \"expires_at\": \"$(date -u -d '+60 sec' +%FT%TZ)\",
     \"source\": \"first-test\", \"role\": \"dhw_setpoint\", \"value\": 51 }"
   ```

   Never add `-r` (retain). On `applied`, check the boiler's own display, then restore the
   noted value in the same way. On `timeout`, **stop**: read the display, do not repeat, and
   do not use that value from an automation until you know why.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| exit status `2`, no restart | invalid or missing configuration: the log names the key |
| exit status `1`, restarts every 10 s | failure, with its traceback. At startup, usually an unreachable broker, or `tls = true` with the port of the unencrypted service |
| `MQTT connection failed reason=Not authorized` | user name or password. Boilerack keeps trying |
| connected and disconnected every second | another program uses the same `client_id` |
| `read failed ... launch failed (FileNotFoundError)` | wrong `executable`. The service has a short `PATH`: give the full path |
| `read failed ... unusable_output` | a `vclient` without `-J`, or an unexpected answer |
| `read failed ... unknown_command` | the command is missing from your `vito.xml` |
| `read failed ... daemon_unreachable` | `vcontrold` is stopped, or at another host or port |
| `bridge/online` is `offline` or missing | Boilerack is stopped, or cannot reach the broker |
| `online`, but no reading succeeds | try `vclient` by hand, **as the user `boilerack`** |
| `MQTT publication refused` in the log | the link to the broker is down: see below |
| commands get no answer at all | the command path is closed, or the topic prefix differs |
| commands answered `expired` | clocks differ, or the expiry is too short: [how long a command takes](mqtt.md#how-long-a-command-takes) |
| commands answered `timeout` | not confirmed: look at the next reading, and see [what it means](mqtt.md#verdicts) |

The log has one line each time a reading starts or stops failing, and one line per verdict.

**After an interruption**, Boilerack reconnects to the broker by itself, but it may wait up to
two minutes between attempts. It then sends everything it could not send in the meantime, old
readings included, and this backlog occupies memory: about 100 MB per day of interruption.
Reading resumes by itself when `vcontrold` returns.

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

The virtual environment is **deleted, then rebuilt**. If the download fails, the running
service continues but could not restart: run the installation again. To be able to go back at
once, and without network, first keep a copy: `cp -a /opt/boilerack /opt/boilerack.previous`.

The unit is replaced as well; the configuration, the secret and your
systemd drop-ins are kept. Put your own changes to the unit in a drop-in
(`systemctl edit boilerack.service`), never in the unit itself.

To go back, stop the service, put the copy back in `/opt/boilerack`, and start it. Without a
copy, check out the previous version and run the same three commands. A previous version may
refuse a table added since: see the [changelog](../CHANGELOG.md).

## Uninstall

```sh
systemctl disable --now boilerack.service
python3 install.py uninstall --root / --allow-system-acts
systemctl daemon-reload
```

`/etc/boilerack`, the user and the group are kept: remove them yourself if you wish. Stopping
Boilerack leaves the last written values in the boiler. The last readings also stay on the
broker; to erase them, once Boilerack is stopped:

```sh
mosquitto_sub -h <broker> -t 'boiler/#' --remove-retained -W 5
```

A stop normally takes a few seconds, 45 at most while `vclient` hangs. If the broker no longer
answers, it can exceed the 90 seconds allowed by the unit: systemd then kills the process and
marks the service as failed, without consequence for the boiler.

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
