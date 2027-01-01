# REPO-VERIFY-001 event effects and recovery ownership

**DEFER** pending hosted evidence. The [independent review](data/REPO-VERIFY-001-20270101-003/review/README.md)
confirmed the graph, witnesses and rejection of 75,797 target substitutions.
Local candidate `REPO-VERIFY-001/EVIDENCE-20270101-003` covers
[#11](https://github.com/definitely-stable/ChunkShift/issues/11),
[#139](https://github.com/definitely-stable/ChunkShift/issues/139) and
[#147](https://github.com/definitely-stable/ChunkShift/issues/147).

## Review and hypothesis

Independent review reproduced [v2](REPO-VERIFY-001-EVIDENCE-20270101-002.md)
and all 45 original controls. Three extra, deliberately incorrect events
had passed its oracle. Each was reproduced against v2 before revising
the rules. None occurred in the correct graph.

| Alteration | Schedule accepted by the v2 oracle | V3 rejection |
| --- | --- | --- |
| Ignore cancellation | `lease.open read.enter read.cancel read.finish` | `cancel-revocation` on `read.cancel` |
| Ignore close while busy | `lease.open read.enter lease.close read.finish` | `busy-close` on `lease.close` |
| Give the losing job ownership of a public winner | `worker.intent worker.collision repair.return` | `positive-ownership` on `worker.collision` |

The hypothesis was that checking action effects, the fields an action
must preserve and separate reader exits catches all three cases while
retaining legal schedules. Commit `8b8c3e062fa66eb50208f4cf967e8f6fdee36002`
froze the [v3 protocol](../../../tools/repository-retention-model/README.md)
before execution. Exhaust every baseline, require every named observation,
detect every declared perturbation of a baseline edge and find the
designated first violation for each of 64 named mutations. Replay every
graph and shortest witness. A missing result or exceeded bound fails
the revision.

## Capture

One clean sample `REPO-VERIFY-001/RUN-20270101-003-8b8c3e0-linux-x64`
started 2027-01-01 22:11:41 UTC. No runs were excluded. The
[raw JSON](data/REPO-VERIFY-001-20270101-003/results.json) includes
the command, source and binary digests, graph transcripts by digest,
coverage counts, every named shortest trace and terminal pair.
[V1](REPO-VERIFY-001-EVIDENCE-20270101-001.md) and v2 are separate
historical protocols with unchanged raw data.

| Field | Value |
| --- | --- |
| Raw SHA-256 | `5ccf6f19cc41486bb87f0847331c5806fc303cf02d673b39bc334150227af7de` |
| Definition SHA-256 | `5086abc67a4c17fc51587aa6b4010c37546ec1231c9dd54ae6769cbebc2ad5f8` |
| Input and checker | Six synthetic finite workloads, `explicit-bfs-v3`, CPython 3.14.10 stdlib, hash seed 0 |
| Host | Debian 13, Linux 6.18.64 x64, AMD EPYC 9V74, one process on logical CPU 2 |
| Search, probes and witness replay | 1.660 s CPU, 1.662 s elapsed, 17,164 KiB peak process RSS |
| Fuses | 65,536 states and discovery depth 128 per graph, process limits 48 CPU seconds and 384 MiB address space |

This single deterministic check did not measure a latency distribution,
application performance, binary equivalence, .NET JIT or NativeAOT.

## Results

| Graph | States | Baseline edges | Deepest discovery | Postcondition probes | Named faults detected | Control edges through first failure |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Append and repack | 3,596 | 14,220 | 15 | 144,982 | 13/13 | 13,410 |
| Append and metadata compaction | 1,524 | 5,914 | 13 | 49,615 | 1/1 | 18 |
| Retirement | 510 | 1,514 | 11 | 12,043 | 13/13 | 2,227 |
| Repack recovery | 97 | 253 | 8 | 2,199 | 18/18 | 912 |
| Verification session | 43 | 140 | 6 | 788 | 15/15 | 266 |
| Protected-ref activation | 39 | 107 | 5 | 488 | 4/4 | 49 |
| **Total** | **5,809** | **22,148** | **15 max** | **210,115** | **64/64** | **16,882** |

All six graphs reached a fixed point. Each of the cancelled, closing
and failed states had seven owner exits. Six cleanup edges preserved
a no-replace winner, two edges returned a proven object after stop and
five failed return edges preserved both paths. Each of the three review
faults failed at the altered event. The 64 named traces span 1–9 events
across 48 failure classes. Earlier detection can shorten a witness.

The field probes used the same oracle and rejected 19,290 whole-effect
reversions, 24,788 individual lost writes, 27,831 reversions of changed
writer job fields and 138,206 substitutions into preserved fields. These
are attempts, with possible overlap in the altered states. For an
unchanged top-level field it tries one observed alternative when available.
The count does not establish resistance to all possible substitutions,
label changes, missing events or multiple simultaneous defects.

## Replay and scope

```bash
timeout 60s bash tools/repository-retention-model/replay.sh
```

The [offline driver](../../../tools/repository-retention-model/replay.sh)
checks all three raw digests, both textual reverse diffs and all source
manifests. All three campaigns and their test suites (10, 14 and 18 tests)
passed on CPython 3.12.14 and 3.14.10, including in an isolated copy with
no Git history. Changing any raw record, either reverse diff or the
current machine source in scratch storage stopped replay.

The [GC contract](../../architecture/REPOSITORY-COLLECTION-147.md)
here assumes a stable private directory, authentic intent, a verified
destination, complete registered history and atomic move semantics.
A collision leaves its source present. Losing that name independently
of a successful move falls outside the assumption. The historical
installation marker is a diagnostic annotation. The modeled collector
uses no such receipt and inherits no managed-ingest guarantee.

Keep production policy unchanged. The graphs do not establish liveness,
process or hardware memory ordering, durability of filesystem effects,
trusted checkpoint recovery or power-loss safety. Real concurrent .NET,
native storage and interruption tests remain mandatory alongside the
[roadmap](../REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md) hosted
artifact and review gates.
