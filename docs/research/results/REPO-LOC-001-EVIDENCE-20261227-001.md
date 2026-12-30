# REPO-LOC-001 — Physical locality, multi-location placement, and pre-Pack-v1 decision record

EvidenceId: `REPO-LOC-001/EVIDENCE-20261227-001`  
Status: `ADOPT` (format/index capability with placement policy OFF by default; online ingest duplication `DEFER`; eager duplication `REJECT`)  
Owning issue(s): #146 (informs #144 Pack v1, #145 GlobalIndex v1, #147 GC/repack, #148 remote execution)  
Implementation PR(s): — (research branch `research/146-locality-placement`, Pack v1 `#144` NOT frozen)  
Date: 2026-12-27

## Hypothesis

Across sequential multi-version updates on real `fastcdc.gear.chunkshift.v1.64k` streams, strict physical deduplication (`Policy A`) monotonically degrades reconstruction locality (`ChunksPerFetchedRange` falls while `PacksPerReconstruction` and `CoalescedRangeCount` rise). Permitting optional, budget-bounded alternate physical copies (as a runtime/maintenance policy rather than a persisted logical semantic) combined with a sparse primary+alternate index and a deterministic greedy cost-aware planner should substantially reduce pack fanout, coalesced range counts, bounded-group read amplification, and projected remote fetch latency for `<= 10%` extra physical storage and `0 B` alternate-index penalty when alternates are unused — establishing concrete pre-freeze requirements for Pack v1 (`#144`) and GlobalIndex v1 (`#145`).

## Frozen decision rule

Preregistered in [REPO-LOC-001-PROTOCOL.md](../../benchmarks/REPO-LOC-001-PROTOCOL.md) §9 before final measurements:

1. **Pack v1 physical capability (`ADOPT` vs `REJECT`)**: `ADOPT` multi-location compatibility in Pack v1 (do NOT encode "exactly one physical location forever across the repository" as a logical invariant; distinct immutable packs may contain verified copies of the same `ChunkObjectKey`, while intra-pack keys remain unique) iff all correctness, destructive rebuild (`RawPackRebuilder`), shuffled-order independence, and GC reachability invariants (`G1–G6` + `NEG1–NEG2`) pass on both `BLAKE3` and `SHA-256` AND at least one multi-version workload achieves `>= 25%` reduction in `CoalescedRangeCount` or projected WAN fetch time under `<= 10%` extra physical bytes with `0 B` alternate-index overhead when unused.
2. **Default hot-ingest placement policy (`ADOPT` vs `DEFER` vs `REJECT`)**: `ADOPT` online ingest duplication (`Policy B` or `D`) as default v1 ingest behavior only if it strictly beats `RepackOnlyC` on `>= 4/5` workloads with zero hot-ingest complexity/write-amp penalty; otherwise `DEFER` online ingest duplication and `ADOPT` format/index capability with placement policy **OFF by default** (`StrictDedupA` default on hot ingest; maintenance repack `Policy C` deferred to `#147`/`#148`).
3. **GlobalIndex v1 (`#145`) sparse representation**: `ADOPT` primary-slot + sparse alternate side-table design requirement if single-location alternate-index overhead is `0 B` (`0.00%`) and multi-location alternate overhead remains `< 15%` of primary table bytes under `<= 10%` extra physical storage budgets.

## Compared lanes

| Lane | Exact candidate / configuration |
| --- | --- |
| `StrictDedupA` (baseline) | Never writes a second physical copy of an existing `ChunkObjectKey`. `0` extra bytes, `0` alternates. |
| `IngestWindowB` | Hot-ingest bridging into the currently building P0 pack gated by rolling `ChunksPerFetchedRange` hysteresis guardrail (`enter < 6.0`, `exit >= 10.0`, window `3`) + `#146` normalized Benefit > Cost gate (`MaxExtraPhysicalRatio <= 10%`, `MaxAlternateCopiesPerChunk = 1`). |
| `RepackOnlyC` | 100% strict dedup on hot ingest; scatter-aware maintenance repack at version milestones (`v4`, `v8`) or guardrail trigger consolidating lowest-density tail packs into contiguous repack packs and retiring superseded repack packs (`MaxExtraPhysicalRatio <= 10%`, `MaxAlternateCopiesPerChunk = 1`). |
| `BoundedHybridD` | Guardrail-gated ingest bridging (capped at 50% of extra-byte budget) + scatter-aware maintenance repack using remaining budget + collapse of superseded repack packs (`MaxExtraPhysicalRatio <= 10%`, `MaxAlternateCopiesPerChunk = 1`). |
| Planners compared | `GreedyCostAware` vs `StrictPrimaryOnly`, `FirstLocation`, `SmallestPackOrdinal` (`CoalescingGapBudgetBytes = 64 KiB`). |
| Compression matrix | Real `ZstdSharp.Port 0.9.1` level 3 (`Raw`, `ZstdPerChunk-L3` with raw fallback, `ZstdGroup4-L3`, `ZstdGroup16-L3`) in mixed-encoding multi-location index. |

## Included runs

| RunId | Base commit | Platform / runtime | Corpus / workload | Raw evidence |
| --- | --- | --- | --- | --- |
| `REPO-LOC-001/RUN-20261227-001-614efa0-win-x64` | `614efa0` (+ local `research/146-locality-placement` lab) | Windows `10.0.26300` X64, `.NET 10.0.16` (SDK `10.0.405`), Python `3.13.17`, JIT | 5 multi-version workloads × 8 versions (`4 MiB` base) × 2 hash suites (`blake3-256-v1`, `sha256-v1`), `1 MiB` default pack target, 2 warmup + 7 measured local restore samples | [metadata.json](data/REPO-LOC-001-20261227-001/metadata.json), [scorecard.json](data/REPO-LOC-001-20261227-001/scorecard.json), [compression-interaction.json](data/REPO-LOC-001-20261227-001/compression-interaction.json), [gc-invariants.json](data/REPO-LOC-001-20261227-001/gc-invariants.json) |

## Reproduction

```powershell
# 1. Build & run xUnit tests + self-test + Python verifier unit tests
dotnet restore ChunkShift.slnx
dotnet restore tools/repository-locality-lab/tests/ChunkShift.Repository.LocalityLab.Tests.csproj
dotnet build ChunkShift.slnx -c Release --no-restore
dotnet build tools/repository-locality-lab/tests/ChunkShift.Repository.LocalityLab.Tests.csproj -c Release --no-restore
dotnet test tools/repository-locality-lab/tests/ChunkShift.Repository.LocalityLab.Tests.csproj -c Release --no-build --no-restore
dotnet run --project tools/repository-locality-lab/ChunkShift.Repository.LocalityLab.csproj -c Release --no-build -- --self-test
python -m unittest discover -s tools/repository-locality-lab -p "test_*.py" -v

# 2. Execute full REPO-LOC-001 experiment and independently audit evidence + real P0 packs
$tmpPacks = Join-Path ([System.IO.Path]::GetTempPath()) "chunkshift-loc-retained-packs"
dotnet run --project tools/repository-locality-lab/ChunkShift.Repository.LocalityLab.csproj -c Release --no-build -- `
  --run-experiment --output docs/research/results/data/REPO-LOC-001-20261227-001 --scale full --samples 7 --retain-packs $tmpPacks
python tools/repository-locality-lab/verify_locality_lab.py `
  --evidence-dir docs/research/results/data/REPO-LOC-001-20261227-001 --retained-packs-dir $tmpPacks
```

### Seed-locked corpus digests (`v1..v8` SHA-256 chain)

| WorkloadId | CorpusDigestHex (prefix) | `v1` chunks | `v8` chunks | `v8` logical bytes | Total logical bytes (`v1..v8`) | Unique logical bytes (`v1..v8`) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `game-pak` | `7eeff674dcf40ef9` | 53 | 47 | 3,939,287 | 32,487,518 | 9,331,503 |
| `app-bundle` | `291c6acb7cc91440` | 51 | 51 | 4,128,800 | 33,030,400 | 9,952,463 |
| `db-vm-image` | `413c2be68c0e5bb9` | 42 | 44 | 4,194,304 | 33,554,432 | 21,106,184 |
| `high-churn-mix` | `d49211ad3fcc8890` | 57 | 61 | 4,971,649 | 37,894,768 | 25,093,626 |
| `incompressible-ctrl` | `5abe7b6e581bf0fc` | 48 | 46 | 4,177,952 | 33,423,616 | 17,336,905 |

## Semantic / compatibility checks

- [x] `fastcdc.gear.chunkshift.v1.64k` profile, `HashSuiteId`, `ChunkId`, `ManifestId`, `FileDigest`, CSM v1, and CSP v1 completely untouched (`src/ChunkShift/` and `src/ChunkShift.Patching/` zero edits).
- [x] `PublicAPI.Shipped.txt` untouched; Pack v1 (`#144`) NOT frozen.
- [x] Exact `FileDigest` parity verified on real local disk coalesced restores for all `40/40` primary-matrix runs (`5 workloads × 2 suites × 4 policies × 7 samples`).
- [x] Exact cross-suite FastCDC structural parity verified by independent Python verifier (`BLAKE3` and `SHA-256` produce identical unique chunk counts, logical bytes, pack counts, coalesced ranges, and dedup ratios on all 20 workload/policy cells).
- [x] Destructive derived-index rebuild (`RawPackRebuilder.RebuildAsync` from immutable P0 packs alone) achieved `40/40` exact copy-count and greedy-plan parity.
- [x] Physical-location-order independence verified: shuffling primary vs alternate order (`CreateShuffledOrderClone`) produced `40/40` identical `GreedyCostAware` pack/frame plans.
- [x] Independent stdlib-only Python verifier (`verify_locality_lab.py`) audited all `40` primary rows, all `24` mixed-encoding comparisons, both GC invariant suites, and `90+` retained real `.cspack0` binary files (header/footer/trailer CRC32C, frame directory, strictly sorted hash index, frame CRC32C, SHA-256 `PackDigest`, and SHA-256 `ChunkId`) — `PASS`.
- [ ] ARM64 / Linux hosted CI runs not executed locally (Windows x64 local run only; see Limitations).

## Results

### 1. Primary locality scorecard (`v8` final version, `1 MiB` pack target, `MaxExtraPhysicalRatio = 10%`, `MaxAlternates = 1`)

Because FastCDC chunk boundaries are hash-suite independent, all structural storage, index, pack, range, and remote-projection metrics are identical between `blake3-256-v1` and `sha256-v1` (independently verified). Local disk restore throughput (`p50 / p95`, 7 measured samples) is reported separately for both suites in §5.

| Workload | Policy | Unique / Phys Pack Bytes | Extra Phys (%) | Log / Phys Dedup | Copies (`1x/2x`) | Alt Index (`%` of Prim) | Packs (Fanout) | Raw / Coal Ranges | Chunks / Fetched Rng | Run Mean / Med / P95 | Fetched / Log | Repack Written |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `game-pak` | `StrictDedupA` | 9.33M / 9.34M | 0.00% | 3.48x / 3.48x | 101 / 0 | 0 B (0.00%) | 13 (3.25) | 21 / 21 | 2.24 | 2.24 / 1.0 / 6.0 | 1.000 | 0 B |
| `game-pak` | `IngestWindowB` | 9.33M / 10.27M | 9.92% | 3.48x / 3.17x | 87 / 14 | 448 B (6.93%) | 11 (2.75) | 19 / 19 | 2.47 | 2.47 / 1.0 / 9.0 | 1.000 | 0 B |
| `game-pak` | **`RepackOnlyC`** | 9.33M / 10.10M | **8.08%** | 3.48x / 3.22x | 91 / 10 | 320 B (4.95%) | **7 (1.75)** | **13 / 13** | **3.62** | 3.62 / 3.0 / 10.0 | 1.000 | 2.89M |
| `game-pak` | `BoundedHybridD` | 9.33M / 10.24M | 9.62% | 3.48x / 3.17x | 89 / 12 | 384 B (5.94%) | 8 (2.00) | 15 / 15 | 3.13 | 3.13 / 2.0 / 8.0 | 1.000 | 1.40M |
| `app-bundle` | `StrictDedupA` | 9.95M / 9.96M | 0.00% | 3.32x / 3.32x | 116 / 0 | 0 B (0.00%) | 12 (3.00) | 19 / 15 | 3.40 | 2.68 / 2.0 / 9.0 | 1.053 | 0 B |
| `app-bundle` | `IngestWindowB` | 9.95M / 10.96M | 9.96% | 3.32x / 3.02x | 98 / 18 | 576 B (7.76%) | 11 (2.75) | 20 / 16 | 3.19 | 2.55 / 1.5 / 10.0 | 1.050 | 0 B |
| `app-bundle` | **`RepackOnlyC`** | 9.95M / 10.75M | **7.88%** | 3.32x / 3.07x | 106 / 10 | 320 B (4.31%) | **8 (2.00)** | **14 / 10** | **5.10** | 3.64 / 2.0 / 10.0 | 1.053 | 3.30M |
| `app-bundle` | `BoundedHybridD` | 9.95M / 10.83M | 8.70% | 3.32x / 3.05x | 104 / 12 | 384 B (5.17%) | 9 (2.25) | 15 / 11 | 4.64 | 3.40 / 2.0 / 9.0 | 1.053 | 2.21M |
| `db-vm-image` | `StrictDedupA` | 21.11M / 21.12M | 0.00% | 1.59x / 1.59x | 182 / 0 | 0 B (0.00%) | 18 (4.50) | 24 / 24 | 1.83 | 1.83 / 1.0 / 7.0 | 1.000 | 0 B |
| `db-vm-image` | `IngestWindowB` | 21.11M / 23.23M | 9.95% | 1.59x / 1.44x | 148 / 34 | 1,088 B (9.34%) | 14 (3.50) | 19 / 18 | 2.44 | 2.32 / 1.0 / 9.0 | 1.005 | 0 B |
| `db-vm-image` | **`RepackOnlyC`** | 21.11M / 22.74M | **7.65%** | 1.59x / 1.48x | 158 / 24 | 768 B (6.59%) | **5 (1.25)** | **5 / 5** | **8.80** | 8.80 / 7.0 / 17.0 | 1.000 | 7.66M |
| `db-vm-image` | `BoundedHybridD` | 21.11M / 23.19M | 9.78% | 1.59x / 1.45x | 152 / 30 | 960 B (8.24%) | 6 (1.50) | 6 / 6 | 7.33 | 7.33 / 6.5 / 17.0 | 1.000 | 5.29M |
| `high-churn-mix` | `StrictDedupA` | 25.09M / 25.12M | 0.00% | 1.51x / 1.51x | 298 / 0 | 0 B (0.00%) | 13 (2.60) | 17 / 17 | 3.59 | 3.59 / 2.0 / 12.0 | 1.000 | 0 B |
| `high-churn-mix` | `IngestWindowB` | 25.09M / 27.61M | 9.93% | 1.51x / 1.37x | 263 / 35 | 1,120 B (5.87%) | 13 (2.60) | 16 / 16 | 3.81 | 3.81 / 2.0 / 14.0 | 1.000 | 0 B |
| `high-churn-mix` | **`RepackOnlyC`** | 25.09M / 27.10M | **7.90%** | 1.51x / 1.40x | 271 / 27 | 864 B (4.53%) | **5 (1.00)** | **5 / 5** | **12.20** | 12.20 / 12.0 / 14.0 | 1.000 | 8.06M |
| `high-churn-mix` | `BoundedHybridD` | 25.09M / 27.31M | 8.71% | 1.51x / 1.39x | 266 / 32 | 1,024 B (5.37%) | 6 (1.20) | 6 / 6 | 10.17 | 10.17 / 11.0 / 14.0 | 1.000 | 5.06M |
| `incompressible-ctrl` | `StrictDedupA` | 17.34M / 17.35M | 0.00% | 1.93x / 1.93x | 203 / 0 | 0 B (0.00%) | 14 (3.50) | 19 / 19 | 2.42 | 2.42 / 1.0 / 12.0 | 1.000 | 0 B |
| `incompressible-ctrl` | `IngestWindowB` | 17.34M / 19.07M | 9.87% | 1.93x / 1.75x | 181 / 22 | 704 B (5.42%) | 12 (3.00) | 17 / 17 | 2.71 | 2.71 / 2.0 / 11.0 | 1.000 | 0 B |
| `incompressible-ctrl` | **`RepackOnlyC`** | 17.34M / 18.81M | **8.38%** | 1.93x / 1.78x | 187 / 16 | 512 B (3.94%) | **6 (1.50)** | **9 / 9** | **5.11** | 5.11 / 5.0 / 12.0 | 1.000 | 5.66M |
| `incompressible-ctrl` | `BoundedHybridD` | 17.34M / 18.82M | 8.44% | 1.93x / 1.78x | 186 / 17 | 544 B (4.19%) | 7 (1.75) | 11 / 11 | 4.18 | 4.18 / 2.0 / 12.0 | 1.000 | 3.78M |

*Key finding*: `RepackOnlyC` strictly dominates `IngestWindowB` and `BoundedHybridD` on **5/5 workloads**, reducing coalesced ranges by **33.3% to 79.2%** and pack count by **33.3% to 72.2%** while using **less** extra physical storage (`7.65%–8.38%` vs `8.44%–9.96%`), **less** alternate-index memory (`3.94%–6.59%`), and **zero** hot-ingest complexity. `3x+` copy multiplicity was `0` across every run (`MaxCopiesPerChunk <= 2` hard invariant verified).

### 2. Multi-version cumulative evolution (`db-vm-image`, `v1 -> v8`)

| Policy | `v1` (pk/rng/ch-r) | `v2` | `v3` | `v4` | `v5` | `v6` | `v7` | `v8` (final) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `StrictDedupA` | 5 / 5 / 8.40 | 8 / 11 / 3.64 | 11 / 18 / 2.22 | 13 / 22 / 1.82 | 15 / 20 / 2.10 | 16 / 21 / 2.10 | 17 / 21 / 2.05 | **18 / 24 / 1.83** |
| `IngestWindowB` | 5 / 5 / 8.40 | 8 / 9 / 4.44 | 8 / 11 / 3.64 | 11 / 17 / 2.35 | 10 / 14 / 3.00 | 12 / 17 / 2.59 | 12 / 16 / 2.69 | 14 / 18 / 2.44 |
| `RepackOnlyC` | 5 / 5 / 8.40 | 8 / 11 / 3.64 | 6 / 11 / 3.64 | 6 / 11 / 3.64 | 6 / 7 / 6.00 | 6 / 8 / 5.50 | 5 / 6 / 7.17 | **5 / 5 / 8.80** |
| `BoundedHybridD` | 5 / 5 / 8.40 | 8 / 10 / 4.00 | 7 / 11 / 3.64 | 8 / 15 / 2.67 | 7 / 10 / 4.20 | 7 / 9 / 4.89 | 7 / 8 / 5.38 | 6 / 6 / 7.33 |

Under `StrictDedupA`, `db-vm-image` collapses monotonically from `8.40` chunks/range at `v1` to `1.83` chunks/range at `v8` (`4.50x` pack fanout). Under `IngestWindowB`, early versions burn the 10% budget (`9.8%` already consumed by `v2`!) on chunks later superseded, leaving little headroom by `v8`. Under `RepackOnlyC`, scatter-aware maintenance repack retires obsolete repack packs and consolidates tail packs of the live version, restoring `v8` all the way back to `8.80` chunks/range (`5` packs, `5` ranges).

### 3. Deterministic greedy planner vs baselines (`v8`, `RepackOnlyC` repository state)

| Workload | `GreedyCostAware` (pk / coalR / ch-r / altUsed / WAN ms) | `StrictPrimaryOnly` | `FirstLocation` | `SmallestPackOrdinal` |
| --- | --- | --- | --- | --- |
| `game-pak` | **7 / 13 / 3.62 / 10 alt / 127.6 ms** | 13 / 21 / 2.24 / 0 alt / 172.6 ms | 13 / 21 / 2.24 / 0 alt / 172.6 ms | 13 / 21 / 2.24 / 0 alt / 172.6 ms |
| `app-bundle` | **8 / 10 / 5.10 / 10 alt / 131.5 ms** | 12 / 15 / 3.40 / 0 alt / 131.5 ms | 12 / 15 / 3.40 / 0 alt / 131.5 ms | 12 / 15 / 3.40 / 0 alt / 131.5 ms |
| `db-vm-image` | **5 / 5 / 8.80 / 24 alt / 85.0 ms** | 18 / 24 / 1.83 / 0 alt / 175.0 ms | 18 / 24 / 1.83 / 0 alt / 175.0 ms | 18 / 24 / 1.83 / 0 alt / 175.0 ms |
| `high-churn-mix` | **5 / 5 / 12.20 / 27 alt / 92.4 ms** | 13 / 17 / 3.59 / 0 alt / 182.4 ms | 13 / 17 / 3.59 / 0 alt / 182.4 ms | 13 / 17 / 3.59 / 0 alt / 182.4 ms |
| `incompressible-ctrl` | **6 / 9 / 5.11 / 16 alt / 129.8 ms** | 14 / 19 / 2.42 / 0 alt / 174.8 ms | 14 / 19 / 2.42 / 0 alt / 174.8 ms | 14 / 19 / 2.42 / 0 alt / 174.8 ms |

Because `StrictPrimaryOnly`, `FirstLocation` (when primaries are inserted first), and `SmallestPackOrdinal` all stick to older primary locations, **having alternate physical copies in the repository yields zero benefit without a multi-location planner**. Conversely, `GreedyCostAware` exploits alternates cleanly and produces the exact same plan (`40/40`) after shuffling primary vs alternate order.

### 4. Interaction with `#138` physical encodings (`ZstdSharp` level 3, mixed-encoding index)

Physical compression ratios on unique chunks (`v1..v8`, `blake3-256-v1`, identical on `sha256-v1`):

| Workload | `Raw` | `ZstdPerChunk-L3` (raw fallbacks) | `ZstdGroup4-L3` | `ZstdGroup16-L3` |
| --- | ---: | ---: | ---: | ---: |
| `game-pak` | 1.000x | 0.440x (`11/101`) | 0.429x | 0.394x |
| `db-vm-image` | 1.000x | 0.161x (`0/182`) | 0.162x | 0.165x |
| `incompressible-ctrl` | 1.000x | 1.000x (`203/203`) | 1.000x (`203/203`) | 0.999x (`187/203`) |

Mixed-encoding planner test (`v8` primary copies inside fragmented `ZstdGroup16-L3` historical packs vs contiguous `ZstdPerChunk-L3` alternate pack; every chunk decompressed with `ZstdSharp` and verified against `ChunkId`):

| Workload | Strategy | Packs | Coalesced Ranges | `Fetched / Logical` | `Decoded / Logical` | Alt Used | All `ChunkId` Verified |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `game-pak` | `StrictPrimaryOnly` / `First` / `SmallestPack` | 6 | 6 | 0.933x | **2.369x** | 0/47 | PASS |
| `game-pak` | **`GreedyCostAware`** | **1** | **1** | **0.411x** (-56.0%) | **1.000x** (-57.8%) | 47/47 | PASS |
| `db-vm-image` | `StrictPrimaryOnly` / `First` / `SmallestPack` | 4 | 4 | 0.660x | **4.015x** | 0/44 | PASS |
| `db-vm-image` | **`GreedyCostAware`** | **1** | **1** | **0.160x** (-75.8%) | **1.000x** (-75.1%) | 44/44 | PASS |
| `incompressible-ctrl` | `StrictPrimaryOnly` / `First` / `SmallestPack` | 11 | 16 | 1.293x | 1.298x | 0/46 | PASS |
| `incompressible-ctrl` | **`GreedyCostAware`** | **1** | **1** | **1.000x** (-22.7%) | **1.000x** (-23.0%) | 46/46 | PASS |

*Encoding interaction takeaway*: Fragmented `16-chunk` bounded zstd groups suffer severe multi-version decode amplification (`2.37x–4.02x` logical bytes decoded!) and wire read amplification (`0.660x` vs `0.160x` on `db-vm-image`). Accounting for `StoredLength`, `GroupStoredLength`, and `GroupDecodedLength` in the planner enables `GreedyCostAware` to eliminate both read amplification and pack fanout while keeping `ChunkId` verification identical.

#### Alignment with `#138` (`REPO-COMP-001` A2.4d / `REPO-COMP-002`) and `REPO-PACK-001`

Cross-study coordination with `#138` (`REPO-COMP-001` A2.4d + `REPO-COMP-002`, Windows x64, `.NET 10.0.16`, `ZstdSharp.Port 0.9.1`, `sse42-x64` CRC32C) and `REPO-PACK-001` reinforces the `#146` decision cleanly:

- **Independent per-chunk Pack v1 frames (`Raw = 0`, `PerChunkZstd = 1`, L3 default + `>= 5%` / `500 bps` raw-fallback guard)**: `#138` recommends adopting only independent per-chunk encodings in Pack v1 (`decode_amp = 1.00x`, `fetch_bytes = StoredLength`, zero dictionary side-fetch) while deferring bounded chunk groups (`G-C4`/`G-256K`/`G-1M`/`G-C16`: `2.19–15.8x` random decode amp, `86–100%` group rewrite at `50%` live) and trained dictionaries.
- **Direct synergy with `RepackOnlyC`**: Because Pack v1 frames are independent per-chunk and `#138` verified `100%` copy-through repack at `0.52–0.69 GiB/s` (`7.5–17x` faster than decode+re-encode), scatter-aware maintenance tail-pack consolidation (`RepackOnlyC`) can relocate fragmented chunks verbatim without decompressing or re-encoding frames — making maintenance repack even cheaper than raw decode+re-encode modeling assumes.
- **Planner simplification for Pack v1**: With bounded groups and dictionaries deferred from Pack v1, `GreedyCostAware`'s Pack v1 scoring simplifies directly to `StoredLength`, coalesced physical range count, pack fanout, and per-chunk decode cost (`1.53–2.22x` p95 vs accelerated raw `C0H` on binaries/mixed assets per `#138` A2.4d), while keeping the `Encoding`/`GroupId`/`DictionaryId` cost hook cleanly parameterized if future pack versions introduce grouped or delta encodings (`#151`).
- **Pack target size**: `REPO-PACK-001` confirms pack target size (`32–64 MiB` sweet spot) stays backend policy rather than a frozen format constant, matching our pack-size sensitivity finding that larger packs alone do not eliminate intra-pack range scattering.

### 5. Local restore throughput (measured) vs Remote latency projection (modeled)

**Measured real local disk coalesced restore** (`v8`, 2 warmups + 7 measured samples on Windows NVMe / warm OS page cache, full CRC32C + `ChunkId` + whole-file SHA-256 `FileDigest` verification):

| Workload | Policy | BLAKE3 p50 / p95 (`MB/s`) | SHA-256 p50 / p95 (`MB/s`) | Modeled WAN (`ms`) | Modeled Regional (`ms`) | Modeled Edge (`ms`) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `game-pak` | `StrictDedupA` | 190.8 / 161.2 | 219.7 / 190.0 | 172.6 | 31.5 | 870.3 |
| `game-pak` | `RepackOnlyC` | 215.8 / 101.4 | 220.4 / 180.5 | **127.6 (-26.1%)** | **19.5 (-38.1%)** | **630.3 (-27.6%)** |
| `app-bundle` | `StrictDedupA` | 218.4 / 176.0 | 244.6 / 230.9 | 131.5 | 20.3 | 645.9 |
| `app-bundle` | `RepackOnlyC` | 257.8 / 233.7 | 223.7 / 148.4 | 131.5 (0.0%)* | 20.3 (0.0%)* | **525.9 (-18.6%)** |
| `db-vm-image` | `StrictDedupA` | 230.0 / 169.1 | 192.7 / 156.3 | 175.0 | 32.0 | 880.0 |
| `db-vm-image` | `RepackOnlyC` | 245.1 / 131.2 | 244.8 / 203.7 | **85.0 (-51.4%)** | **20.0 (-37.5%)** | **400.0 (-54.5%)** |
| `high-churn-mix` | `StrictDedupA` | 245.9 / 226.0 | 231.4 / 223.0 | 182.4 | 33.5 | 789.7 |
| `high-churn-mix` | `RepackOnlyC` | 248.5 / 198.5 | 242.2 / 205.4 | **92.4 (-49.3%)** | **21.5 (-35.8%)** | **429.7 (-45.6%)** |
| `incompressible-ctrl` | `StrictDedupA` | 235.5 / 214.9 | 237.4 / 234.0 | 174.8 | 32.0 | 759.4 |
| `incompressible-ctrl` | `RepackOnlyC` | 254.4 / 246.0 | 239.2 / 180.2 | **129.8 (-25.7%)** | **20.0 (-37.5%)** | **519.4 (-31.6%)** |

*\*Note on `app-bundle` WAN/Regional*: reducing 15 ranges to 10 ranges stays within `ceil(10/8) = 2` WAN waves and `ceil(10/16) = 1` Regional wave, while saving 1 full wave on `4`-concurrent Edge (`645.9 -> 525.9 ms`) and cutting GET request count by `-33.3%`.  
*Important local-vs-remote observation*: On warm local NVMe (`4 MiB` target), restore is CPU/hashing-bound (`~191–264 MB/s` across policies with high per-sample variance on a shared workstation), so locality does **not** dramatically change warm local SSD throughput. Its primary payoff is on **remote object storage and cold/high-seek storage**, where request waves dominate (`-26%` to `-55%` projected fetch latency).

### 6. Budget sensitivity sweep & Pack-size sensitivity sweep (`BLAKE3`)

**Budget sweep (`BoundedHybridD`, `1 MiB` pack target)**:

| Workload | Budget Cap | Actual Extra (%) | Alt Index (%) | Packs (`v8`) | Coal Ranges (`v8`) | Chunks / Rng | Modeled WAN (`ms`) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `db-vm-image` | 2% | 1.81% | 2.75% | 11 | 17 | 2.59 | 175.0 |
| `db-vm-image` | 5% | 4.37% | 4.95% | 8 | 13 | 3.38 | 130.0 |
| `db-vm-image` | **10%** | **9.78%** | **8.24%** | **6** | **6** | **7.33** | **85.0** |
| `db-vm-image` | 15% | 13.60% | 10.16% | 7 | 7 | 6.29 | 85.0 |
| `db-vm-image` | 25% | 23.97% | 15.38% | 8 | 9 | 4.89 | 130.0 |
| `game-pak` | 2% | 0.70% | 1.49% | 12 | 20 | 2.35 | 172.6 |
| `game-pak` | 5% | 4.12% | 3.96% | 10 | 18 | 2.61 | 172.6 |
| `game-pak` | 10% | 9.62% | 5.94% | 8 | 15 | 3.13 | 127.6 |
| `game-pak` | 15% | 14.36% | 8.42% | 7 | 12 | 3.92 | 127.6 |
| `game-pak` | 25% | 23.92% | 13.37% | 8 | 12 | 3.92 | 127.6 |

*Sweet spot*: `5%–10%` extra physical budget captures the knee of the curve; above `15%`, hybrid ingest duplication begins over-duplicating early versions (increasing pack count from 6 back to 8 on `db-vm-image` at 25%!), directly validating why **eager duplication must be rejected**.

**Pack-size sensitivity sweep (`db-vm-image`, `BLAKE3`)**:

| Pack Target | `StrictDedupA` (pk / fanout / coalR / ch-r / WAN) | `BoundedHybridD` (pk / fanout / coalR / ch-r / extra / WAN) |
| --- | --- | --- |
| `512 KiB` | 23 / 2.88 / 27 / 1.63 / 220.0 ms | 10 / 1.25 / 10 / 4.40 / 8.64% / 130.0 ms |
| `1024 KiB` | 18 / 4.50 / 24 / 1.83 / 175.0 ms | 6 / 1.50 / 6 / 7.33 / 9.78% / 85.0 ms |
| `2048 KiB` | 12 / 6.00 / 23 / 1.91 / 175.0 ms | 5 / 2.50 / 7 / 6.29 / 9.65% / 85.0 ms |
| `4096 KiB` | 8 / 8.00 / 21 / 2.10 / 175.0 ms | 5 / 5.00 / 16 / 2.75 / 4.58% / 130.2 ms |

*Scaling note*: Larger pack targets (`16–64 MiB` per `REPO-PACK-001`) reduce pack count on multi-gigabyte repos, **but do NOT cure intra-pack coalesced range fragmentation** (`27 -> 21` ranges across an `8x` jump in pack target under `StrictDedupA`). Tail-pack/range consolidation remains valuable at larger pack targets.

### 7. GC / Repack reachability invariant proof (`G1–G6` + negative mutation controls)

Executed on both `blake3-256-v1` and `sha256-v1` (`9/9` cases PASS per suite, `18/18` total):

| Case | Type | BLAKE3 | SHA-256 | Proved property |
| --- | --- | --- | --- | --- |
| `G1-SafeGcRefusesLastCopyDeletion` | Positive | PASS | PASS | Safe GC refuses retiring any pack holding the last active copy of any reachable `ChunkObjectKey`. |
| `G2-AlternatePackIndependentlyCollectable` | Positive | PASS | PASS | Alternate packs are independently collectable with zero reachability loss. |
| `G3-PromotePrimaryCollapseAlternatesAndRetireOldPacks` | Positive | PASS | PASS | Repack promotes alternates to primary, collapses redundant copies, and retires unreferenced packs without altering `ChunkObjectKey`. |
| `G4-DisposableAccessEvidenceDeletionPreservesCorrectness` | Positive | PASS | PASS | Wiping all hotness/access evidence preserves 100% reachability and exact `FileDigest`. |
| `G5a-CorruptPrimaryFailsOverToVerifiedAlternate` | Positive | PASS | PASS | Corrupting primary frame fails CRC32C/`ChunkId` verification and fails over cleanly to verified alternate. |
| `G5b-AllCopiesCorruptFailsClosed` | Positive | PASS | PASS | Corrupting all physical copies of a reachable key fails closed (never returns unverified bytes). |
| `G6-Randomized40StepInterleavedRepackGcStress` | Positive | PASS | PASS | 40 randomized interleaved repack/collapse/retire/wipe steps preserve 100% reachability & exact `FileDigest`. |
| `NEG1-FaultInjectedBlindPackDeletionCaught` | Negative control | PASS (caught) | PASS (caught) | Fault-injected GC bypassing reachability guard is caught immediately by verifier. |
| `NEG2-FaultInjectedSkipChunkIdVerifyCaughtByFileDigest` | Negative control | PASS (caught) | PASS (caught) | Fault-injected verifier skipping `ChunkId` check on corrupt primary is caught by whole-file `FileDigest`. |

## Exclusions / invalid runs

- Two earlier development runs during lab construction exposed and fixed three lab implementation defects prior to this retained dataset:
  1. An accidental pack-role string mismatch (`"ingest-loc"` vs `"ingest"`) in `Policy B` caused forced pack rotation per bridged chunk (fixed so bridged alternates land in the active building pack).
  2. Linear manifest-order repack in `Policy C/D` rewrote already-clustered dominant-pack chunks instead of targeting fragmented tail packs (upgraded to scatter-aware tail-pack consolidation).
  3. Raw-fallback group members in `CompressionInteractionStudy` shared a single group offset instead of advancing per-chunk offsets (fixed so `incompressible-ctrl` reports exact `1.000x` raw fetch ratio).
- No measurement samples were dropped from the final retained run `REPO-LOC-001/RUN-20261227-001-614efa0-win-x64`.

## Limitations

- **Synthetic deterministic corpora**: Workloads are realistic deterministic generators (`4 MiB` base × `8` versions, `1 MiB` lab pack target) rather than multi-gigabyte real game/VM product corpora at `32–64 MiB` pack targets.
- **Modeled remote latency**: Remote fetch latency and request costs are deterministic projections from measured coalesced ranges and bytes under explicit provider profiles (`wan-object-store`, `regional-cloud-store`, `high-latency-edge`), **not** live S3/R2/GCS network wire measurements (deferred to `#148`).
- **Single workstation local timing**: Local restore `p50/p95` ran on one Windows x64 host with warm OS page cache; cold-disk and Linux x64/ARM64 timings are not yet collected.
- **Provisional P0 pack format**: Packs were written using `PrivateRawPackWriter` (`CSRAWPK0`); Pack v1 (`#144`) wire format remains unfrozen.

## Decision

```text
Pack v1 / Repository v1 physical multi-location capability: ADOPT (format capability ON, placement policy OFF by default)
GlobalIndex v1 (#145) sparse primary + alternate side-table: ADOPT (design input)
Online hot-ingest duplication (Policy B / Hybrid D ingest): DEFER
Maintenance repack locality defragmentation (Policy C):      DEFER (to #147 GC/repack + #148 remote confirmation)
Eager / unbounded physical duplication:                      REJECT
```

### Evaluation against frozen decision rules

1. **Pack v1 physical capability — `ADOPT` (format capability only, policy OFF by default)**:
   - Every correctness, destructive rebuild (`40/40`), shuffled-order invariance (`40/40`), compression `ChunkId` (`24/24`), Python binary verification, and GC invariant (`18/18` incl. negative controls) check passed on both `BLAKE3` and `SHA-256`.
   - `RepackOnlyC` exceeded the `>= 25%` gate on **all 5/5 workloads** (`-33.3%` to `-79.2%` coalesced ranges; `-25.7%` to `-51.4%` projected WAN latency) for `7.65%–8.38%` extra physical bytes and `0 B` alternate-index penalty when unused.
   - **Binding requirement for `#144` Pack v1 freeze**: Pack v1 MUST NOT encode *"exactly one physical location forever across the repository"* as a logical invariant. Intra-pack hash-index uniqueness remains required (one frame per `ChunkObjectKey` per pack), while cross-pack alternate physical copies of the same `ChunkObjectKey` remain legal and independently verified. `RawPackRebuilder` (and its Pack v1 successor) must continue emitting the full multiset of verified physical locations across packs without silently collapsing duplicates or assigning semantic priority to pack order.
2. **Default v1 hot-ingest policy — `DEFER` online duplication; keep `StrictDedupA` default**:
   - `IngestWindowB` lost to `RepackOnlyC` on **5/5 workloads** (higher extra storage, weaker range reduction, and hot-ingest complexity). Repository v1 hot ingest should stay 100% strict dedup (`Policy A`) with zero alternate writes by default.
3. **GlobalIndex v1 (`#145`) sparse representation — `ADOPT` design input**:
   - Flat primary record (`64 B/key`) + sparse alternate side table (`32 B/alternate`) incurred `0 B` (`0.00%`) overhead when alternates are absent and only `3.94%–6.59%` of primary table bytes under `RepackOnlyC` (well below the `< 15%` gate), with zero per-entry heap `List<>` allocations.
4. **Maintenance repack (`Policy C`) — `DEFER` to `#147` + `#148`**:
   - Scatter-aware maintenance repack is the clear architectural winner, but production rollout requires `#147` safe pack retirement/GC lifecycle and `#148` live remote range-fetch validation.
5. **Eager duplication — `REJECT`**:
   - Budget sweep proved diminishing/negative returns above `15%` extra bytes; any future placement policy must remain strictly budget-bounded (`MaxExtraPhysicalBytes`, `MaxAlternateCopiesPerChunk`) and guardrail-gated.

## Consequences

- **`#144` (Pack v1 freeze)**: Lock intra-pack key uniqueness + cross-pack multi-location legality + full-multiset rebuild semantics; preserve `Encoding` and separate `RawLength`/`StoredLength` (aligned with `#138` and `REPO-PACK-001` / `REPO-DELTA-001`). Do not embed placement weights or access-frequency state in Pack v1.
- **`#145` (GlobalIndex v1)**: Adopt primary-slot + sparse alternate side-table lookup contract (`0 B` alternate overhead for single-location repos, physical order non-semantic).
- **`#147` (GC / Repack)**: Implement scatter-aware tail-pack repack (`Policy C`) behind explicit budgets and retirement safety proving `G1–G5`.
- **`#148` (Remote execution)**: Integrate `GreedyCostAware` planner with real remote HTTP/S3 range coalescing and verify projected latency savings against real network measurements.

## References

- Owning issue: `#146`; related: `#10`, `#11`, `#12`, `#13`, `#138`, `#144`, `#145`, `#147`, `#148`, `#151`.
- Frozen protocol: [REPO-LOC-001-PROTOCOL.md](../../benchmarks/REPO-LOC-001-PROTOCOL.md).
- Lab & tests: `tools/repository-locality-lab/` (`ChunkShift.Repository.LocalityLab.csproj`, `tests/ChunkShift.Repository.LocalityLab.Tests.csproj`, `verify_locality_lab.py`, `test_verify_locality_lab.py`).
- External design comparators: Xet reconstruction/defragmentation (`huggingface/xet-core`), Git multi-pack-index (`MIDX`).
