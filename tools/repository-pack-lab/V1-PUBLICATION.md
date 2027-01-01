# REPO-PUBLISH-001 · Small local publications

This protocol describes the measured candidate at `a8d7a96`. Check out
that revision to rerun it. [REPO-PUBLISH-002](V1-SERIES.md) measures
the later 8-byte extent table, authenticated structural reuse and L0
rotation.

Refs #11 and #139. This is a short Linux x64 Release JIT comparison for
[repository generations](../../docs/architecture/REPOSITORY-GENERATIONS-CANDIDATE.md).
Test whether a bounded physical extent map and reuse of previously
admitted cross-segment coverage reduce the cost of a small append. All
active GIX files must pass the existing direct A reader on every commit.
Retain the complete dependency and conditional publication protocol.

## Matched inputs

Use the pinned [Pack v1 scale](V1-SCALE.md) mixed and ceiling profiles.
Check the ordered pack hashes against `v1_segments.INPUT` and the stable
GIC against the independently checked [original A study](../../docs/research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md).

| Profile | Packs | Initial physical locations | Stable segments | Rows per range |
|---|---:|---:|---:|---:|
| mixed | 128 | 64,000 including 6,400 extra copies | 8 | 8,000 |
| ceiling | 1,024 | 1,000,000 | 4 | 250,000 |
| combined | 1,152 | 1,064,000 | 12 | 250,000 in L1 and 8,000 in L2 |

The combined fixture crosses the 1,048,576-entry map boundary. Python
composes it from the exact ceiling GIX pins at L1 and mixed pins at L2.
It generates the root, GIC, generation and ref without any C# writer and
requires a full C# scrub before timing. The two levels overlap on some
keys. Both original pack sets retain every physical location.

Seed once per profile outside the timing window. Clone from the same
generation for every worker. Hard-link immutable files within one local
filesystem. Copy the ref and lock separately. No delta objects exist at
the start. Use 64 MiB per index view and the row limits above in both
arms. The new path permits a separate 16 MiB map for out-of-order physical
coverage. Reserve a slice for a whole pack on its first out-of-order
frame if space permits. Route the remaining packs through the bounded
sorter. A sorter can finish in memory without writing a scratch file.

Each worker publishes three distinct preinstalled packs, one at a time,
against the preceding named head with one attempt. Each contains two raw
SHA-256 frames. The first repeats the zero payload in the initial set
(1,024 B mixed, 8 B ceiling or combined). The other is a new little-endian signed
64-bit value, −1 then −2 then −3. The PackId is SHA-256 of the ASCII
string `append/{profile}/{i}` with zero-based i. This exercises an
increasing number of copies of an existing key on successive L0 layers.
There are no CSM additions or intervening compactions.

## Timing and checks

Use a clean checkout, pin to one permitted CPU and disable tiered
compilation. Use the same newly built lab binary for both lanes. In the
control directory substitute only the Repository assembly built from
`f51663110c539fc4e4515b34e1690d9952862bdc`. Check the embedded source
revisions, workload hashes and assembly fingerprints.

Use two pairs per profile for the short screen. Alternate control first
and candidate first. Four pairs are available for a separate follow-up. Each arm
has its own child process. Exercise the JIT first against another tiny
directory, collect garbage once, then construct a fresh store over the
matched seed. Time `PublishAsync` including validation, staging, directory
barriers, named replacement and acknowledgement. Exclude fixture
preparation, post-return readback by the driver and the independent oracle.

- Keep step 1 (fresh store, no inherited receipt) separate from steps 2
  and 3 (same writer instance). Filesystem caches are uncontrolled. A fresh
  store does not represent cold storage.
- Split time at PacksReady, RefStaged and RefSwapped. The third interval
  includes staged-ref readback, admission, lock acquisition, CAS and rename.
  It cannot measure lock duration alone.
- Record wall time, process CPU, managed allocated bytes, RSS, process
  high-water RSS including warm-up, and Linux `rchar` and `wchar` deltas.
  These are logical process I/O counters including runtime activity.
  They do not measure device I/O or isolate scratch writes.
- Require the expected generation after **every** step. Independently
  generate the new GIX, GIC, root, generation and final ref bytes in
  Python. Recheck all stored packs and the pinned full stable GIX files
  after each arm. The earlier independent decoding of the stable corpus
  is reused by digest. Fail on any mismatch. Byte counters complement
  the corruption and cross-layer tests and cannot establish integrity.

## Decision fixed before timing

An invalid pin, coverage, recovery or integrity result disqualifies the
implementation. Keep all valid workers, including slower pairs. Within
each profile and launch order, compare the median over the two same-writer
steps of each worker pooled across that order. Compare separate medians
for step 1. Adopt the **local** optimization if the same-writer median
improves in both launch orders for each size, no size has a slower
first-publication median in both orders, and every measured child stays
within 1 GiB peak RSS. Otherwise defer. Retain the individual observations
and ranges. This sample supports no tail, device, remote, durability or
billion-location performance conclusion.

## Reproduction

Run from the root with .NET 10, Python 3.14 and the source revision named
in the result. Select a CPU permitted by the local affinity mask. Use an
empty output path outside both checkouts. To reuse existing identical
profiles, point `packs` at their parent directory and skip preparation.

```sh
lab=tools/repository-pack-lab
scratch=$(mktemp -d)
parent="$scratch/parent"
packs="$scratch/packs"
cpu=$(python3.14 -c 'import os; print(min(os.sched_getaffinity(0)))')
git worktree add --detach "$parent" f51663110c539fc4e4515b34e1690d9952862bdc
dotnet build "$parent/src/ChunkShift.Repository" -c Release -t:Rebuild
dotnet build "$lab" -c Release -t:Rebuild
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
for profile in mixed ceiling
do
    dotnet "$dll" v1-scale prepare "$profile" "$packs/$profile"
done
python3.14 -B "$lab/v1_publication.py" "$scratch/run" --packs "$packs" \
    --parent "$parent" --cpu "$cpu" --pairs 2 --sequence 001
python3.14 -B "$lab/v1_publication.py" "$scratch/run/results.json" --audit
```

The offline audit reconstructs the expected pins and checks launch order,
phase accounting, the recorded source fingerprint and the decision. Use
`--verify-source` with `--audit` for a separate comparison against the
measured Git commit when the complete history is available.
It cannot replay physical reads from a removed work directory or reproduce
the measured time.
