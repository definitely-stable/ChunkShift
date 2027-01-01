# REPO-INGEST-004 · Independent ingest writers

Refs #133, #10 and #11. This protocol screens [ordinary logical
publication](../../docs/architecture/REPOSITORY-INGEST-CONVERGENCE-133.md).
The question is whether independently sealed batches converge to one visible
location per key with no missing private suffix, including after a restart
and full rebuild. Measure the installed byte cost of original packs and
partial rewrites separately from visible membership.

## Fixed controls and rule

Run one fresh directory and two fresh .NET processes per cell, in order
1, 2 and 4 writers, each at 0%, 50% and 100% overlap. Each writer generates
eight Raw SHA-256 objects of 4,096 bytes. The first `s` objects are shared,
where `s` is 0, 4 or 8. Object `i` contains 4,096 copies of the byte `i`
for a shared key, or `8 × writer + i` for a private key. Indices start at
zero. Single-writer cells exercise identical inputs as a control.

[The writer process](V1IngestContention.cs) uses a separate pinned session
and store per writer, max 16 attempts and a barrier on each writer's first
staged ref. Every writer therefore stages on the empty basis. After release,
the scheduler and the real file lock determine CAS order and retries.
Replay each original batch in turn on the final head. Require every replay
to be a no-op. The second process opens the ref, scrubs the full snapshot,
reads every expected key and rebuilds into a fresh namespace. Require the
identical root and verified bytes. [Python](v1_ingest_contention.py)
independently follows ref, generation and root pins, decodes the retained
packs and checks every index row against the physical frames before and
after the restart and rebuild.

Accept the correctness screen only when all nine cells pass with no missing
or unexpected logical IDs and every arithmetic check succeeds.

* With `N` writers, expect `s + N × (8 − s)` distinct locations. Expect
  one visible pack and one changed generation at 100%, otherwise `N`.
* Count `R` observed changes of basis across writers. Every loser must
  observe a new basis. Expect `N − 1 ≤ R ≤ N × (N − 1) / 2`. Full overlap
  requires exactly `N − 1`. Ref stages include busy attempts on an unchanged
  basis, which need no new filtered pack.
* Expect `N` original packs of 33,416 bytes. At 50% every changed basis
  requires four copied frames and one extra installed pack of 16,792 bytes.
  At other overlaps expect zero copied frames. Check all installed pack
  bytes, including orphans. Retained bytes are `168 × visible packs +
  4,156 × unique keys`. Count only serialized packs in this ledger.
* Report process CPU, wall time, total managed allocations and process peak
  working set through writer completion. Timing includes initial JIT, data
  generation, staging, barriers and publication. Replays have a separate
  combined wall time. One sample per cell on a shared host gives no ranking,
  regression threshold, latency percentile or production throughput verdict.

## Reproduction

Use Linux x64 with SDK from `global.json`, .NET 10 runtime and Python 3.14
with `compression.zstd`. From the repository root, choose a fresh output
path outside the source tree.

```sh
dotnet build tools/repository-pack-lab -c Release
DOTNET_PROCESSOR_COUNT=1 python3.14 -B tools/repository-pack-lab/v1_ingest_contention.py run /tmp/ingest-004
python3.14 -B tools/repository-pack-lab/v1_ingest_contention.py audit /tmp/ingest-004/results.json
```

The driver disables tiering, records runtime, hardware and source hashes
and removes only its private temporary fixtures after inspection. The
offline audit checks the retained ledger and expected identity digest.
Reproduction repeats the independent physical checks on fresh fixtures.
PackIds and scheduling are intentionally variable.
