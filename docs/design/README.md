# Design archive

**These documents are historical and in French.** They record how Boilerack was designed and
tried on a real boiler, step by step, in 2026. They are not needed to install, use or modify
it, and are not translated: some are dated records, whose value lies in not being touched.

Where a design document and the [current documentation](../../README.md#documentation)
differ, the current documentation and the code prevail. Python names quoted here may be the
former French ones.

French index with a glossary and the full inventory: [`LISEZMOI.md`](LISEZMOI.md).

## Finding your way

| You are looking for | Read |
|---|---|
| the transaction engine and its verdicts | [`c3-transactional-core.md`](c3-transactional-core.md) |
| what `vclient` really answers | [`c5-vclient-contract.md`](c5-vclient-contract.md), [`w4a-vclient-write-adapter.md`](w4a-vclient-write-adapter.md) |
| the contract of the readings | [`c7-mqtt-read-contract.md`](c7-mqtt-read-contract.md) |
| signals, stopping, the systemd service | [`c9`](c9-process-lifecycle.md), [`c12`](c12-service-contract.md), [`c13`](c13-installation-contract.md) |
| reconnection to the broker | [`c11`](c11-presence-recovery.md), [`w0`](w0-mqtt-subscription-recovery.md) |
| commands, concurrency, waiting time | [`w1`](w1-mqtt-transaction-surface.md), [`w2`](w2-transaction-concurrency-lifecycle.md) |
| records of writes on the real boiler | [`w4c`](w4c-write-capture-protocol.md), [`w4s`](w4s-constat.md), [`w4t`](w4t-constat.md), [`w4t1`](w4t1-constat.md), [`w4t2`](w4t2-constat.md) |
| the switch to production, and the reboot | [`lot2b`](lot2b-regime-permanent.md), [`lot2b-r`](lot2b-r-constat.md) |
| qualifying 0.1.0 on the reference boiler (not run yet) | [`qualification-0.1.0`](qualification-0.1.0.md) |
| how long a command takes, and what to do about it | [`latence-commandes`](latence-commandes.md) |
| where the original code came from | [`provenance.md`](provenance.md) |

## Reading them

Files starting with `c` are contracts written before the code. Files starting with `w` are
later work packages, mostly about writing. A *constat* is a record of what was observed; a
*cadrage* defines a question; *sur pièces* means "from documents, without touching the
boiler".

Some of them quote §-numbers such as "C7 §4.3" that the source code also uses.
