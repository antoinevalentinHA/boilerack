# Evidence and compatibility

"It works" means different things. This page uses three levels and never mixes them.

| Level | Meaning |
|---|---|
| **Real hardware** | observed on the reference boiler, with a dated record in the [archive](design/README.md) |
| **Simulation** | run with the real Boilerack code, but a simulated `vclient` |
| **Documents** | read in a definition file, source code or the previous bridge |

## The reference installation

The only one. Vitodens 200-W B2HB, controller VScotHO1 (device id `20CB`), protocol P300,
heating circuit M1 and domestic hot water, `vclient` 0.98.12-5-g8ca4797, Raspberry Pi,
systemd. Boilerack has been its only writer since 4 September 2026.

`20CB` designates a family of controllers. Having the same id does not make your boiler
identical to this one.

## Claims

| Claim | Level | Record |
|---|---|---|
| The ten readings | real hardware | [`c5`](design/c5-vclient-contract.md), in production |
| Heating curve shift: write, read back, restore | real hardware | [`w4s-constat`](design/w4s-constat.md) |
| Heating setpoint: idem | real hardware | [`w4t-constat`](design/w4t-constat.md) |
| Heating curve slope: idem, values `1.9` and `1.8` | real hardware | [`w4t1-constat`](design/w4t1-constat.md) |
| Hot water setpoint: idem | real hardware | [`w4t2-constat`](design/w4t2-constat.md) |
| Unattended restart after a reboot | real hardware | [`lot2b-r-constat`](design/lot2b-r-constat.md) |
| Refusals, expiry, repeated ids, unconfirmed writes | simulation | test suite |
| Recovery after a broker or `vcontrold` outage | simulation | test suite, bench |
| Discovery and Home Assistant packages | simulation | Home Assistant 2026.2.3 |
| Limits of the four writable values | documents | the previous bridge |
| Any other boiler, controller, protocol or circuit | **none** | |

## Not established

- the behaviour when the link to the boiler fails **during** a write;
- how many confirmations come close to the five-second limit: eight or so real commands
  are not a distribution;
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

A missing command is not fatal: that reading stays without a value and the chain is
reported `degraded`.

## Tell us about your installation

Reports are welcome, and so are failures: use the
[hardware report](https://github.com/antoinevalentinHA/boilerack/issues/new?template=hardware_report.yml).
Readings alone are useful. A report will be listed here as *reported by a user*, which is
weaker than the levels above.
