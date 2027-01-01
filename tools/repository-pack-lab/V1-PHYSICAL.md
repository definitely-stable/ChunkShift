# Physical repository qualification

The `repo-physical` command exercises the private direct A implementation for
#11 and #145. This is a closed synthetic correctness fixture. It generates
actual SHA-256 Raw Fixed24 pack files and persists catalog generations on
the local filesystem. It never uses an existing repository, a network
endpoint or a generated index as a substitute for a physical pack.

## One fresh run

Start at the repository root with .NET 10 installed. The recorded build
used SDK 11.0.101. Use an isolated local volume that implements the
repository directory barriers. Supply a new directory within a trusted
private parent. The worker keeps that fixture for independent replay.
The following Linux example uses a process-private temporary directory
under the selected scratch mount. Check free space first. CPU 3 was an
allowed logical CPU on the recorded host.

```sh
set -eu
lab=tools/repository-pack-lab
out=$(mktemp -d)
export DOTNET_PROCESSOR_COUNT=1
dotnet build "$lab" -c Release -m:1 --disable-build-servers
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
export DOTNET_GCHeapHardLimit=30000000 TMPDIR=/dev/shm
dotnet "$dll" repo-physical plan 1000000 50000 accelerated
taskset -c 3 dotnet "$dll" repo-physical "$out/repo" 1000000 50000 accelerated \
    > "$out/run.json" 2> "$out/phases.log"
data=docs/research/results/data/REPO-PUBLISH-005-20270101-001
(ulimit -v 1048576; taskset -c 3 python3.14 -B "$data/replay.py" "$out/run.json" "$out/repo")
```

The Python replay is specific to this one-million-key case. Its aggregate
limits cover exactly 22 packs, 1,000,001 locations, 64,003,760 physical
bytes, 60,000,060 index bytes and 4,000,004 decoded bytes. Per-pack and
per-segment rules are those of the existing independent decoders. This
replay holds the full Python frame set. Use the independent
[bounded replay](physical_oracle/README.md) to verify all five
generations and physical addresses one segment at a time. Run it separately from the .NET
process. On Linux the example gives Python 1 GiB of virtual address space.

The first argument `plan` computes bounds without creating packs. The
distinct count must be between 4,096 and 100,000,000. Pack capacity must
be 1,024 to 65,536 frames with at most 4,096 total packs. The optional
last argument selects `portable` (default) or `accelerated` CRC32C. The report
identifies the backend chosen by the existing library. It always computes
the physical checksums again in a separate portable fixture decoder.

## Producer and independent checks

1. Ingest little-endian 32-bit integers from 0 to N−1. Use SHA-256 of the
   four bytes for the full logical identity. Assign fixed fixture PackIds
   using SHA-256 of `scale-v1/physical-{N}-{capacity}/{zeroBasedPack}`.
   Reserve two additions of `min(1024, N / 8, capacity − 1)` distinct values
   each, rounding down. The final addition includes one extra copy of zero
   in another pack. The logical count remains N. The physical count is N+1.
2. Publish the base (G1), force a deterministic competing append (G2)
   after the other writer installs its immutable candidate, and require
   one rebase (G3). Exercise the pinned readers with known hits and misses.
   Read sampled payloads through repository pack leases. Require different
   locations for the two copies and the expected payload in both.
3. Compact (G4), check the membership root and unchanged pack timestamps,
   and hash the ordered 92-byte location records from VisitAll. Move the
   active index namespace out of reach, verify a fresh open fails, then
   rebuild from retained packs into a new namespace (G5). Restore the
   quarantined namespace so all historical heads are readable again.
4. Recompute the complete VisitAll witness. Decode one pinned GIX at a
   time without production row accessors. Match every A column, descriptor,
   order, alternate, offset and CRC against the fixture and the callbacks.
   Require N strictly increasing primary identities and the extra zero.
5. Independently decode all physical pack bytes in ingest order. Check
   PackDigest, geometry, reserved bytes, CRC32C, every Fixed24 row and
   the complete hash-to-ordinal permutation. Each pack has unique bodies,
   so strict hash order and the matching SHA-256 preimage for every ordinal
   establish the permutation. Reconstruct the logical SHA-256 stream from
   exactly 4N payload bytes, excluding the extra copy of zero.
6. Reopen G1 through G4. Check history status and samples. Measure fresh
   cursors for sorted batches of 1,000, 10,000 and 1,000,000 distinct
   probes up to N. Positive multiples of 17 in query position become
   misses. Verify every hit and its input position, including both copies
   of zero, and every expected miss.
7. For the one-million-key case independently follow G5 from the named
   head in Python, authenticate parent and root, compare all payload bytes
   with the integer source, and fully replay the retained packs and rebuilt
   catalog in both directions. Generation identities include fresh random
   index namespaces. Compare pins within a run.

## Budgets and interpretation

Each pack occupies 168 + 64 × frames bytes. Each direct segment uses
96 + 62 × keys + 34 × extra locations + 76 × PackTable rows bytes.
Count repeated descriptors in every segment. The plan reserves room for
three complete images with full PackTables, packs, and a 64 MiB allowance
for small additions and metadata. This is an estimate of logical file
sizes. Reserve filesystem overhead and free-space margin separately.

Use the larger of the dense rebuild segment count bound and the initial
segment count plus two when sizing each image. The latter covers the
two append deltas and compaction around untouched stable ranges. Each
delta affects at most one contiguous window. Both deltas together have
at most 2,049 locations and there is at most one early cut for a duplicate.
The minimum segment capacity is 4,096. Thus each window needs at most one
extra segment. A dense-only bound undercounted a valid G4 by 68 bytes at
5,461 distinct keys with capacity 1,024. Earlier recorded budgets refer
to their original worker. Recompute the plan with the current worker.

At 50,000 frames per pack the corrected logical allowances are

| Distinct keys | G1 slots | G3/G4 slots at most | G5 slots at most | Largest GIX set bound | Repository allowance | Scratch ceiling |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10,000,000 | 20 | 22 | 21 | 620,339,918 | 2,568,162,618 | 920,000,092 |
| 100,000,000 | 200 | 202 | 201 | 6,230,754,158 | 25,159,707,738 | 9,200,000,092 |

The last three columns are bytes. These projections preserve the
[start floors](../../docs/research/results/data/REPO-PUBLISH-006-20270101-001/PLAN-10M-100M.md).
They do not supply physical measurements at these scales.

Run `python3.14 -B tools/repository-pack-lab/physical_smoke.py "$dll"`
from the repository root for two small G1–G5 fixtures, independent byte
and plan checks and the 10M and 100M capacity calculations only.

Each sort run and each segment hold at most `clamp(N / 4, 4096, 500000)`
locations. At most 201 runs are required by the supported sizes, within
one 256-way merge. The scratch ceiling is 92 × (N+1) bytes. At every
segment staging callback measure the live run files in private scratch
and the concurrent temporary segment bytes in the fixture. The worker
requires the expected complete rebuild run count and peak run bytes,
then checks cleanup. These samples exclude runtime temporary files and
filesystem allocation overhead. Admission uses at most 16 MiB of maps.
The 128 MiB view limit applies per index view. Peak RSS covers all live
views, buffers, queries, runtime and the independent C# decoder. The
example sets a managed heap cap of 768 MiB (hexadecimal `30000000`).
The 1 GiB RSS budget is an external review threshold. A process above
it requires investigation even if the managed cap holds.

Phase durations are end-to-end wall and process CPU observations on a
shared host. Nested event times are cumulative within that phase.
`SegmentStaged` records the first such callback for each publication.
Its interval includes checking physical packs, run generation, merge
startup and encoding the first segment. Image read time includes hashing.
These intervals overlap and must not be added. Linux faults are cumulative
process counters. Retained bytes include historical and losing candidates.
Query timings include result validation. They do not measure storage
latency, cold media, user-file restores or throughput.

Only complete runs with every required invariant and external replay
qualify for the recorded one-million-key case. Empty or partial output,
timeouts and mismatches fail qualification. Keep physical data local.
See the [evidence record](../../docs/research/results/REPO-PUBLISH-005-EVIDENCE-20270101-001.md)
for observations and unmeasured scales.

## Optional split execution

The extended command runs **one** named stage and exits. A new stage
starts only on an explicit invocation. A receipt proves continuity of
this private lab fixture under a trusted, exclusively owned parent. It
has no meaning in the repository format. The one-million-key evidence
above was collected with the original uninterrupted worker.

```text
repo-physical <dir> <distinct> <capacity> <portable|accelerated> <stage> <start|pin> <seconds>
```

Use the same runtime and limits throughout. Record each complete JSON
response separately and check the process exit code. The first stage
requires `prepare start` and an absent fixture directory. Every following
command must pass the **next** name and the **checkpoint** SHA-256 from
the last successful response. Keep that pin outside the fixture. The
worker holds an exclusive lab lock. It verifies the receipt, absolute
path, profile, pack inventory, lengths and every previous pack SHA-256
before advancing. It also checks the active head, exact generation chain
and retained descriptors. Old pins, skipped stages and changed inputs
fail. Reopening historical views and checking all previous files are
reported separately as `resume`. Repeating this verification on larger
fixtures adds extra I/O.

Use a separate private output parent for each fixture. For example, with
the environment from the reproduction section, two small steps are

```sh
taskset -c 3 dotnet "$dll" repo-physical "$out/split" 4096 1024 accelerated prepare start 30 > "$out/step1.json"
pin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["checkpoint"])' "$out/step1.json")
taskset -c 3 dotnet "$dll" repo-physical "$out/split" 4096 1024 accelerated prepare "$pin" 30 > "$out/step2.json"
```

| Requested stage | Scope of a successful checkpoint |
|---|---|
| `prepare` | Add one pack group, at most `clamp(N / 4, capacity, 1000000)` physical frames. Read back the entire new group with the independent fixture decoder. Repeat while `next` is `prepare`. |
| `publish` | Perform complete G1 publication from verified retained packs. |
| `append` | Pin G1, force the two writers and check G2, G3, the rebase and older reader samples. |
| `compact` | Compact the selected head and inspect G4. |
| `baseline` | Hash all G4 addresses. |
| `recover` | Deny access to the derived namespace, require a failed open and perform the complete rebuild into G5. Restore the former namespace on exit. |
| `projection` | Require the exact G4 address witness and directly decode G5. |
| `verify` | Read all packs again and reconstruct the logical source digest. |
| `history` | Reopen and reconcile historical generations and sample bytes. |
| `queries` | Run all supported query sizes. Only `next=done` completes the worker. |

The admission argument gives a cooperative wall budget of 1–86,400
seconds for that command, including predecessor validation. The worker
passes cancellation to the production operations and checks elapsed
time and a 1 GiB RSS ceiling before recording success. Filesystem calls
and sorting may run past cancellation. Use an external process deadline
with cleanup margin if a hard stop is required. Treat an exit without a
successful response as incomplete. Cooperative cancellation during
`prepare` removes only the files created by that invocation. If the
preceding receipt is intact, retry using its original pin. A hard stop
or failed publishing stage may have installed files or selected a new
head. Preserve the directory for diagnosis and
restart with a new fixture if receipt and disk no longer agree. Never
infer a continuation pin from leftover files.

For a proposed larger run, call `plan` first and provision permanent and
scratch volumes with margin. At 50,000 frames per pack each preparation
group holds up to one million physical frames, with a final partial
group. These groups can be prepared separately and reused by the full
publication. **Preparation alone validates no published generation.**
The existing production publication, compaction and rebuild are each
indivisible operations. They and the two complete index scans may need
substantially longer than a short preparation group. If their budgets
are unavailable, retain the last successful pin and report the run as
incomplete at that stage. Combining smaller independent repositories
does not demonstrate a single larger repository. The Python replay
above is restricted to the specified one-million-key case.

### Split-mode control

The [small stage replay](../../docs/research/results/data/REPO-PUBLISH-005-20270101-001/stage_smoke.py)
executes the five preparation groups and nine other transitions on a
4,096-key fixture. It changes a byte in a private pack, damages a receipt,
removes the prior head, exercises stale and invalid requests and checks
that each rejection leaves its input receipt unchanged. It then compares
all observed phase roots, catalog IDs, projection and output digests and
query results with a fresh uninterrupted run. Both fixtures are retained.

```sh
taskset -c 3 python3.14 -B "$data/stage_smoke.py" "$dll" "$out/control"
```

The [10M preparation ledger](../../docs/research/results/REPO-PUBLISH-005-EVIDENCE-20270101-003.md)
checks the 202 staged packs and preserves two rejected attempts. Its
terminal receipt precedes publication of G1.
