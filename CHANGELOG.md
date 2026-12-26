# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com). Versions follow
[semantic versioning](https://semver.org), as described in
[docs/releasing.md](docs/releasing.md).

## 0.1.0 - unreleased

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
  removed in 0.3.0 at the earliest.

### Fixed

- With the command path open, a malformed command (a number of several hundred digits, or a
  deeply nested document) stopped the bridge, and did so again at every start if the message
  was retained. It is now rejected.
- Documentation: `bridge/online` carries `online` and `offline`, not `true` and `false`; the
  command and verdict topics follow the configured prefix; readings are published after
  each successful read.
