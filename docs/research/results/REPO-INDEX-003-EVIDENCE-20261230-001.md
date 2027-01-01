# REPO-INDEX-003 · Direct or indirect physical location

**REPO-INDEX-003/EVIDENCE-20261230-001** · Refs #145 E3 and #144 · RUNNING

**DEFER layout selection.** Keep both controls. For fragmented restores
use the direct variant as the baseline for the next experiment. A smaller
reference reduced column storage by 24 bytes per physical location here.
After opening all 1,024 pack indexes in the million-entry run, retaining
them cost 64,172,032 bytes. Cache coverage can reverse the memory saving.
This is a laboratory comparison. No format, default or public API changed.

## What was measured

The [protocol and decision rule](../../../tools/repository-pack-lab/V1-LOCATIONS.md)
preceded the retained run. One process per profile built a sorted, resident
suite partition from [previously measured packs](REPO-PACK-001-EVIDENCE-20261230-004.md).
One exact lookup returns all locations in deterministic PackId order. A
and B share identical keys, ordinal columns, sparse parents and pack table.

- **A** stores all coordinates with the row, including CRC and ordinal.
- **B** resolves PackOrdinal and FrameOrdinal via the real Fixed24 reader.
  Empty-cache timing includes grouping by pack, opening mapped views,
  parsing headers and indexes, and scattering results to query order.
  Warm timing uses the same queries and preloaded metadata.
- A table entry occupies 88 managed bytes on this host. A primary entry
  occupies 64 bytes for A and 40 for B. Additional copies cost 36 or 12
  bytes respectively, including a 4-byte parent. These are array bodies
  for equivalent full answers, without a claim about a minimal wire row.

| Profile | Distinct keys | Extra copies | Packs | A bytes | B bytes | B cache bytes for all packs |
|---|---:|---:|---:|---:|---:|---:|
| single | 65,536 | 0 | 1 | 4,194,392 | 2,621,528 | 4,194,472 |
| many | 65,536 | 0 | 1,024 | 4,284,416 | 2,711,552 | 4,366,336 |
| blake | 3,600 | 400 | 16 | 246,208 | 150,208 | 258,688 |
| mixed | 57,600 | 6,400 | 128 | 3,928,064 | 2,392,064 | 4,117,504 |
| ceiling | 1,000,000 | 0 | 1,024 | 64,090,112 | 40,090,112 | 64,172,032 |

The memory rule compares **24L** saved column bytes for L locations with
**168P + 64N** bytes for P cached packs containing N frames. For ceiling,
B starts at 38.23 MiB against A's 61.12 MiB. One hit adds 62,696 bytes.
With all touched metadata retained, the 1k batch adds 44.83 MiB and the
10k batch adds 61.20 MiB, bringing B to 99.43 MiB in the latter case.
The crossover is at 37.4% of the full cache. With these 976–977 frame
packs B stays smaller up to 382 cached packs. At 383 the mix matters
and from 384 A is smaller. This is arithmetic under the tested policy,
without an RSS measurement.
Cache objects, mappings, handles, output and build scratch are excluded.
If the caller already needs the same indexes for reading payloads,
charging all of that memory exclusively to B would overstate its cost.

## Sorted batch lookup

All times in ms. Cells show the median [minimum, maximum] over four
blocks. Each warm sample is the mean of two repetitions. The hit rate
was exactly 75%. Both warm variants perform a sorted merge. Each empty
cache opened each touched pack once. No payload reads were timed.

| Profile | Queries | Locations | Packs | A | B warm | B empty |
|---|---:|---:|---:|---:|---:|---:|
| single | 1,000 | 750 | 1 | 1.631 [1.247, 8.189] | 1.764 [1.584, 2.108] | 38.674 [23.499, 72.203] |
| single | 10,000 | 7,500 | 1 | 2.445 [2.071, 4.147] | 4.034 [3.148, 4.623] | 21.538 [19.173, 38.952] |
| many | 1,000 | 750 | 750 | 1.382 [1.142, 2.300] | 2.510 [2.237, 3.647] | 34.591 [26.590, 45.674] |
| many | 10,000 | 7,500 | 1,024 | 2.252 [1.879, 3.161] | 5.370 [4.997, 7.364] | 42.574 [36.160, 65.217] |
| blake | 1,000 | 836 | 16 | 0.124 [0.103, 0.195] | 0.148 [0.143, 0.174] | 1.940 [1.572, 2.422] |
| mixed | 1,000 | 853 | 128 | 1.271 [0.984, 1.645] | 1.599 [1.445, 2.659] | 18.942 [18.573, 38.335] |
| mixed | 10,000 | 8,376 | 128 | 2.743 [1.971, 3.990] | 5.498 [4.316, 6.051] | 35.342 [26.655, 71.750] |
| ceiling | 1,000 | 750 | 750 | 36.650 [33.538, 118.636] | 48.051 [38.897, 60.216] | 518.984 [414.035, 892.392] |
| ceiling | 10,000 | 7,500 | 1,024 | 31.932 [20.060, 37.966] | 29.714 [22.799, 47.410] | 629.736 [515.307, 703.862] |

For 10,000 queries on ceiling, B with an empty cache processed 60,172,032
logical metadata bytes. This corresponds to 3,072 ranges with the current
three-range reader. A and warm B require no additional PackIndex ranges.
These are modeled logical requests, before transport coalescing, with a
primed local filesystem. The B warm and A ranges overlap. On this batch
each won twice. The median of paired warm B/A times was 1.048
[0.815, 1.388]. Dividing the two separate medians gives a different
answer. The median of paired empty B/A times was 21.74 [13.57, 29.09].
The merge can
scan almost all one million keys even at 1,000 queries. Increasing the
batch tenfold need not increase elapsed time tenfold. Four blocks on a
shared host do not support ranks for close results or tail estimates.

## Single-key lookup

Warm columns are **µs** per lookup, averaged over 4,096 repeats of the
same key. Empty-cache times are **ms** for a single lookup. A miss flips
the last bit of a real 256-bit identifier and opens zero packs. A copy
query returns a Raw location and a zstd location with the same full key.

| Profile | Query | Locations | Packs | A µs | B warm µs | B empty ms |
|---|---|---:|---:|---:|---:|---:|
| single | point | 1 | 1 | 0.338 [0.255, 0.642] | 0.395 [0.329, 0.665] | 21.752 [14.440, 49.923] |
| single | miss | 0 | 0 | 0.296 [0.243, 0.342] | 0.377 [0.333, 0.601] | 0.003 [0.002, 0.004] |
| many | point | 1 | 1 | 0.278 [0.245, 0.495] | 0.418 [0.298, 0.708] | 0.100 [0.054, 0.167] |
| many | miss | 0 | 0 | 0.370 [0.312, 0.588] | 0.302 [0.222, 0.834] | 0.003 [0.003, 0.026] |
| blake | point | 1 | 1 | 0.372 [0.282, 0.571] | 0.412 [0.326, 0.722] | 0.536 [0.209, 0.964] |
| blake | miss | 0 | 0 | 0.176 [0.166, 0.190] | 0.167 [0.164, 0.173] | 0.001 [0.000, 0.002] |
| blake | copy | 2 | 2 | 0.305 [0.240, 0.328] | 0.331 [0.312, 0.358] | 0.353 [0.239, 0.478] |
| mixed | point | 1 | 1 | 0.258 [0.251, 0.972] | 0.280 [0.276, 0.291] | 0.152 [0.107, 0.225] |
| mixed | miss | 0 | 0 | 0.234 [0.224, 0.255] | 0.247 [0.232, 0.885] | 0.001 [0.001, 0.002] |
| mixed | copy | 2 | 2 | 0.403 [0.302, 0.686] | 0.371 [0.355, 0.670] | 0.260 [0.237, 0.367] |
| ceiling | point | 1 | 1 | 0.412 [0.362, 0.581] | 0.525 [0.354, 0.638] | 0.274 [0.228, 0.377] |
| ceiling | miss | 0 | 0 | 0.357 [0.293, 0.528] | 0.453 [0.335, 0.652] | 0.004 [0.004, 0.004] |

The same logical size can imply very different cold work. At 65,536 keys
the single-pack hit needs 3,932,328 metadata bytes under B. Splitting
into 1,024 packs reduces that point lookup to 4,008 bytes but allows
a fragmented batch to open all 1,024 packs.

## Checks and boundaries

- Run `REPO-INDEX-003/RUN-20261230-001-9dfa811-linux-x64`, clean
  `9dfa8112f5420b9512df9d31f8ad83f2f590a6aa`, 2026-12-30 16:56:48 UTC.
  [Raw samples, exact queries by protocol, hashes and environment](data/REPO-INDEX-003-20261230-001/results.json).
  Five serial processes, Linux x64 overlay, AMD EPYC 9V74, shared four-CPU
  quota, 32 GiB memory ceiling, .NET SDK 10.0.204, runtime 10.0.8, Release
  JIT, tiering disabled, Python 3.14.10 and libzstd 1.5.7.
- Each worker checked its complete source projection against run 010,
  all compacted rows against the source, and rejection of the same
  ChunkId under the opposite suite. An independent Python decoder derived
  the query keys from logical bytes and verified the files. Every scenario
  matched its complete ordered answer digest and metadata accounting.
  Across 21 workloads counted once, 45,012 queries gave 33,757 hits and
  34,824 physical locations. All 84 blocks passed. Only development
  pilots and one warmup per workload were excluded.
- The same Repository and Core binaries passed 95 focused pack tests.
  The lab passed 35 Python tests including offline checks for lost copies,
  incorrect memory charges and changed projections. All 44 candidate
  conformance vectors reproduced unchanged.
- Build counters in the raw data describe construction of both controls
  together. They cannot isolate the cost of constructing B alone.
  The two layouts coexist in one process. No segment files were created.
  Mapped access covers pack sources only. No device-cold or network
  measurements, eviction, catalog, compaction, NativeAOT or billion-entry
  qualification were attempted.
- **Next for #145.** Measure a byte-bounded cache with varying locality
  and a real remote range source. Include all-hits and all-misses,
  reuse across successive requests, the payload reader's own index budget,
  segment mapping, larger scales and representative pack geometry.
  A payload offset alone cannot identify metadata for empty frames under
  Fixed24. Require a disambiguation rule before testing the hybrid. This
  first comparison does not freeze #144 or implement GlobalIndex v1.
