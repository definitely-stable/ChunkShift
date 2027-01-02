# Repository GlobalIndex v1 qualification

**2027-01-02 · [#145](https://github.com/definitely-stable/ChunkShift/issues/145) · ADOPT direct A for internal use. DEFER format freeze and production sizing.**

Review of `a6705df756d9cb6fda6f2682e97f6179ad63ef09` with the
[physical generation follow-up](https://github.com/definitely-stable/ChunkShift/pull/679). Scope follows
[RFC-0001 §§12.1, 12.4–12.8](RFC-0001-target-architecture-2026.md#12-repository-architecture),
[PLAN](../../PLAN.md), the [roadmap](../../ROADMAP.md) and
[R0 gates](REPOSITORY-R0-PREFLIGHT-20261124.md#pre-registered-experimental-gates).
The index is derived. A trusted ref selects immutable membership. Losing
that selection cannot be repaired by listing packs. A hit still requires
[physical verification at use](REPOSITORY-GENERATIONS-CANDIDATE.md#pinned-reads-verification-and-repair).
[Fixed24](PACK-V1-CANDIDATE.md), logical identities and the public API are unchanged.

## Acceptance

Rows follow the issue checklist. Each is covered within the stated scope.
Measurements apply to the revisions in the linked records.
The [experiment registry](../research/EXPERIMENT-INDEX.md) retains the broader comparisons.

| # | Criterion | Implementation and check |
|---:|---|---|
| 1 | Binary identity | [GIX and GIC](GLOBAL-INDEX-V1-CANDIDATE.md#binary-conventions) have separate magic, version, counts and SHA-256 identities. [Reader](../../src/ChunkShift.Repository/Indexes/IndexWire.cs) checks length, footer and external pin. [Negative cases](../../tests/ChunkShift.Repository.Tests/Indexes/SegmentAdversarialTests.cs) include resealed corruption. |
| 2 | Pack interning | [Columns](GLOBAL-INDEX-V1-CANDIDATE.md#segment) use a segment-local u32 PackOrdinal into sorted 76 B descriptors. [Independent reader](../../tools/repository-pack-lab/v1_segment_oracle.py) checks ordinals and pack identities. |
| 3 | Fixed-width SoA | [IndexSegment](../../src/ChunkShift.Repository/Indexes/IndexSegment.cs) separates 32 B keys by suite from direct location columns. [Measured size](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md) is 62 B per primary before tables and framing. |
| 4 | Bounded immutable segments | [Limits](../../src/ChunkShift.Repository/Indexes/IndexLimits.cs) cap bytes, rows, packs, levels, copies and scratch. [Admission](../../src/ChunkShift.Repository/Indexes/IndexStore.cs) checks coverage across segments. [Partition tests](../../tests/ChunkShift.Repository.Tests/Indexes/IndexPartitionTests.cs) distinguish soft cut targets from hard ceilings. |
| 5 | L0 and stable levels | [Catalog](../../src/ChunkShift.Repository/Indexes/IndexCatalog.cs) permits bounded overlapping deltas and disjoint ordered ranges per stable level. A point needs at most one matching range per stable level. |
| 6 | Metadata compaction | [Compact](../../src/ChunkShift.Repository/Indexes/IndexRebuilder.cs) merges deltas with intersecting L1 ranges and retains unrelated pins. [Tests](../../tests/ChunkShift.Repository.Tests/Indexes/IndexCatalogTests.cs) remove payload files. The [64k trial](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md) read 4,007,680 and installed 3,867,392 segment bytes. |
| 7 | Generation publication | [CatalogGeneration](../../src/ChunkShift.Repository/Catalogs/CatalogGeneration.cs) pins root and projection. [TrySwapAsync](../../src/ChunkShift.Repository/Catalogs/PublicationFiles.cs) conditionally replaces the 128 B named ref last. The standalone 72 B index head has no repository authority. |
| 8 | Exact point and batch | [GlobalIndex](../../src/ChunkShift.Repository/Indexes/GlobalIndex.cs) uses exact keys and sorted distinct batch input. Verified layer cursors preserve query positions and distinct copies. Discard partial output on failure. [Multilayer tests](../../tests/ChunkShift.Repository.Tests/Indexes/MultilayerBatchTests.cs) cover gaps and ties. |
| 9 | Sparse alternatives | Each extra costs 34 B including its parent. [Merge rules](GLOBAL-INDEX-V1-CANDIDATE.md#lookup-and-change) collapse identical hits and reject contradictions. Replacement generations express retirement. [#146](REPOSITORY-LOCALITY-146.md) owns selection policy. |
| 10 | Pack-derived recovery | [Rebuild](../../src/ChunkShift.Repository/Indexes/IndexRebuilder.cs) verifies retained packs and [externally sorts](../../src/ChunkShift.Repository/Indexes/LocationSort.cs) locations. [Tests](../../tests/ChunkShift.Repository.Tests/Indexes/IndexRecoveryTests.cs) cover both suites and substitution. [Four generations](../research/results/REPO-PUBLISH-004-EVIDENCE-20270101-001.md) include actual index loss, recovery and byte comparison. |
| 11 | Crash and concurrency | [Standalone probe](../../tools/repository-pack-lab/v1_index_process.py) covers eight compaction exits and a writer race. [Repository probe](../../tools/repository-pack-lab/v1_repository_process.py) covers 13 publication cuts, a separate manifest installation cut and three compaction cuts, [stale rebase](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationFailureTests.cs), pinned readers, lost acknowledgement and missing or damaged metadata. [Prior checks](REPOSITORY-GENERATIONS-CANDIDATE.md#reproduction-and-review) assume cooperative local writers and atomic replacement. |
| 12 | Scale | The [physical file study](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md#physical-metadata-scaling) and [billion-key replay](../research/results/REPO-INDEX-007-EVIDENCE-20270101-001.md) exercise synthetic index entries. See the distinction below. |
| 13 | Explicit budgets | [Protocol](../../tools/repository-pack-lab/V1-SEGMENTS.md#decision-rule) limits primary width to 64 B, local layouts to 72 B/key, live reader images to 64 MiB and C# worker RSS to 1 GiB. The normal 256 MiB view ceiling is separate from this study. |

## Scale and provenance

| Distinct keys | Segments | GIX + GIC bytes | Worker peak MiB | Storage during the check |
|---:|---:|---:|---:|---|
| 1M | 2 | 62,019,512 | 327.04 | Complete |
| 10M | 20 | 620,194,256 | 593.48 | Complete |
| 100M | 200 | 6,201,941,696 | 593.48 | Complete |
| 1B | 2,000 | 62,019,416,096 | 195.96 | Sequential files |

[REPO-INDEX-006/EVIDENCE-20261231-001](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md)
uses one cumulative series ([run 001](../research/results/data/REPO-INDEX-006-20261231-001/results.json)).
At 100M the first application point took 34.28 ms, warm p50/p95
1.413/14.862 µs and catalog open 0.238 ms. Local 1k/10k/1M batches
each opened two images. A spread 1k opened all 200 and took 10.18 s.
The process recorded 537,628 minor and zero major faults during that query
phase. Private images use buffered reads. OS cache state was uncontrolled.
[Optional reuse](../research/results/REPO-INDEX-006-EVIDENCE-20261231-002.md)
retains the rejected RSS series 002 separately from accepted run 003.

At 1M the 0%, 0.1%, 1% and 10% copy cases used 62.02–65.42 B/key.
Repeated PackTable rows matter. With 250,000 packs per range, one
500k-key range was measured. The corresponding 1B **projection**
is 100,000,416,096 B and exceeds the local placement target.
Separate verified recovery from 1,024 real packs processed 1M frames
in 6.54 s. Sixteen runs wrote 92,000,000 scratch bytes. Admission wrote
another 91,831,640 B. Larger merges may need additional passes.

[REPO-INDEX-007/EVIDENCE-20270101-001](../research/results/REPO-INDEX-007-EVIDENCE-20270101-001.md)
records [calibration 001 and full run 002](../research/results/data/REPO-INDEX-007-20270101-001/results.json)
on a documented `f3b6a75` lab overlay. The reader authenticated every
temporary image, with 10,000 hits and 6,000 misses. Python checked
all descriptors, the output witness and three sample images. The
[retained catalog](../research/results/data/REPO-INDEX-007-20270101-001/catalog.gic)
has 250,000 pack rows across its referenced segments. Never publish
the incomplete directory. RSS belongs to this separate worker.

## Physical repository boundary

An [independent history check](../research/results/REPO-PUBLISH-005-EVIDENCE-20270101-002.md)
verified five generations for 1,000,000 distinct four-byte bodies plus
one extra location. It checked the winner and rebase, compaction and
recovery from the selected packs. The [10M preparation ledger](../research/results/REPO-PUBLISH-005-EVIDENCE-20270101-003.md)
ends with 202 packs and **zero** published generations. The 10M row in
the scale table measures the separate synthetic index. The [capacity plan](../research/results/data/REPO-PUBLISH-006-20270101-001/PLAN-10M-100M.md)
accounts separately for duplicated tables, sort passes and retained generations.

## Open work and interpretation

* **E1 and E4 · DEFER.** [PtrHash, PHastR and compressed values](../research/REPO-INDEX-001-STATIC-FUNCTIONS-20261230.md)
  remain proposals. [L0 filters](../research/EXPERIMENT-INDEX.md) remain planned.
  Neither an accelerator slot nor a filter hit supplies an exact location.
* **E2 · DEFER replacement.** [Verified sections](../research/results/REPO-INDEX-002-EVIDENCE-20261231-002.md)
  contain direct A images. The [shared-link comparison](../research/results/REPO-INDEX-002-EVIDENCE-20261231-006.md)
  found workload-dependent wins. A [localized update](../research/results/REPO-INDEX-002-EVIDENCE-20261231-007.md)
  installed 3.82 times as many bytes with E2. Its envelope never selects a generation.
* **E3 · Keep A.** [B](../research/results/REPO-INDEX-003-EVIDENCE-20261230-001.md)
  resolves frame ordinals through Fixed24. [Bounded cache](../research/results/REPO-INDEX-003-EVIDENCE-20261230-002.md)
  and [grouping](../research/results/REPO-INDEX-005-EVIDENCE-20261230-006.md)
  results do not justify replacement. Hybrid C needs a disambiguator
  for empty frames sharing an offset. Remote PackIndex hit/miss trials remain open.
* The issue also requests comparisons of mixed suites within one segment,
  narrower fields, larger prefix tables, fences, interpolation and storage methods.
  The [8-bit comparison](../research/results/REPO-INDEX-005-EVIDENCE-20261230-003.md)
  covers part of that work. Device-cold, mmap, NAS, remote caches, broad
  distributed batch sizes, isolated open costs and production tail latency
  remain unqualified. The 13 criteria accept a first internal baseline.
  These comparisons still matter before a freeze.
* [#11](https://github.com/definitely-stable/ChunkShift/issues/11)
  owns larger end-to-end trials with distinct physical frames. Repeated
  queries and synthetic descriptors cannot establish 10M/100M payload
  recovery. Process exits do not establish power-loss safety, provider
  durability or a public compatibility contract.

## Follow-up · first access to sparse keys

The [memory-backed study](../research/results/REPO-INDEX-002-EVIDENCE-20270102-001.md)
adds three RunIds to the original review. With 100M synthetic keys,
the 1 MiB target reduced GIX bytes read from 1.74 GB to 66.7 MB for
64 keys and from 6.17 GB to 0.96 GB for 1,000. At 1,000 keys the number of
opened GIX files rose from 199 to 920. The files occupied 12.41 GB
of tmpfs for both layouts combined, outside the reader's memory budget.
Both are direct A. Keep the existing default. Sparse misses clustered
in just a few images and storage with high open costs can reverse the
benefit. The [generation assessment](REPOSITORY-GENERATION-QUALIFICATION-11.md)
separates this lookup result from ingest and recovery.

## Offline review

The original 19 REPO-INDEX evidence records trace to 28 RunIds in 27 raw JSON
files. All 27 definition hashes matched. The 908 recorded source entries
matched local Git objects or the three documented overlay inputs for
REPO-INDEX-007. The [first-read study](../research/results/REPO-INDEX-002-EVIDENCE-20261231-001.md#run-provenance)
also supplies the missing coverage-command hash for run 001 separately.
These checks validate recorded inputs, without reproducing the binaries.

The scale audit and 24 Python tests passed on the same scripts and data
as the cited baseline. These commands check retained results and small
fixtures, including the [1B catalog prefixes](../../tools/repository-pack-lab/test_v1_qualification.py).
Process, JIT and [NativeAOT](../../tools/repository-native-aot-probe/Candidate.cs)
results belong to the [earlier validation](GLOBAL-INDEX-V1-CANDIDATE.md#local-operation-and-validation).

```sh
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_segments.py" docs/research/results/data/REPO-INDEX-006-20261231-001 --audit
(cd "$lab" && python3.14 -B -m unittest test_v1_segment_oracle test_v1_repository_process \
    test_v1_segment_reuse test_v1_segments test_v1_qualification)
```
