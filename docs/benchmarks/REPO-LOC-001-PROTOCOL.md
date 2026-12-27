# REPO-LOC-001 — Physical locality and multi-location placement protocol

Status: Frozen protocol (pre-Pack-v1 `#144` decision study)  
ExperimentId: `REPO-LOC-001`  
Owning issue(s): #146 (informs #144 Pack v1, #145 GlobalIndex v1, #147 GC/repack, #148 remote execution)  
Related issues: #10, #11, #12, #13, #138, #151  
Date: 2026-12-27

## 1. Research questions and hypothesis

Pure logical deduplication (`ChunkObjectKey = HashSuiteId + ChunkId`) minimizes unique logical payload bytes, but across sequential multi-version updates it can scatter a target version's logical chunks across many historical packs and short physical runs.

This protocol measures five questions required before freezing Pack v1 (`#144`):

1. **Fragmentation severity**: How fragmented do real ChunkShift (`fastcdc.gear.chunkshift.v1.64k`) reconstructions become across sequential multi-version workloads under strict physical deduplication (`Policy A`)?
2. **Placement policy trade-offs**: How do bounded ingest-window placement (`Policy B`), maintenance repack-only defragmentation (`Policy C`), and bounded hybrid placement (`Policy D`) trade explicit extra physical bytes and index overhead against pack fanout, coalesced range count, local sequential/coalesced restore throughput, and projected remote request/latency cost?
3. **Sparse multi-location representation**: Does a primary-slot + sparse alternate side-table representation (aligned with GlobalIndex v1 `#145` without freezing persisted wire bytes) achieve zero alternate-index overhead for single-location chunks and low overhead when alternates exist?
4. **Deterministic location-selection planner & compression interaction**: Does a deterministic greedy pack-scoring planner outperform `strict-primary-only`, `first-location`, and `smallest-pack-ordinal` baselines — including when physical copies of the same logical chunk have different `#138` encodings (`Raw`, `ZstdPerChunk`, `ZstdBoundedGroup-4`, `ZstdBoundedGroup-16`) and read-amplification costs — while remaining 100% invariant to primary-vs-alternate physical ordering?
5. **GC / repack reachability invariants**: Can alternate physical copies be independently collected, collapsed, or promoted to primary without changing `ChunkObjectKey`, without relying on mutable access-history databases, and without ever deleting the last valid active location of any reachable logical chunk?

### Primary hypothesis

On multi-version workloads with scattered edits (`game-pak`, `app-bundle`, `db-vm-image`, `high-churn-mix`), strict physical deduplication (`Policy A`) degrades `ChunksPerFetchedRange` and increases `PacksPerReconstruction` monotonically over version history. Allowing optional, budget-bounded alternate physical locations (controlled as a runtime/maintenance policy, not a persisted logical semantic) reduces coalesced ranges and projected remote latency materially for `<= 10%` extra physical storage and `< 15%` sparse alternate-index overhead, while Pack v1 only needs to **avoid forbidding multiple physical copies of the same `ChunkObjectKey` across distinct packs** (keeping placement policy OFF by default in v1 ingest and deferring eager/online placement heuristics until remote/repack evidence matures).

## 2. Compatibility boundaries (non-negotiable)

- Logical identity remains unique and unchanged: `ChunkObjectKey = HashSuiteId + ChunkId`.
- FastCDC profile (`fastcdc.gear.chunkshift.v1.64k`), `HashSuiteId` (`blake3-256-v1`, `sha256-v1`), `ChunkId`, `ManifestId`, `FileDigest`, CSM v1, and CSP v1 remain untouched.
- Every reconstructed chunk is verified against its physical CRC32C and logical `ChunkId`; every reconstructed version file is verified against its exact whole-file SHA-256 `FileDigest`.
- Physical location order is **never** a semantic priority.
- Disposable hotness/access evidence is never required for correctness or recovery.
- Provisional P0 packs (`PrivateRawPackWriter` / `RawPackReader` / `RawPackRebuilder`) are used to measure real physical layouts; this protocol does **not** freeze Pack v1 (`#144`).

## 3. Workloads (multi-version, both hash suites)

All 5 deterministic, seed-locked workloads run across `8` sequential versions (`v1..v8`, `4 MiB` base per version, `~32 MiB` logical sequence per workload) chunked through real `ChunkScanner.ScanAsync` for **both** `blake3-256-v1` and `sha256-v1`:

| WorkloadId | Scenario represented | Version mutation profile |
| --- | --- | --- |
| `game-pak` | Game PAK / asset archive | Variable `32–192 KiB` structured assets; ~12% scattered asset edits + 2 insertions/removals per version |
| `app-bundle` | Desktop app / installer bundle | `96 KiB` structured code/resource modules; ~14% burst + scattered module patches per version |
| `db-vm-image` | DB / VM disk image | `16 KiB` pages; 70% cold archival + 30% hot stride bands mutated ~10% per snapshot |
| `high-churn-mix` | Multi-artifact high-churn update set | `24–128 KiB` mixed files; ~28% churn + file reordering per version |
| `incompressible-ctrl` | Incompressible high-entropy negative control | `80 KiB` pseudo-random blocks; 75% persistent, 25% fresh random per version |

Default physical pack target for the multi-version stress matrix: `1 MiB` (`1,048,576 B`), inducing realistic multi-pack evolution (`~8–25` packs) without multi-gigabyte disk footprints; supplemented by a pack-size sensitivity sweep (`512 KiB`, `1 MiB`, `2 MiB`, `4 MiB`) and a budget sensitivity sweep (`MaxExtraPhysicalRatio = 2%, 5%, 10%, 15%, 25%`).

## 4. Compared placement policies

| Policy | Name | Hot-ingest behavior | Maintenance / repack behavior | Explicit caps |
| --- | --- | --- | --- | --- |
| `A` | `StrictDedupA` | Never duplicates an existing `ChunkObjectKey` | None | `0` extra bytes, `0` alternates |
| `B` | `IngestWindowB` | Guardrail-gated local bridging when a reused chunk breaks pack continuity inside the active ingest window and `Benefit > Cost` | None | `MaxExtraPhysicalRatio <= 10%`, `MaxAlternateCopiesPerChunk = 1` |
| `C` | `RepackOnlyC` | 100% strict dedup (zero hot-ingest duplication) | Periodic / guardrail-triggered repack of fragmented hot versions into contiguous packs + retirement of superseded repack packs | `MaxExtraPhysicalRatio <= 10%`, `MaxAlternateCopiesPerChunk = 1` |
| `D` | `BoundedHybridD` | Guardrail-gated bridging capped at 50% of extra-byte budget | Maintenance repack using remaining budget + collapse of superseded repack packs | Hard cap `MaxExtraPhysicalBytes` (`<= 10%` of unique logical bytes), `MaxAlternateCopiesPerChunk = 1` |

### Fragmentation guardrail (calibrated hysteresis)

Rolling window (`3` versions) of `ChunksPerFetchedRange`:
- Enter mitigation when rolling `ChunksPerFetchedRange < 6.0`.
- Exit mitigation only when rolling `ChunksPerFetchedRange >= 10.0`.

## 5. Compared reconstruction planners

Executed on the final version (`v8`) of every policy repository state with `CoalescingGapBudgetBytes = 64 KiB`:

1. `GreedyCostAware`: groups unresolved active locations by `PackOrdinal`, scores packs by `unresolvedLogicalBytes / expectedFetchAndDecodeCost` (accounting for request overhead, coalesced ranges, `StoredLength`, bounded-group read amplification, decode CPU multiplier, and dictionary fetch bytes), deterministic tie-break (`score desc`, `logicalBytes desc`, `chunkCount desc`, `packOrdinal asc`), then coalesces physical ranges within chosen packs.
2. `StrictPrimaryOnly`: ignores alternates; uses only the primary slot.
3. `FirstLocation`: selects the first active location in storage order.
4. `SmallestPackOrdinal`: selects the lowest `PackOrdinal` (oldest physical copy).

Every run asserts **physical-order independence**: shuffling primary vs alternate placement across all keys (`CreateShuffledOrderClone`) must produce the byte-for-byte identical `GreedyCostAware` pack/frame plan.

## 6. Compression interaction matrix (`#138` coordination)

Using real `ZstdSharp` (level 3, with strict raw-fallback when compressed `>= raw`) on real FastCDC chunks from `game-pak`, `db-vm-image`, and `incompressible-ctrl` (both suites):

- Compare physical stored bytes for `Raw`, `ZstdPerChunk-L3`, `ZstdGroup4-L3`, and `ZstdGroup16-L3`.
- Construct a mixed-encoding multi-location repository where primary locations reside in fragmented `ZstdGroup16-L3` historical packs and alternate locations reside in contiguous `ZstdPerChunk-L3` packs.
- Verify all 4 planners on fetched bytes, decoded bytes (`ReadAmplification` and `DecodeAmplification`), and mandatory `ZstdSharp` decompression + `ChunkId` cryptographic verification.

## 7. Locality scorecard and remote cost assumptions

### Mandatory metrics

- Storage & dedup: `UniqueLogicalChunks`, `PhysicalCopies`, `LocationMultiplicity` (`1x/2x/3x+`), `LogicalDedupRatio`, `PhysicalDedupRatio`, `FinalActivePhysicalPackBytes`, `ExtraPhysicalBytes`, `ExtraPhysicalPct`.
- Sparse index overhead: `PrimaryIndexBytes` (`64 B/unique chunk`), `AlternateIndexBytes` (`32 B/alternate copy`), `AlternateIndexOverheadPct`.
- Reconstruction locality: `PacksPerReconstruction`, `PackFanout`, `PhysicalRangeCount`, `CoalescedRangeCount`, `CoalescingGapBytes`, `CoalescingWasteBytes`, `ChunksPerContiguousRange`, `Mean/Median/P95` contiguous run chunks, `RangesPerPack`, `ChunksPerFetchedRange`, `FetchedBytes`, `LogicalBytes`, `FetchedToLogicalRatio`, `DecodedBytes`, `DecodeToLogicalRatio`.
- Execution & maintenance: real local coalesced disk restore (`2` warmups + `7` measured samples, `p50`/`p95` elapsed ms and `MB/s`, exact `FileDigest`), `MaintenanceRepackBytesRead`, `MaintenanceRepackBytesWritten`, and `v1..v8` cumulative trajectory.

### Explicit remote cost projection assumptions (modeled, NOT measured network I/O)

| ProfileId | Assumed TTFB | Assumed Bandwidth | Assumed GET Cost | Max Concurrent Requests |
| --- | ---: | ---: | ---: | ---: |
| `wan-object-store` | `45 ms` | `100 MB/s` | `$0.0004 / 1k GET` | `8` |
| `regional-cloud-store` | `12 ms` | `500 MB/s` | `$0.0004 / 1k GET` | `16` |
| `high-latency-edge` | `120 ms` | `25 MB/s` | `$0.0004 / 1k GET` | `4` |

Formula: `TotalFetchTimeMs = ceil(TotalRequests / MaxConcurrentRequests) * RequestTtfbMs + (FetchedBytes / BandwidthBytesPerSec) * 1000`.

## 8. GC / repack reachability invariants & negative controls

Executable verification suite (`GcReachabilityModel.RunFullInvariantSuite`) across both suites:

- `G1`: Safe GC refuses to retire any pack holding the last active copy of a reachable `ChunkObjectKey`.
- `G2`: Alternate packs are independently collectable when another verified copy survives.
- `G3`: Repack can promote alternate to primary, collapse redundant alternates, and retire old packs once old roots expire without changing `ChunkObjectKey`.
- `G4`: Wiping disposable access/hotness evidence causes zero correctness loss.
- `G5a`/`G5b`: Corrupting primary copy fails CRC32C/`ChunkId` verification and fails over to verified alternate; corrupting ALL copies fails closed.
- `G6`: 40-step randomized interleaved repack/collapse/retire/wipe stress preserves 100% reachability and exact `FileDigest`.
- `NEG1`/`NEG2`: Fault-injected blind pack deletion and skipped `ChunkId` verification MUST be caught by the invariant checker.

## 9. Frozen pre-Pack-v1 decision rule

Evaluated prior to final measurement collection:

1. **Pack v1 physical capability (`ADOPT` vs `REJECT`)**:
   - **ADOPT** multi-location compatibility in Pack v1 (i.e., Pack v1 MUST NOT encode "exactly one physical location forever across the repository" as a logical invariant; distinct immutable packs may legally contain verified copies of the same `ChunkObjectKey`, while intra-pack keys remain unique) **IF AND ONLY IF**:
     - all correctness, destructive-rebuild (`RawPackRebuilder`), shuffled-order independence, and GC reachability invariants (`G1–G6` + `NEG1–NEG2`) pass on both `BLAKE3` and `SHA-256`; AND
     - at least one multi-version workload demonstrates `>= 25%` reduction in `CoalescedRangeCount` or projected WAN fetch time under a bounded alternate policy (`<= 10%` extra physical bytes) with `0 B` alternate-index penalty when alternates are unused.
2. **Default hot-ingest placement policy for Repository v1 (`ADOPT` vs `DEFER` vs `REJECT`)**:
   - **ADOPT** online ingest duplication (`Policy B` or `D`) as default v1 hot-ingest behavior ONLY if it strictly beats `RepackOnlyC` on `>= 4/5` workloads (including no regression on `incompressible-ctrl`) with zero hot-ingest complexity/write-amp penalty.
   - Otherwise **DEFER** online ingest duplication and **ADOPT** *format/index capability with placement policy OFF by default* (`StrictDedupA` default on hot ingest; optional maintenance repack `Policy C` / bounded hybrid `Policy D` gated behind future `#147`/`#148` lifecycle and real remote evidence).
3. **GlobalIndex v1 (`#145`) sparse representation requirement**:
   - **ADOPT** primary-slot + sparse alternate side table design input if single-location alternate-index overhead is `0 B` (`0.00%`) and multi-location alternate overhead remains `< 15%` of primary table bytes under `<= 10%` extra physical storage budgets.
