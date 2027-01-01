# REPO-PUBLISH-006 · Ordering runs in verified index publication

**REPO-PUBLISH-006/EVIDENCE-20270101-001** · Refs #11 and #145 · 2027-01-01.

**DEFER** both 12-bit partition variants and the simpler full-span variant.
Keep the existing comparator and Array.Sort for direct A. Fixed24, physical
checks, ordinals, spill format and generation semantics remain unchanged.
The full-span option deserves the next controlled comparison, given its lower
CPU to the first staged segment in both launch orders. Neither the two
physical pairs nor the mixed-input controls establish a reliable overall gain.

[All observations, definitions, SHA-256 pins and checks](data/REPO-PUBLISH-006-20270101-001/results.json) ·
[Physical 10M and 100M reservation model](data/REPO-PUBLISH-006-20270101-001/PLAN-10M-100M.md)

## Rule and method

Require exact physical and logical agreement, bounded memory, repeatable
benefit in both launch orders on real production paths and no unexplained
material regression on mixed or skewed inputs. Require a reason to partition
beyond switching sort APIs. Record every completed physical run. Keep each
revision separate. The original protocol and amendments precede their
respective trials and are embedded in the evidence.

Use the REPO-PUBLISH-005 physical worker at `9b28f18`. Only the repository
assembly varies. The worker and baseline were built just before committing
the staged worker. Their version strings contain `607a97e`. The portable
PDBs contain the worker and sort source hashes of the recorded tree. There
are no library source changes between these commits. The candidate builds
have `9b28f18` version strings. See `binaryProvenance` and the per-run hashes.
Debian 13, Linux x64, AMD EPYC 9V74, one logical CPU pinned on a shared
host, SDK 11.0.101, Release .NET 10.0.16 JIT, tiering disabled, a 768 MiB
managed heap cap, tmpfs scratch and CPython 3.14.10. These checks cover one
host and runtime. They do not measure cold media or NativeAOT performance.

Each series launches array, candidate, candidate, array in four fresh
processes. Each process creates its own repository containing 100,000
distinct UInt32LE objects and an alternate zero, SHA-256 identities,
four actual Raw Fixed24 packs and 100,001 addresses. G1 publishes 97,952
addresses. Two appends, one rebase and compaction precede complete loss
of the current index namespace and G5 recovery. Every run checks all
physical bytes, ordinals and ordered index rows, prior readers, history,
point queries and sorted 1k and 10k batches. Python compares all
deterministic roots, catalogs, pack and index contents including repeated
files, shape, query results, scratch, footprint and logical digest.
Namespace identifiers vary by design. Outside timing, Python independently
checks the first candidate in each series through every G5 location.

All three overlays affect default logical ordering at 8,192 rows and above.
Custom physical ordering and smaller runs keep their previous comparator.

* **v1** combines the suite check with counting the first 12 big-endian
  bits of the ChunkId. Mixed suites or a prefix above half fall back to
  Array.Sort before any move.
* **v2** checks the entire suite before allocating the histogram and uses
  full Span.Sort for mixed and skewed runs. Both partition variants reuse
  two 4,096-entry integer tables in one 32 KiB array. Every placement
  consumes one slot. Each bucket then uses the complete ChunkId and
  PackId comparison through Span.Sort.
* **plain** calls full Span.Sort directly, without partitioning or tables.

## Physical results

Each pair compares adjacent processes in launch order, B/A in each case.
Times are milliseconds. Per-lane medians use the two observations within
that series. The first interval runs from PacksReady, or phase start for
recovery, through the first SegmentStaged callback. It includes pack checks,
run generation, merge startup and segment encoding. It overlaps the full
phase. The two G1 and G5 intervals are summed per process before comparison.

| Candidate | G1 + G5 CPU, array → candidate | CPU change in each pair | G1 + G5 wall, array → candidate | First intervals CPU, array → candidate |
| --- | ---: | ---: | ---: | ---: |
| v1 | 4,598 → 4,734 | −14.5%, +19.0% | 8,396 → 8,062 | 3,015 → 2,757 |
| v2 | 3,840 → 4,894 | +52.8%, +4.7% | 4,810 → 6,608 | 2,379 → 3,070 |
| plain | 7,068 → 6,542 | +0.3%, −17.1% | 9,375 → 9,551 | 5,007 → 3,985 |

| Candidate | G1 CPU | G5 CPU | Lifecycle CPU | Lifecycle wall | G1 + G5 allocation change | Peak process RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| v1 | 3,056 → 2,878 | 1,543 → 1,856 | +6.3% | +12.9% | +70,632 B | 110.93 → 105.75 |
| v2 | 2,589 → 2,656 | 1,251 → 2,238 | +33.3% | +39.4% | +50,372 B | 111.49 → 138.09 |
| plain | 4,567 → 4,218 | 2,502 → 2,324 | −2.8% | +1.7% | +9,236 B | 124.67 → 108.38 |

In the worst v2 recovery pair, CPU increased from 1,489 to 3,054 ms.
Unchanged phases also varied substantially. For example, history CPU
spanned roughly 516–1,890 ms in this series. RSS peaks cover all phases,
including historical views. They cannot be attributed to the histogram.
For plain, the summed first intervals used 15.6% and 26.1% less CPU.
One recovery took 12.0% more CPU, and whole-lifecycle wall time increased
in both pairs. No percentile or causal latency conclusion follows.

All 12 semantic fingerprints equal
`564aca3ad731c84d8db41dae836f12f65f3555afba57b2ce319d766ddd4923d4`.
The three independent replays each matched five rebuilt segments and
100,001 addresses. All three builds passed the same 78 focused .NET 10
index recovery cases, including 15 experimental cases for sort thresholds,
skew, late suite changes, alternates, cycles, scratch limits and cancellation.

## Synthetic and warm diagnostics

The in-memory probe compares Array.Sort, direct Span.Sort and the current
partition overlay with identical preloaded input and emission checks.
All output rows must match the full array order. Each revision has six
warmup calls per size, followed by two rotated six-call blocks per shape.
The measured interval includes sort and emission. It excludes setup.
The evidence contains all 312 observations, including warmups, all nine
32,768-row shapes and three repeated 65,536-row stress shapes.

| Keys | Shape | v1 CPU ratio to array | v2 CPU ratio to array |
| ---: | --- | ---: | ---: |
| 32,768 | Spread | 0.340 | 0.162 |
| 32,768 | Suite change at end | 1.625 | 0.872 |
| 32,768 | Single prefix | 1.196 | 0.757 |
| 32,768 | Two equal prefixes | 0.848 | 0.782 |
| 65,536 | Suite change at end | 1.262 | 1.144 |
| 65,536 | Single prefix | 0.821 | 0.818 |
| 65,536 | Two equal prefixes | 0.660 | 1.101 |

The 32,768-row spread medians for v2 were 294 ms array, 134 ms direct
span and 48 ms partitioned. The mixed-suite stress case still cost 14.4%
more CPU at 65,536 rows. The worst single v2 stress ratio was 1.808 on
a shared prefix. Observed v2 allocations during the timed scope were
32,792 bytes with tables and zero on the mixed-suite fallback.

An additional diagnostic reused the independently checked four-pack
corpus from v2. Each process executed three fresh publish and rebuild
cycles in candidate, array, array, candidate process order. The first
cycle of each process was retained as warmup. The eight remaining
observations showed a lower combined median CPU (2,572 → 1,817 ms),
but one publication took 40.7% more CPU. This reduced workload publishes
all packs at once. It omits rebase, compaction, history and queries.
It cannot supersede the full lifecycle.

## Next decision

If more measurements are justified, isolate full Span.Sort first on a
quiet host. Alternate orders, distinguish process startup from steady
state, measure both logical sort and physical admission separately, and
keep the same semantic checks. Include a corpus crossing the 16 MiB
ordinal map before projecting to larger sizes. Defer the extra partition
code unless it adds a repeatable gain over that simpler control with
acceptable mixed, skewed and alternate-location behavior.
