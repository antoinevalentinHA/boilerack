## What and why

## Evidence

<!-- Real hardware (which one?), simulation, or documents. "Not tested" is a valid answer. -->

## Checklist

- [ ] `ruff check src tests && mypy && pytest -q`
- [ ] public interface unchanged (topics, payloads, reasons, configuration, exit codes), or
      the change is described in `CHANGELOG.md`
- [ ] no write guarantee weakened
