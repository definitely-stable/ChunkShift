# REPO-VERIFY-001 fresh retirement and repack observations

**DEFER** pending hosted evidence and independent review of v2.
Local candidate `REPO-VERIFY-001/EVIDENCE-20270101-002` covers
[#11](https://github.com/definitely-stable/ChunkShift/issues/11),
[#139](https://github.com/definitely-stable/ChunkShift/issues/139) and
[#147](https://github.com/definitely-stable/ChunkShift/issues/147).

## Why a new run was necessary

An independent review reproduced the [v1 results](REPO-VERIFY-001-EVIDENCE-20270101-001.md)
and all 35 original controls. Two additional isolated faults then passed
the old oracle. The baseline transitions already reset the grace clock
and compared both heads. Injecting defects in those transitions exposed
the following gaps in detection.

| Injected fault | Schedule accepted by the v1 oracle | First v2 violation on this schedule |
| --- | --- | --- |
| Transfer maturity across a store restart | `main.append gc.observe gc.grace store.restart gc.observe gc.plan gc.unlink` | `fresh-grace` at the second `gc.observe` |
| Publish despite a changed sibling | `worker.intent worker.install side.adopt worker.publish worker.ack` | `publication-sibling` at `worker.publish` |

Both probes were independently reproduced against v1 and rerun against
v2. Neither trace occurred without fault injection. The old lease model
also treated a changed physical witness as a query that could be followed
by a successful read. V2 revokes that session, then requires its busy
owner to exit. No product files changed.

## Frozen rule and capture

Commit `51f2413299037e1f445f23622079647fa2b07c03` froze the
[revised protocol](../../../tools/repository-retention-model/README.md)
before the new execution. The hypothesis was that all six correct graphs
satisfy the strengthened oracle through exhaustion and the ten new
faults are detectable alongside the original 35. Required observations,
first failures and shortest-trace replay must all pass. No resource
truncation is permitted. Independent .NET, native filesystem and
process-cut gates remain in force.

One clean local run `REPO-VERIFY-001/RUN-20270101-002-51f2413-linux-x64`
started 2027-01-01 21:51:59 UTC. The [v2 record](data/REPO-VERIFY-001-20270101-002/results.json)
includes source digests, exact command and interpreter identity, graph
digests, coverage and terminal failure pairs. No runs were excluded.
The [v1 record](data/REPO-VERIFY-001-20270101-001/results.json) remains
unchanged as a separate protocol revision.

| Field | Value |
| --- | --- |
| V2 raw SHA-256 | `f2dee6726ba468b4ef8cc6c03d03fde2841b9a5bf127841e7851a3cceb8f4a6e` |
| V2 definition SHA-256 | `938383b09363c7cfbd5a80c6fc263e662e67b71acbc592c782e449efac1bd8c5` |
| Input and checker | Six synthetic finite workloads, `explicit-bfs-v2`, CPython 3.14.10 stdlib, hash seed 0 |
| Host | Debian 13, Linux 6.18.64 x64, AMD EPYC 9V74, one process on logical CPU 2 |
| Search and witness replay | 1.741 s CPU, 3.829 s elapsed, 16,584 KiB peak process RSS |
| Fuses | 65,536 states and discovery depth 128 per graph, process limits 48 CPU seconds and 384 MiB address space |

This single deterministic check characterizes the bounded model.
No latency distribution, binary vector, .NET JIT, NativeAOT or
application throughput result was measured.

## Observations

| Graph | Baseline states | Edges checked | Deepest discovery | Controls detected | Control edges through first failure |
| --- | ---: | ---: | ---: | ---: | ---: |
| Append and repack | 3,596 | 14,220 | 15 | 9/9 | 16,135 |
| Append and metadata compaction | 1,524 | 5,914 | 13 | 1/1 | 77 |
| Retirement | 510 | 1,514 | 11 | 11/11 | 2,528 |
| Repack recovery | 93 | 236 | 8 | 10/10 | 637 |
| Verification session | 43 | 140 | 6 | 12/12 | 238 |
| Protected-ref activation | 39 | 107 | 5 | 2/2 | 13 |
| **Total** | **5,805** | **22,131** | **15 max** | **45/45** | **19,628** |

All mandatory observations occurred. Retirement included 8 preview
edges before grace, 8 renewals of mature planned receipts with the
same heads and 15 renewals of such receipts after restart. Recovery
had 1 primary-only CAS loss and 2 sibling-only losses. Seven failed
reader states reached the owner's release edge. The 45 shortest control
traces span 1–9 events and 36 violation classes.

| V2 control | Shortest trace |
| --- | --- |
| `carry-main-grace` | `R.begin R.seal R.publish A.begin A.seal gc.retire gc.grace A.publish gc.retire` |
| `inherit-grace` | `gc.observe gc.grace gc.observe` |
| `inherit-after-restart` | `gc.observe gc.grace store.restart gc.observe` |
| `inherit-plan` | `main.append gc.observe gc.plan gc.observe` |
| `stale-ticket` | `gc.observe main.append gc.observe` |
| `skip-final-grace` | `main.append gc.observe gc.plan gc.unlink` |
| `skip-main-check` | `other.append worker.intent worker.install worker.publish` |
| `skip-sibling-check` | `worker.intent worker.install side.adopt worker.publish` |
| `keep-failed` | `lease.open read.enter proof.frame.deny` |
| `reuse-failed` | `lease.open read.enter proof.frame.deny read.deny` |

## Reproduce both snapshots

```bash
bash tools/repository-retention-model/replay.sh
```

The [offline replay](../../../tools/repository-retention-model/replay.sh)
checks both raw SHA-256 values, verifies a pinned textual reverse diff,
reconstructs v1 in temporary storage and checks all six source digests
for each version before executing the scripts. Both test suites (10 and
14 tests) and both deterministic campaigns matched on CPython 3.12.14
and 3.14.10. A copy without Git history also passed. Changing a source
file or the older raw record in scratch storage stopped replay.

The graphs separate local publication, retirement, recovery, reader
leases and protected-ref activation. They assume working synchronization,
validated immutable content and retention of completed effects across
interruption. Their counts cannot establish liveness, real process
behavior, trusted checkpoint recovery, hardware memory ordering or
power-loss safety. Keep production policy unchanged while the
[roadmap](../REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md) hosted
artifact and review requirements are outstanding.
