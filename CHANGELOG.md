# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com). Versions follow
[semantic versioning](https://semver.org), as described in
[docs/releasing.md](docs/releasing.md).

## 0.1.0 - unreleased

**Going back to the previous code**: remove the table `[home_assistant]` from
`boilerack.toml` first, even if it says `false`. The previous code refuses it.

First version intended for people other than its author. The previous code, never released,
has been running on the reference boiler since 4 September 2026.

### Unchanged

MQTT topics, payloads, statuses and reasons; configuration keys and defaults; environment
variables; exit codes; systemd directives; options of `boilerack` and `install.py`. An
existing `boilerack.toml` works as it is.

### Added

- Optional MQTT Discovery for the readings (`[home_assistant] discovery`), off by default.
- Home Assistant packages for supervision and confirmed commands.
- A `vclient` simulator, to try everything without a boiler.
- Documentation in English, and a user guide in German.

### Changed

- English is the project language: code, comments, log and error messages. Anything that
  searched the logs for French text must be adapted.
- `install.py` displays English messages. The names of its Python functions were translated
  too; it is a script, not a module to import.

### Deprecated

- The French names of the Python package still work, with a `DeprecationWarning`:
  `lifecycle.SIGNALS_SURVEILLES`, `CODE_ARRET_NORMAL`, `CODE_INTERRUPTION` and
  `resultat_logique`; `SignalStop.signaux_ignores`; `TransactionSurface.admettre_un` and
  `executer_un`; the parameters `chemin`, `surveilles` and `repertoire`. They will be
  removed in 0.3.0 at the earliest. Two uses are not covered: `from boilerack.lifecycle
  import *` no longer brings the former names, and a subclass of `TransactionSurface` must
  override the new method names.

### Fixed

- With the command path open, a rejected command whose `role` contained a control character
  or too many `/` made the broker close the connection, again at each reconnection: no more
  readings or commands until a manual restart. It is now answered on `ack/_unknown`, and so
  is a role containing `+` or `#`, which got no answer.
- With the command path open, a malformed command (a number of several hundred digits, or a
  deeply nested document) stopped the bridge, and did so again at every start if the message
  was retained. It is now rejected.
- A configuration file that is not UTF-8 is reported as such (exit code 2).
- The log now tells when a reading starts or stops failing and why, each verdict, and whether
  the command path is open. `install.py` shows the message of `pip` when it fails.
- Documentation: `bridge/online` carries `online` and `offline`, not `true` and `false`; the
  command and verdict topics follow the configured prefix; readings are published after
  each successful read.
