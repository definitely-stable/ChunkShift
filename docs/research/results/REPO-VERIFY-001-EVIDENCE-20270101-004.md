# REPO-VERIFY-001 · hosted replay of the retention checker

**REPO-VERIFY-001/EVIDENCE-20270101-004** · 2027-01-01 ·
[PR #677](https://github.com/definitely-stable/ChunkShift/pull/677) ·
Refs #11, #139 and #147

**EVIDENCE_READY** for bounded v3 regression checks. **DEFER** production
promotion. The [roadmap](../REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md)
requires independent .NET concurrency and native backend tests.

## Decision and provenance

The [frozen protocol](../../../tools/repository-retention-model/README.md)
requires exhaustion of all six graphs, all observations, rejection of
every prescribed probe and replay of each designated shortest witness
within the original limits. We expected a fresh hosted run to reproduce
the [reviewed v3 capture](REPO-VERIFY-001-EVIDENCE-20270101-003.md) exactly
on those fields. No completed capture was excluded.

On `52c0d83a685a7a5f6a84f4c986664e5eb4229fa1`, replay and reviewer checks
passed. Git failed to map a pack during `git status` and exited 128.
The job failed before assigning a new RunId or starting the fresh search.
[The workflow fix](https://github.com/definitely-stable/ChunkShift/commit/b000ac17825198726497872b1f7088514e8479de)
disabled index preloading, selected one index thread and bounded Git
pack windows and total mappings at 4 and 16 MiB. The clean-tree gate,
384 MiB address space and 48 CPU seconds per process stayed in force.

[Job 164780459392](https://github.com/definitely-stable/ChunkShift/actions/runs/53211274034/job/164780459392)
passed on that clean revision. `REPO-VERIFY-001/RUN-20270101-121-b000ac1-linux-x64`
started at 22:46:37 UTC. One CPython 3.14.10 process on Ubuntu 24.04.5
x64, AMD EPYC 7763, used 1.687 s CPU and 1.687 s elapsed for the search
and checks. Peak process RSS was 23,328 KiB. No performance inference.

* [Artifact receipt](data/REPO-VERIFY-001-20270101-004/receipts.json) ·
  run 53211274034, attempt 1, artifact 18429598011. ZIP SHA-256
  `3a2c8ac996f70620da12a931bfb38a48cfec5cb5cefa7b9f719b8cd421b7defb`.
  All 18 archived source and evidence files matched both revisions.
* [Original retention.json](data/REPO-VERIFY-001-20270101-004/results.json)
  · SHA-256 `df47192dd5af5972fa350d91dae1fd0d9870259a3721e86a02997f147b728453`.
  It includes tool and source hashes, host, command and every witness.

## Equivalence and limits

All three historical replays and their 10, 14 and 18 tests passed.
The hosted v3 definition and complete graph records matched the local
v3 records, including 5,809 states, 22,148 baseline edges, 210,115
field probes and 64/64 shortest counterexamples. The
[independent review](data/REPO-VERIFY-001-20270101-003/review/README.md)
shares the transition generator. Its traversal checked the local record.
The separate substitution test rejected all 75,797 wrong targets.
The counts can overlap.

[Local GC](../../architecture/REPOSITORY-COLLECTION-147.md) assumes stable
private names, atomic moves, complete history and no PackId reuse.
After a collision, losing the staged name independently could make an
unowned identical winner look reclaimable. Exclude such stores. Broader
support would need explicit ownership evidence and retry tests.
[Recorded C# process cuts](REPO-GC-001-EVIDENCE-20270101-001.md) cover
single-ref interruption and partial sweep at their own revisions.
This Python job establishes no C# fault result, backend safety,
power-loss durability or authority to recover a checkpoint.

## Offline check from the repository root

```sh
set -eu
ulimit -v 393216 -t 48
lab=tools/repository-retention-model
data=docs/research/results/data/REPO-VERIFY-001-20270101
fresh=$data-004/results.json
echo "df47192dd5af5972fa350d91dae1fd0d9870259a3721e86a02997f147b728453  $fresh" | sha256sum -c -
bash "$lab/replay.sh"
python3 -I -S -B "$data-003/review/graph.py"
python3 -I -S -B "$data-003/review/probes.py"
python3 -B -S "$lab/run.py" verify "$fresh"
```
