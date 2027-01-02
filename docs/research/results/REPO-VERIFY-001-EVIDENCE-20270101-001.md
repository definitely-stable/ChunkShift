# REPO-VERIFY-001 bounded publication and retention

**DEFER** pending GitHub-hosted evidence and independent audit.
Local candidate `REPO-VERIFY-001/EVIDENCE-20270101-001` covers
[#11](https://github.com/definitely-stable/ChunkShift/issues/11),
[#139](https://github.com/definitely-stable/ChunkShift/issues/139) and
[#147](https://github.com/definitely-stable/ChunkShift/issues/147).

## Hypothesis and frozen rule

The [protocol](../../../tools/repository-retention-model/README.md)
at `855da7d82c270f6a0746ee532ef33ae83ff0b838` fixed the bounds, corpus,
oracle, controls and decision rule before capture. The hypothesis was
that each unmodified model preserves its safety predicates on every
reachable edge and that removing individual guards exposes those errors.
Each of six graphs must finish with complete non-vacuity coverage.
All 35 single-fault controls must yield the designated first violation,
and each witness and graph must replay exactly. A missing result or
resource overflow invalidates the run.

## Capture

One clean local run `REPO-VERIFY-001/RUN-20270101-001-855da7d-linux-x64`
started 2027-01-01 21:42:08 UTC, with no exclusions. The
[raw record](data/REPO-VERIFY-001-20270101-001/results.json) contains the
command, source and binary digests, graph transcript digests, complete
observation counts and every shortest failure trace and terminal pair.

| Field | Value |
| --- | --- |
| SHA-256 of raw JSON | `089d702b16a360c2b6484756278277f4bd8f4cf8a1922229246772ca05684944` |
| Definition SHA-256 | `f04163c0fcdb2840667f8cb4d0aa18a0131208b66b159935f47c0ae6bf63d727` |
| Tool | `explicit-bfs-v1`, CPython 3.14.10, stdlib, hash seed 0 |
| Host | Debian 13, Linux 6.18.64 x64, AMD EPYC 9V74, one process on logical CPU 2 |
| Search and witness replay | 0.542 s CPU, 1.073 s elapsed, 16,588 KiB peak process RSS |
| Fuses | 65,536 states and discovery depth 128 per graph, process limits 48 CPU seconds and 384 MiB address space |

This is a deterministic safety experiment. The resource figures describe
one capture. No latency distribution, application throughput, .NET JIT,
NativeAOT or binary vector results were measured.

## Observations

| Graph | Baseline states | Edges checked | Deepest discovery | Controls detected | Control edges through first failure |
| --- | ---: | ---: | ---: | ---: | ---: |
| Append and repack | 3,596 | 14,220 | 15 | 8/8 | 10,527 |
| Append and metadata compaction | 1,524 | 5,914 | 13 | 1/1 | 77 |
| Retirement | 457 | 1,265 | 11 | 6/6 | 1,894 |
| Repack recovery | 93 | 236 | 8 | 8/8 | 538 |
| Verification session | 36 | 127 | 6 | 10/10 | 192 |
| Protected-ref activation | 39 | 107 | 5 | 2/2 | 13 |
| **Total** | **5,745** | **21,869** | **15 max** | **35/35** | **13,241** |

Every baseline exhausted its reachable states. Both writer graphs
included all six commit orders. The repack graph covered 581 read
edges on a pinned pre-repack view after replacement and 54 legal unlinks.
Retirement covered 37 stale-plan refusals. Recovery covered current,
historical and unknown observations. The session graph denied reuse at
the same generation across consecutive sessions. Both grant renewal
and owner transfer denied an old writer with the parent unchanged.
Counts refer to graph edges, with no probabilities attached.

Shortest witnesses spanned 1–9 events across 29 distinct violations.
These examples are failures of deliberately changed models.

| Broken guard | Canonical trace | Observable failure |
| --- | --- | --- |
| Rebase | `A.begin A.seal B.begin A.publish B.seal B.lose B.rebase B.seal B.publish` | B drops A's committed addition. |
| Reader retention | `R.begin R.seal reader.pin R.publish gc.retire gc.grace gc.unlink` | The reader loses its original pack. |
| Sibling freshness | `main.append gc.observe gc.grace gc.plan side.adopt gc.unlink` | A newly adopted pack is deleted under a stale plan. |
| All-history ownership | `worker.intent worker.install side.adopt side.retire worker.cancel repair.return` | Recovery takes back an object already used in sibling history. |
| Session lifetime | `lease.open lease.close lease.open read.enter proof.old.hit` | A stale token hits on identical object bytes. |
| Activation epoch | `grant.renew old.publish` | An obsolete writer publishes after same-owner renewal. |

## Replay and limits

From the repository root on Linux, first check the JSON digest above.
Run the [checker tests](../../../tools/repository-retention-model/test_checker.py)
and re-enumerate with the exact source files.

```bash
lab=tools/repository-retention-model
row=docs/research/results/data/REPO-VERIFY-001-20270101-001/results.json
sha256sum "$row"
python3.14 -B "$lab/test_checker.py"
PYTHONHASHSEED=987 python3.14 -B "$lab/run.py" verify "$row"
```

The ten checker tests passed and the replay matched under the changed
seed. A separate local CPython 3.13.5 replay also matched. Altering one
edge count in a scratch copy caused verification to fail.

The graphs separate workloads, use one chosen representation per root,
and assume validated immutable objects, atomic effects and cooperating
callers. Interruption preserves completed effects. The protected-ref
projection tests writer activation independently of ordinary local
publication. The experiment establishes no liveness, real process,
memory-order, filesystem, durable checkpoint or power-loss guarantee.
Keep actual concurrent .NET, native backend and process recovery checks
as independent gates. Preserve current production policy while obtaining
the [roadmap](../REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md)
hosted artifacts and independent audit for this checker.
