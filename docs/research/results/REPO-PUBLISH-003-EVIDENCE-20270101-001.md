# REPO-PUBLISH-003 · Memory for two-frame publication runs

| Field | Value |
|---|---|
| EvidenceId | `REPO-PUBLISH-003/EVIDENCE-20270101-001` |
| Status | EVIDENCE_READY |
| Owners | #11, #139 and #145, PR #645 |
| Date | 2027-01-01 |
| RunId | `REPO-PUBLISH-003/RUN-20270101-001-56a28a3-linux-x64` |
| Definition SHA-256 | `8e9ce7730049b3972fc7f59abca65af4e15c8c07e6f48379ff1be36b29aee6e0` |
| Instrumented control DLL SHA-256 | `bc54112a0ebc145524f714d5ef9e8b7a45e536c8aa37969a6bc1bb97f2f65a4c` |
| Fold DLL SHA-256 | `b8db03890fbba4bc8f6eab88132bffa668b75ab408a663a901b11586f12fe427` |
| Candidate DLL SHA-256 | `41b543b9325fb6c61c180637c229c997fd01f192cc452c399f9b216297c70bb7` |
| [Raw record](data/REPO-PUBLISH-003-20270101-001/results.json) SHA-256 | `ca5f641b31441f85a845a5d2033b7543cd3ee61486a4d653c49eb2bd6935810b` |

## Hypothesis and frozen decision rule

Can the first sort run be sized to the known number of verified
locations without changing any persisted byte or raising aggregate
latency materially? See the
[protocol](../../../tools/repository-pack-lab/V1-SORT.md) for all gates.
Against the fold lane, require at least 5 MiB lower mean allocations
per append in each sequence, identical final directory hashes, and
at most 15% higher total time including explicit compaction per
profile summed across all three orders. Require the same correctness
checks and at most 1 GiB peak RSS per measured append worker.

## Comparison

The [previous trial](REPO-PUBLISH-002-EVIDENCE-20270101-001.md)
found that some small, ordinary spread writes were slower despite
a lower cost for the full sequence. Each rebuild allocated space for
65,536 sort rows, even with two incoming frames. Here the writer bounds
the run by the incoming frame count, verifies every pack and checks the
actual output count. External sorting remains available beyond the limit.

| Lane | Revision | Role |
|---|---|---|
| control | `86cdfc55cab22543765cf443119fd3c9970c0f9a` | Original instrumented baseline |
| fold | `6a6ea356372e6040d97d5a88d81aaf4f0aa6af1b` | Admission changes and L0 fold |
| candidate | `56a28a3f959cd900bb4f9231d523a714e32b1613` | Also size the sort run |

Linux x64 (Linux-6.18.64-x86_64-with-glibc2.41), AMD EPYC 9V74 80-Core Processor, logical CPU 2.
Container quota 400000 µs per 100000 µs,
32 GiB memory limit. SDK 10.0.204, .NET 10.0.8 Release JIT,
tiering disabled, Python 3.14.10. Each run uses the same driver
and changes only the repository assembly. The record includes assembly
fingerprints, seed pins, input hashes, host settings and every sample.

Time runs from a preinstalled pack through publication acknowledgement.
Each worker warms up separately. A first append starts without an
accepted predecessor on that writer. The OS may have cached pages.
Each step adds a new two-frame Raw pack with one new key and another
copy of a retained key. All lanes use direct A, Fixed24, eight L0 slots
and a 64 MiB image limit per view. Logical Linux character counters
include runtime activity and page cache hits. Allocations are cumulative
managed bytes. Neither measure is a physical storage counter.

The same pinned 128 mixed Raw/Zstd packs contain 64,000 locations,
including 6,400 extra copies. Each lane publishes 32 two-frame packs
and then compacts. Use consecutive negative payload numbers for
`spread` and values sharing the repeated key's first SHA-256 byte for
`local`. Each lane occupies each position once per profile. All use
the same 16 MiB admission map budget. Only fold versus candidate
isolates the effect of sizing the buffer.

## Results

The following table averages the three sequences for each lane.
Allocation is the mean per append, including rotation steps.
Max RSS spans the three append workers. Times in the last column
include the separately measured explicit compact.

| Profile | Lane | Alloc MiB | Max RSS MiB | Append CPU ms | 32 writes ms | Compact ms | Total ms |
|---|---|---:|---:|---:|---:|---:|---:|
| spread | control | 9.02 | 52.09 | 1,308.62 | 1,823.41 | 302.87 | 2,126.28 |
| spread | fold | 8.26 | 51.41 | 555.09 | 940.05 | 153.45 | 1,093.51 |
| spread | candidate | 1.76 | 46.14 | 720.67 | 1,317.69 | 222.85 | 1,540.54 |
| local | control | 8.74 | 52.80 | 868.30 | 1,314.75 | 138.15 | 1,452.89 |
| local | fold | 8.26 | 51.56 | 532.83 | 970.42 | 75.66 | 1,046.09 |
| local | candidate | 1.76 | 46.12 | 617.93 | 1,134.89 | 80.45 | 1,215.35 |

### All orders

Rows use the same ordinal in each profile. The orders of execution
were control, fold, candidate, then fold, candidate, control, then
candidate, control, fold. Saved allocations and time change compare
candidate with fold. Positive time changes are slower.

| Profile | Order | Control ms | Fold ms | Candidate ms | Saved MiB/append | Time change |
|---|---:|---:|---:|---:|---:|---:|
| spread | 1 | 2,247.50 | 976.95 | 1,285.66 | 6.503 | +31.6% |
| spread | 2 | 1,792.33 | 1,010.09 | 1,234.77 | 6.503 | +22.2% |
| spread | 3 | 2,338.99 | 1,293.48 | 2,101.19 | 6.503 | +62.4% |
| local | 1 | 1,621.97 | 1,021.04 | 1,168.55 | 6.503 | +14.4% |
| local | 2 | 1,540.73 | 870.91 | 1,243.28 | 6.503 | +42.8% |
| local | 3 | 1,195.98 | 1,246.31 | 1,234.22 | 6.503 | -1.0% |

* **spread** including compact, +40.9% against fold and -27.5% against control.
* **local** including compact, +16.2% against fold and -16.3% against control.

### Ordinary repeated appends

Medians over exactly the same ordinals in all three lanes. Exclude
step one and steps 9, 16, 17, 23, 25 and 30, which rotate at least one
lane. All 32 steps count towards the primary comparison.

| Profile | Lane | Calls | Wall ms | CPU ms | Stage GIX ms | Admit index ms | Sync ref ms | Allocated MiB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| spread | control | 75 | 26.96 | 14.64 | 6.35 | 9.10 | 1.02 | 8.29 |
| spread | fold | 75 | 21.94 | 11.68 | 5.91 | 5.61 | 1.11 | 8.24 |
| spread | candidate | 75 | 26.78 | 12.89 | 6.52 | 6.01 | 1.36 | 1.73 |
| local | control | 75 | 25.75 | 14.56 | 5.59 | 8.40 | 1.11 | 8.37 |
| local | fold | 75 | 24.03 | 13.92 | 6.25 | 6.55 | 1.29 | 8.24 |
| local | candidate | 75 | 29.83 | 14.06 | 7.02 | 6.59 | 1.32 | 1.73 |

### Semantic and compatibility checks

The Python decoder walked the named chain and intermediate catalogs,
checked the root and verified physical rows against the mixed packs and
all additions. The final explicit compact ran in a separate warmed
process and had to preserve the root, advance once and pass a full
C# scrub outside the timer. Old and new compaction policies may produce
different encodings of the same location set. GIX byte counters include
window reopens during admission. All retained windows still pass pin,
header, dimensions, length and SHA-256 checks. New segments get a full
structural parse. No dependency, durability or CAS check was disabled.

The candidate and fold lanes produced identical file inventories
and hashes after each compact. This includes the head, generations,
root files, intermediate and active metadata, lock and packs. The
original control has a different rotation schedule. All three lanes
agree on every root. These directory hashes are specific to the seed
namespace in this run.

| Input | Fold and candidate directory SHA-256 |
|---|---|
| spread | `98520320101c1dc6098e8729f5e017ad807bea715a6db748fd3433f059efd70b` |
| local | `6d40d39b8a76de0eac819ef0ce7d73521849c2cca47691084c2c9ed239dc14e0` |

An extra untimed comparison read every file byte after the six paired
mixed sequences, plus three appends from each of the 2M and 2.2M
seeds. The fold and candidate outputs agreed throughout. The large
cases compared 2,031 and 2,232 files respectively.

## Limitations

All 18 timed series, 576 appends and 18 explicit compactions are
included. No outliers excluded. Independent Python verification,
directory comparisons and the final full scrub run outside timers.
This is a small Linux x64 study. Sync delays and CPU scheduling
vary substantially. A reduction in allocated bytes need not imply
a proportional change in RSS or elapsed time. The large timings in
REPO-PUBLISH-002 belong to the fold revision. No 100M or 1B generation
latency, storage durability or remote throughput claim follows.

## Decision

**DEFER the smaller sort allocation.** It saved 6.50 MiB per append
and reduced peak RSS. The maximum measured across all three lanes
was 52.80 MiB. Both distributions exceeded the 15% elapsed-time limit
relative to fold. The PR therefore retains the original bounded sort
capacity. The exact candidate remains reproducible at the recorded
revision.

For the retained fold lane the aggregate time including compaction fell
48.6% on spread and 28.0% on local against the original control in this
run. Unlike REPO-PUBLISH-002, median ordinary spread latency also fell.
Both short samples remain relevant. Neither establishes a consistent
per-call improvement. A follow-up should separate runtime and
filesystem variability before selecting another allocation strategy.

## Reproduction

Each arm used a private named head and the same immutable input pins.
Use the [recorded protocol](../../../tools/repository-pack-lab/V1-SORT.md)
at `56a28a3f959cd900bb4f9231d523a714e32b1613` to rerun. From a checkout
containing this record and the measured commit, audit the saved data with

```sh
python3.14 -B tools/repository-pack-lab/v1_series.py \
  docs/research/results/data/REPO-PUBLISH-003-20270101-001/results.json --audit --verify-source
```

The offline audit checks metadata, observations and the decision.
The live trial additionally opens the actual files.
