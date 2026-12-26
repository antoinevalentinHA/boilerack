# Contributing

Thank you for your interest. English is preferred; German and French are welcome in issues.

## The most useful contribution

**Say what happens on your boiler**, even with readings only, even when it fails: open a
[hardware report](https://github.com/antoinevalentinHA/boilerack/issues/new?template=hardware_report.yml).
Only one installation is known today.

Corrections of the German documentation by a native speaker are also very welcome: it has
not been reviewed by one.

## Development

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests && mypy && pytest -q
```

No boiler, broker or `vcontrold` is needed. CI runs the same commands on Python 3.11 to 3.13.

| | |
|---|---|
| `src/boilerack/core/` | commands, validation, transaction engine |
| `src/boilerack/read_surface/` | readings, freshness, publication |
| `src/boilerack/adapters/` | MQTT client, `vclient` process |
| `src/boilerack/runtime.py`, `lifecycle.py` | wiring, main loop, signals |
| `src/boilerack/home_assistant.py` | optional Discovery |
| `src/boilerack/testing/` | deterministic doubles used by the tests |
| `src/boilerack/_legacy/` | literal copy of the previous bridge, kept as a reference; do not edit |

Many tests, and the [design archive](docs/design/README.md), are in French for historical
reasons. New tests and documents are written in English; there is no need to translate the
old ones along the way.

## Rules for a change

- **Never claim more than was observed.** Say whether a statement comes from real hardware,
  a simulation or a document. See [Evidence](docs/evidence.md).
- **Never weaken a write guarantee**: refuse rather than adjust, one write per accepted
  command, no silent retry, `applied` only after reading the value back.
- Topics, payloads, reasons, configuration keys and exit codes are a public interface.
  Discuss a change in an issue first, and record it in the changelog.
- A new writable value needs its limits with their source, and a record of a write, a
  read-back and a restoration on real hardware.
- A behaviour change comes with a test that fails without it.

Out of scope: comfort logic, schedules, a Home Assistant integration in this repository,
replacing `vcontrold`.

By contributing you agree that your work is published under the [MIT licence](LICENSE).
