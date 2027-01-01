# REPO-VERIFY-002 · exact frame verification reuse

**REPO-VERIFY-002/EVIDENCE-20270101-001** · 2027-01-01 · ADOPT (opt-in prototype only)

[Issue #139](https://github.com/definitely-stable/ChunkShift/issues/139)
and [implementation PR #646](https://github.com/definitely-stable/ChunkShift/pull/646).
Related #11, #13, #144, #145 and #148.
[Trust contract](../../architecture/REPOSITORY-READER-VERIFICATION-20270101.md) ·
[September–December review](../REPOSITORY-VERIFICATION-PRACTICE-20261231.md) ·
[Frozen protocol](https://github.com/definitely-stable/ChunkShift/blob/0eb45d964805611473a88babd2ee3c8bf0341e34/tools/repository-verification-lab/README.md) ·
[Follow-up protocol](https://github.com/definitely-stable/ChunkShift/blob/a4d0570b5a0b2f73af57d397b3a766fe26886661/tools/repository-verification-lab/README.md#bounded-buffer-reuse-follow-up).

## Question and decision rule

Can a private, byte-exact witness reduce CPU **and** elapsed time for
repeated logical reads while re-reading the frame, validating location
eligibility and protecting caller ownership?

Fail the affected path on any integrity, equality, invalidation, accounting
or budget discrepancy. For a given format and suite, require median paired
C/B and C/D elapsed and process CPU ratios ≤0.90 in the hot phase for **all**
reader counts and runtimes. Assess a sequential default only with representative
traces and cold open + sweep elapsed ≤1.05 and allocations ≤1.10 of B in
every cell. No ordinal indicator alone can authorize a hit.

The first dataset showed high first-pass allocations. Before the second
series, require a reduction of at least 20% in median C allocated bytes
for **each** first and mixed configuration without changing hit counts
or ownership. Require the paired hot gate to pass in **both** series
for any repeated-read recommendation. Do not attribute timing changes
between independent processes to the allocation change.

## Dataset

[Original manifest](data/REPO-VERIFY-002-20270101-001/original/manifest.json)
and [recycling manifest](data/REPO-VERIFY-002-20270101-001/reused/manifest.json)
contain the
full RunIds, UTC timestamps, platform, SDK, runtime, commands, candidate and
protocol fingerprints, per-frame stored lengths, sample files and their SHA-256
digests. All twelve collected runs are included.

| RunId within REPO-VERIFY-002 | Runtime | Mode |
| --- | --- | --- |
| [RUN-20270101-001-0eb45d9-linux-x64](data/REPO-VERIFY-002-20270101-001/original/ordinals-net10.0.tsv) | .NET 10.0.16 X64 | original ordinals |
| [RUN-20270101-002-0eb45d9-linux-x64](data/REPO-VERIFY-002-20270101-001/original/ordinals-net11.0.tsv) | .NET 11.0.1 X64 | original ordinals |
| [RUN-20270101-003-0eb45d9-linux-x64](data/REPO-VERIFY-002-20270101-001/original/raw-net10.0.tsv) | .NET 10.0.16 X64 | original raw |
| [RUN-20270101-004-0eb45d9-linux-x64](data/REPO-VERIFY-002-20270101-001/original/raw-net11.0.tsv) | .NET 11.0.1 X64 | original raw |
| [RUN-20270101-005-0eb45d9-linux-x64](data/REPO-VERIFY-002-20270101-001/original/zstd-net10.0.tsv) | .NET 10.0.16 X64 | original zstd |
| [RUN-20270101-006-0eb45d9-linux-x64](data/REPO-VERIFY-002-20270101-001/original/zstd-net11.0.tsv) | .NET 11.0.1 X64 | original zstd |
| [RUN-20270101-007-a4d0570-linux-x64](data/REPO-VERIFY-002-20270101-001/reused/ordinals-net10.0.tsv) | .NET 10.0.16 X64 | reused ordinals |
| [RUN-20270101-008-a4d0570-linux-x64](data/REPO-VERIFY-002-20270101-001/reused/ordinals-net11.0.tsv) | .NET 11.0.1 X64 | reused ordinals |
| [RUN-20270101-009-a4d0570-linux-x64](data/REPO-VERIFY-002-20270101-001/reused/raw-net10.0.tsv) | .NET 10.0.16 X64 | reused raw |
| [RUN-20270101-010-a4d0570-linux-x64](data/REPO-VERIFY-002-20270101-001/reused/raw-net11.0.tsv) | .NET 11.0.1 X64 | reused raw |
| [RUN-20270101-011-a4d0570-linux-x64](data/REPO-VERIFY-002-20270101-001/reused/zstd-net10.0.tsv) | .NET 10.0.16 X64 | reused zstd |
| [RUN-20270101-012-a4d0570-linux-x64](data/REPO-VERIFY-002-20270101-001/reused/zstd-net11.0.tsv) | .NET 11.0.1 X64 | reused zstd |

Measured clean commits
[0eb45d9](https://github.com/definitely-stable/ChunkShift/commit/0eb45d964805611473a88babd2ee3c8bf0341e34)
(original) and
[a4d0570](https://github.com/definitely-stable/ChunkShift/commit/a4d0570b5a0b2f73af57d397b3a766fe26886661)
(recycling) on main base `4f73788`. Raw P0 uses main. Zstd additionally uses
the [pinned #645 sources](https://github.com/definitely-stable/ChunkShift/commit/b86e4db1c94929af7c6c977b1b57a65621d11623)
in an isolated archive with the main dependency versions (Blake3 3.1.0,
ZstdSharp.Port 0.9.1), Fixed24 and direct A. Linux x64, AMD EPYC 9V74,
four logical processors by quota and runtime setting, 32 GiB cgroup limit,
SDK 11.0.101, Release JIT without tiering. One local process per RunId.
Timings exclude compilation, writer, publication, warmup and final full GC.
One warmup per reader configuration and lane and one per indicator.
No trimming or selective reruns.

Each fixture has 64 unique 64 KiB frames, with corpus and physical SHA-256
recorded per row. All lanes share the same pack for each suite within a
run. The physical ID is random. The controls and candidate use the same
CRC acceleration. B calls the existing verified reader. D and C both use
the new reader with the same representation-binding and ownership checks.
D disables admission. C keeps up to 16 entries or 2 MiB per reader.
C/D isolates reuse. For #645 C/B also includes different handle options
and I/O paths. Returning, copying and comparing all outputs against the
source is timed on every lane.

The following tables show the final implementation with recycling.
Both series used six balanced orders. For each phase, throughput divides total
logical MiB by median elapsed seconds. B/C cells show separate medians in
that order. Ratio columns take the median of the six **paired** ratios,
so they can differ from quotients of medians. Wall time is per group of
concurrent readers. CPU time is for the process. With six samples the
empirical nearest-rank p95 is the maximum, a noisy extreme.

## Repeated reads

Each reader makes 384 random reads of the 16 frames still resident after
the sweep. All are hits in C. The reader avoids hashing 25,165,824 logical
bytes per reader (96 MiB across four). B and D verify every request.
No lane avoids the physical frame read. C also avoids repeated CRC work
and, for Zstd, representation hashes and decompression. No full-open or
scrub work is credited to the avoided counts.

| Format, suite | .NET | Readers | B/C MiB/s | B/C CPU ms | C/B wall | C/D wall | C/B CPU | C/D CPU | C p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| raw, blake3 | 10 | 1 | 786 / 945 | 44.29 / 38.35 | 0.832 | 0.725 | 0.917 | 0.915 | 45.50 |
| raw, blake3 | 11 | 1 | 782 / 1390 | 39.59 / 25.54 | 0.585 | 0.574 | 0.591 | 0.683 | 38.34 |
| raw, blake3 | 10 | 4 | 1605 / 1784 | 176.53 / 128.78 | 0.935 | 0.974 | 0.738 | 0.804 | 74.08 |
| raw, blake3 | 11 | 4 | 1646 / 2290 | 146.37 / 83.92 | 0.762 | 0.759 | 0.566 | 0.560 | 54.95 |
| raw, sha256 | 10 | 1 | 256 / 835 | 116.04 / 38.32 | 0.301 | 0.412 | 0.315 | 0.418 | 46.35 |
| raw, sha256 | 11 | 1 | 513 / 1436 | 63.10 / 27.09 | 0.380 | 0.344 | 0.468 | 0.418 | 26.70 |
| raw, sha256 | 10 | 4 | 777 / 1455 | 332.97 / 151.59 | 0.480 | 0.504 | 0.382 | 0.366 | 111.22 |
| raw, sha256 | 11 | 4 | 1046 / 2203 | 269.74 / 99.66 | 0.516 | 0.427 | 0.384 | 0.304 | 88.68 |
| zstd, blake3 | 10 | 1 | 402 / 624 | 73.48 / 49.05 | 0.569 | 0.614 | 0.543 | 0.601 | 59.84 |
| zstd, blake3 | 11 | 1 | 958 / 1833 | 38.11 / 21.82 | 0.547 | 0.449 | 0.577 | 0.488 | 24.98 |
| zstd, blake3 | 10 | 4 | 2722 / 3485 | 106.71 / 67.38 | 0.629 | 0.609 | 0.543 | 0.515 | 46.86 |
| zstd, blake3 | 11 | 4 | 2084 / 3414 | 128.69 / 65.26 | 0.688 | 0.466 | 0.541 | 0.388 | 54.12 |
| zstd, sha256 | 10 | 1 | 201 / 697 | 144.12 / 46.32 | 0.265 | 0.302 | 0.291 | 0.323 | 68.99 |
| zstd, sha256 | 11 | 1 | 449 / 1353 | 67.88 / 24.36 | 0.298 | 0.291 | 0.345 | 0.324 | 25.31 |
| zstd, sha256 | 10 | 4 | 1106 / 2047 | 238.84 / 94.65 | 0.655 | 0.624 | 0.453 | 0.402 | 123.27 |
| zstd, sha256 | 11 | 4 | 934 / 2618 | 280.91 / 81.85 | 0.417 | 0.365 | 0.330 | 0.297 | 48.64 |

## First pass and mixed requests

The first sweep reads 4 MiB per reader once and has zero hits in every
lane. Cold throughput includes open and the sweep, excluding synthesis and
publication. These are empty-reader measurements with a warm OS page cache.
Mixed requests start from the hot set and draw 128 keys per reader from
all 64 frames. C gets 24/128 hits with one reader and 109/512 with four,
avoiding 1,572,864 and 7,143,424 logical hash bytes respectively.

| Format, suite | .NET | Readers | Open B/C ms | Sweep B/C ms | Cold B/C MiB/s | Cold C/B wall | Cold C/B alloc | Mixed C/B wall | Mixed C/B CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| raw, blake3 | 10 | 1 | 10.36 / 10.16 | 5.82 / 6.23 | 247 / 251 | 0.973 | 1.249 | 1.102 | 0.974 |
| raw, blake3 | 11 | 1 | 9.31 / 9.07 | 5.42 / 7.23 | 272 / 249 | 1.097 | 1.249 | 1.095 | 1.030 |
| raw, blake3 | 10 | 4 | 18.89 / 18.74 | 14.92 / 16.67 | 488 / 457 | 1.035 | 1.249 | 1.609 | 1.213 |
| raw, blake3 | 11 | 4 | 17.80 / 15.12 | 13.07 / 14.05 | 545 / 552 | 1.031 | 1.249 | 1.123 | 1.192 |
| raw, sha256 | 10 | 1 | 16.24 / 15.12 | 12.72 / 12.13 | 138 / 150 | 1.196 | 1.251 | 0.878 | 0.948 |
| raw, sha256 | 11 | 1 | 10.34 / 10.86 | 7.47 / 9.76 | 233 / 179 | 1.134 | 1.249 | 1.253 | 1.191 |
| raw, sha256 | 10 | 4 | 33.99 / 21.00 | 29.36 / 20.06 | 282 / 394 | 0.721 | 1.249 | 1.282 | 1.364 |
| raw, sha256 | 11 | 4 | 17.72 / 21.30 | 18.31 / 21.10 | 459 / 360 | 1.058 | 1.249 | 1.118 | 0.907 |
| zstd, blake3 | 10 | 1 | 5.87 / 9.51 | 6.53 / 11.92 | 287 / 167 | 1.453 | 1.174 | 1.164 | 1.044 |
| zstd, blake3 | 11 | 1 | 3.34 / 4.14 | 4.87 / 5.82 | 487 / 408 | 1.201 | 1.174 | 1.257 | 1.075 |
| zstd, blake3 | 10 | 4 | 6.68 / 8.60 | 8.55 / 11.90 | 1017 / 840 | 1.309 | 1.174 | 1.512 | 1.183 |
| zstd, blake3 | 11 | 4 | 9.33 / 6.25 | 10.98 / 9.25 | 751 / 889 | 0.921 | 1.174 | 1.200 | 1.058 |
| zstd, sha256 | 10 | 1 | 10.09 / 10.08 | 30.22 / 14.86 | 101 / 158 | 0.647 | 1.175 | 1.126 | 1.107 |
| zstd, sha256 | 11 | 1 | 5.82 / 7.18 | 7.40 / 12.30 | 303 / 204 | 1.214 | 1.173 | 1.154 | 1.123 |
| zstd, sha256 | 10 | 4 | 12.12 / 11.76 | 15.61 / 18.58 | 536 / 502 | 1.083 | 1.173 | 1.420 | 1.500 |
| zstd, sha256 | 11 | 4 | 11.25 / 12.61 | 16.89 / 17.03 | 499 / 497 | 1.006 | 1.173 | 1.166 | 1.117 |

## Memory

Private payload is measured directly. The other memory figures below
cover the entire process. RSS is sampled after the mixed phase. Live
managed bytes follow a separate full GC with all readers alive. Small
differences include runtime noise. Allocations cover the timed phase
and include caller results. All values are MiB.

| Format, suite | .NET | Readers | Live B / D / C MiB | RSS B / D / C MiB | Retained C MiB | Hot B/C allocated MiB | Mixed B/C allocated MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| raw, blake3 | 10 | 1 | 4.79 / 4.80 / 5.80 | 76.87 / 76.43 / 76.43 | 1.00 | 24.20 / 24.20 | 8.07 / 8.08 |
| raw, blake3 | 11 | 1 | 4.69 / 4.69 / 5.69 | 75.52 / 76.56 / 74.67 | 1.00 | 24.19 / 24.19 | 8.06 / 8.07 |
| raw, blake3 | 10 | 4 | 4.82 / 4.82 / 8.83 | 77.11 / 75.26 / 83.14 | 4.00 | 96.80 / 96.82 | 32.27 / 32.31 |
| raw, blake3 | 11 | 4 | 4.71 / 4.71 / 8.73 | 80.21 / 78.44 / 83.71 | 4.00 | 96.79 / 96.82 | 32.27 / 32.31 |
| raw, sha256 | 10 | 1 | 4.43 / 4.43 / 5.43 | 73.04 / 73.02 / 73.02 | 1.00 | 24.18 / 24.19 | 8.06 / 8.07 |
| raw, sha256 | 11 | 1 | 4.38 / 4.38 / 5.38 | 69.30 / 68.94 / 68.94 | 1.00 | 24.20 / 24.18 | 8.07 / 8.08 |
| raw, sha256 | 10 | 4 | 4.80 / 4.80 / 8.81 | 75.95 / 72.31 / 77.88 | 4.00 | 96.80 / 96.82 | 32.27 / 32.31 |
| raw, sha256 | 11 | 4 | 4.69 / 4.69 / 8.70 | 77.15 / 73.32 / 77.42 | 4.00 | 96.80 / 96.81 | 32.26 / 32.31 |
| zstd, blake3 | 10 | 1 | 4.35 / 4.34 / 5.58 | 83.92 / 82.00 / 82.00 | 1.25 | 32.79 / 30.56 | 10.94 / 10.75 |
| zstd, blake3 | 11 | 1 | 4.31 / 4.31 / 5.54 | 83.47 / 83.45 / 83.29 | 1.25 | 32.77 / 30.54 | 10.93 / 10.74 |
| zstd, blake3 | 10 | 4 | 4.38 / 4.39 / 9.39 | 85.11 / 82.97 / 86.80 | 5.00 | 131.25 / 122.31 | 43.75 / 42.95 |
| zstd, blake3 | 11 | 4 | 4.35 / 4.36 / 9.35 | 84.70 / 82.89 / 87.18 | 5.00 | 131.22 / 122.28 | 43.74 / 42.94 |
| zstd, sha256 | 10 | 1 | 4.28 / 4.28 / 5.52 | 79.34 / 79.22 / 77.15 | 1.25 | 32.79 / 30.57 | 10.92 / 10.74 |
| zstd, sha256 | 11 | 1 | 4.23 / 4.23 / 5.47 | 78.80 / 78.82 / 78.78 | 1.25 | 32.83 / 30.56 | 10.95 / 10.75 |
| zstd, sha256 | 10 | 4 | 4.35 / 4.36 / 9.36 | 82.24 / 78.22 / 85.88 | 5.00 | 131.36 / 122.31 | 43.79 / 42.97 |
| zstd, sha256 | 11 | 4 | 4.31 / 4.32 / 9.32 | 81.74 / 78.05 / 83.60 | 5.00 | 131.32 / 122.29 | 43.78 / 42.97 |

For raw frames C retains 1,048,576 bytes per reader. For Zstd the 16
entries contain 1,048,576 decoded bytes plus 262,512 stored bytes.
Private witnesses cost 65,536 or 81,943 payload bytes per entry here.
The extra per-pack Zstd bindings cost 2,048 bytes for 64 frames and
live in D and C. Open scratch is temporary. Index windows, dictionary,
FIFO, object headers and runtime state are additional. Subtracting D's
median live heap from C's gives roughly 1.00 MiB raw and 1.24 MiB Zstd
for one reader, 4.01 and 5.00 MiB respectively for four. Sampled RSS
includes retained runtime pages and is unsuitable for exact accounting.

### Effect of reusing detached arrays

The original C allocated about 1.99× B on cold raw reads and 1.71× B
on cold Zstd reads. Even with recycling, the first reader population
still costs storage. Final ratios are about 1.25× and 1.17×. For equal
lengths the following decreases in median C allocation were measured
relative to the original C. The ranges cover both suites, runtimes and
reader counts. No buffer is kept beyond the FIFO for reuse.

| Format | First sweep reduction | Mixed reduction |
| --- | ---: | ---: |
| Raw | 37.31–37.34% | 43.81–44.64% |
| Zstd | 31.74–31.79% | 36.96–37.72% |

**ADOPT** detached-array recycling within this reader. Every configured
cell met the allocation rule. Variable-size frames can miss reuse and
must still observe both caps. No claim about lower elapsed time follows
from this cross-process comparison.

## Exact membership only

Median structure bytes in both series. Timings are final-series medians
in ns per probe, reported in .NET 10 / .NET 11 order. Insert timing,
bytes per touched ordinal and all five individual samples are in the TSVs.

| Touched ordinals | Flat bitmap | Pre-sized HashSet | Block bitmap | Flat ns | Set ns | Block ns |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 128 | 125,024 | 2,216 | 53,976 | 2.13 / 2.29 | 14.96 / 24.71 | 6.74 / 10.82 |
| 750,000 | 125,024 | 12,918,568 | 133,304 | 2.18 / 2.28 | 125.01 / 117.57 | 4.58 / 4.36 |

One million possible ordinals. HashSet has the favorable exact capacity
hint. The two-level structure allocates 4096-bit blocks on demand. A full
boolean oracle checks the entire domain, including misses, for every
structure. None retains an array witness or proves location eligibility.
A static membership comparison cannot justify a verification bypass.

## Validation and decisions

The C# harness compared every returned array to the input. The Python
audit independently replayed every access, FIFO eviction, hit, retained
byte and logical verification count across 2,304 reader rows, and checked
120 indicator rows. Replaying both series produced the same semantic
fields. Eight negative controls per series rejected changed payload,
hit count, charge, duplicate row, absent row, lane reordering, duplicate
RunId and missing run. The altered numeric rows were resealed with new
file hashes, so a checksum-only verifier would miss them.

```sh
lab=tools/repository-verification-lab
data=docs/research/results/data/REPO-VERIFY-002-20270101-001
python3.14 -B "$lab/audit.py" "$data/original"
python3.14 -B "$lab/audit.py" "$data/reused"
python3.14 -B "$lab/compare.py" "$data/original" "$data/reused"
python3.14 -B "$lab/test_audit.py"
```

| Workload | Largest paired hot ratio across B and D, wall and CPU, both series | Decision |
| --- | ---: | --- |
| Raw SHA-256 | 0.704 | ADOPT opt-in |
| Zstd SHA-256 | 0.818 | ADOPT opt-in |
| Zstd BLAKE3 | 0.688 | ADOPT opt-in |
| Raw BLAKE3 | 1.040 | DEFER |

Raw BLAKE3 missed the threshold even on the final implementation, with
C/D elapsed 0.974 for four .NET 10 readers. The original C/B reached
1.040 on that configuration. Retain the result alongside the wins.

**DEFER** a default, mixed and one-pass adoption. The final mixed wall
ratio C/B spans 0.878–1.609 raw and 1.126–1.512 Zstd. At 19–21% hits,
copying, fresh I/O, location checks, occasional eviction and compressed
miss verification can exceed the savings. Cold allocation fails the
default gate and no representative trace was used. Six permutations on
a shared Linux host with small deterministic files cannot establish a
universal threshold for real restores, storage hardware or remote I/O.
Next measure locality, variable frame sizes and reuse distance in real
restore traces before proposing automatic admission.

**REJECT** bare ordinal or ChunkId membership as integrity authority,
including probabilistic positives. No persistent, cross-reader or
cross-generation proof, authenticated partial range or signature claim.
No changes to Core verification, Fixed24, direct A or public defaults.
