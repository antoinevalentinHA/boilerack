# Evidence and compatibility

"It works" means different things. This page uses three levels and never mixes them.

| Level | Meaning |
|---|---|
| **Real hardware** | observed on the reference boiler, with a dated record in the [archive](design/README.md) |
| **Simulation** | run with the real Boilerack code, but a simulated `vclient` |
| **Documents** | read in a definition file, source code or the previous bridge |

## The reference installation

The only one, as described by its owner: Vitodens 200-W B2HB, controller VScotHO1 (device id `20CB`), protocol P300,
heating circuit M1 and domestic hot water, `vclient` 0.98.12-5-g8ca4797, Debian 13 on
a Raspberry Pi, systemd. Boilerack has been its only writer since 4 September 2026.

`20CB` designates a family of controllers. Having the same id does not make your boiler
identical to this one.

## Claims

| Claim | Level | Record |
|---|---|---|
| The ten readings, all fresh | real hardware | [`lot2b-r-constat`](design/lot2b-r-constat.md) §4 |
| Heating curve shift: write, read back, restore | real hardware | [`w4s-constat`](design/w4s-constat.md) |
| Heating setpoint: idem | real hardware | [`w4t-constat`](design/w4t-constat.md) §4 (that campaign was then stopped, on the slope) |
| Heating curve slope: idem, values `1.9` and `1.8` | real hardware | [`w4t1-constat`](design/w4t1-constat.md) |
| Hot water setpoint: idem | real hardware | [`w4t2-constat`](design/w4t2-constat.md) |
| Unattended restart after a reboot | real hardware | [`lot2b-r-constat`](design/lot2b-r-constat.md) |
| Recovery after a broker outage (35 s) and a `vcontrold` outage (40 s) | real hardware | [`lot2b-regime-permanent`](design/lot2b-regime-permanent.md) §3.3 |
| One refusal (unsupported role), one `timeout` with nothing written | real hardware | [`w4t-constat`](design/w4t-constat.md) |
| Other refusals, expiry, repeated ids, other unconfirmed writes | simulation | test suite |
| A write executed by `vcontrold` after `timeout` | simulation | real `vcontrold`, simulated boiler |
| Discovery and Home Assistant packages | simulation | Home Assistant 2026.2.3 |
| Limits of the four writable values | documents | the previous bridge |
| Everything new or changed in version 0.1.0 | simulation | not yet run on the boiler |
| Any other boiler, controller, protocol or circuit | **none** | |

## Not established

- the behaviour when the link to the boiler fails **during** a write;
- how many confirmations come close to the five-second limit: ten or so recorded
  commands are not a distribution;
- the full range of each value: only a few values were written;
- the unit of the burner modulation;
- the number of writes the controller withstands;
- write failures as reported by `vclient`: none has ever been observed.

`applied` proves the value held by the controller, not the resulting comfort.

## Requirements on `vcontrold`

`vclient` must support `-J` (long JSON output), and your `vito.xml` must define these
commands with these names:

| Reading | Writing, if you enable it |
|---|---|
| `getTempA`, `getTempKist`, `getTempWWist`, `getBrennerStatus`, `getTempRaumRedSollM1` | |
| `getTempWWsoll` | `setTempWWsoll` |
| `getTempRaumNorSollM1` | `setTempRaumNorSollM1` |
| `getNiveauM1` | `setNiveauM1` |
| `getNeigungM1` | `setNeigungM1` |

All thirteen names are present in the P300 `vito.xml` shipped with `vcontrold` (checked in
its sources, commit `f66b465`). A name proves nothing about the address behind it on *your*
controller. Before enabling writes, check each reading against the boiler's own display:

```sh
vclient -h localhost -p 3002 -J -c getTempWWsoll
```

A missing command is not fatal: that reading stays without a value, with
`last_result: unsupported_command`. See [the status message](mqtt.md#is-a-value-current).

## Tell us about your installation

Reports are welcome, and so are failures: use the
[hardware report](https://github.com/antoinevalentinHA/boilerack/issues/new?template=hardware_report.yml).
Readings alone are useful. A report will be listed here as *reported by a user*, which is
weaker than the levels above.
