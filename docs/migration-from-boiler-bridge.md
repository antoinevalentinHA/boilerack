# Migration from boiler-bridge

This page concerns the maintainer's installation, where Boilerack replaced an earlier,
unpublished bridge called `boiler-bridge`. It may serve as a model for replacing another one.

Boilerack and `boiler-bridge` must never run together. systemd enforces it in both
directions through `Conflicts=`.

**What this repository contains, and what it does not.** The unit
[`systemd/boilerack.service`](../systemd/boilerack.service) has no `Conflicts=` directive. The
exclusion is a drop-in placed by hand on the machine:

```text
/etc/systemd/system/boilerack.service.d/10-exclusion.conf
```

`install.py` neither creates, reads nor removes it: it survives a reinstallation.
Reference: [`c12-service-contract.md` §9.2](design/c12-service-contract.md) (in French).

## Procedure

Carried out on 4 September 2026:

1. place the drop-in, then `systemctl daemon-reload`;
2. `systemctl enable boilerack.service`;
3. point any supervisor that restarts the old bridge to the new one, otherwise it would bring
   it back, then `systemctl disable boiler_bridge.service`;
4. `systemctl start boilerack.service`, which stops the other bridge;
5. set `[transaction_surface] enabled = true` and restart Boilerack.

Check:

```sh
systemctl is-enabled boilerack.service boiler_bridge.service   # enabled, disabled
systemctl is-active  boilerack.service boiler_bridge.service   # active, inactive
```

This state survives a reboot, as recorded in
[`lot2b-r-constat.md`](design/lot2b-r-constat.md).

## Going back

```sh
systemctl stop boilerack.service        # up to 90 s
systemctl start boiler_bridge.service
```

No reboot is needed. The worst case was estimated at about 130 s:
[`lot2b-regime-permanent.md` §6](design/lot2b-regime-permanent.md).

The two bridges do not share the same topics: the consumer must be switched as well.
