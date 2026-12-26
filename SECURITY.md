# Security

Boilerack can change the settings of a heating appliance. Please report a vulnerability
**privately**, through
[GitHub's private reporting](https://github.com/antoinevalentinHA/boilerack/security/advisories/new),
and not in a public issue. If that page is not available, open an issue that only asks for a
private contact, without details. This is a one-person project: expect an answer within days, not
hours.

Only the latest version is maintained.

## What to protect

- **The command topic.** MQTT carries no proof of who sent a message. Anyone who can publish
  on `<prefix>/command` can change four settings, within Boilerack's limits. Use
  authentication and access rules on the broker, and TLS outside a trusted network.
- **The broker and `vcontrold` must not be reachable from the Internet.** `vcontrold` accepts
  commands without authentication, and without Boilerack's limits.
- **The password** belongs in the environment variable `BOILERACK_MQTT_PASSWORD`, supplied by
  `/etc/boilerack/boilerack.env` with the packaged service. It is never logged.

- **Large messages.** Boilerack does not limit the size of a command. If others can publish on
  the broker, set `message_size_limit` in Mosquitto.

If you do not need to write, leave `[transaction_surface]` closed: this is the default.
