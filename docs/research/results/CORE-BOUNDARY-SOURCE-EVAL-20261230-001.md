# CORE-BOUNDARY-001 & CORE-SOURCE-001 — consumer audit and evaluation

EvidenceId: `CORE-BOUNDARY-SOURCE/EVIDENCE-20261230-001`  
Status: `DEFER` (all three candidates deferred; zero production `src/` or `PublicAPI` changes)  
Owning issue(s): `#186`, `#135`, `#153`, `#182`, `#150`  
Harness: `benchmarks/ChunkShift.Benchmarks/BoundarySourceBenchmarkHarness.cs` (`core-boundary-source`)  
Base commit (`origin/main`): `4a7ffea` (`FastCdcAvx2` + widened `256 KiB / 1 MiB` I/O + `Blake3 3.1.0` + `VerifyContentIntegrityAsync` from `#619`)  
Date: 2026-12-30

## Summary verdicts

| Candidate | Scope | Verdict | Why |
| --- | --- | --- | --- |
| `CORE-BOUNDARY-001` | Hash-free boundary scanning at shipped profile cuts | **DEFER** | Real CPU speedup (`2.34×` paired median in-memory vs `ScanAsync(BLAKE3)`, `9/9` wins; `1.67×` vs `ChunkShift.Patching`'s scalar `BoundaryChunkingCheck`, `8/9` wins), but diluted to `1.32×` on sequential `FileStream` I/O and **zero** unserved external consumer exists today. |
| `CORE-SOURCE-001(a)` | `ReadOnlyMemory<byte>` scan source | **DEFER** | Only `1.06×` (`BLAKE3`) / `1.10×` (`SHA-256`) paired median at 64 MiB with identical `p50` CPU (`46.9` / `62.5 ms`) and identical managed allocation (`0.2 KiB`), and **zero** `new MemoryStream` call sites exist in `src/`. |
| `CORE-SOURCE-001(b)` | `SafeFileHandle` / `RandomAccess` scan & verify source | **DEFER** | Sequential `RandomAccess` (`256 KiB`) ties `FileStream` (`1.00×` single-file, `1.01×` multi-file). `VerifyContentIntegrityAsync` (`V2`) already uses `SafeFileHandle` + `RandomAccess` internally for read-only exact `FileStream`s. Multi-worker `SafeFileHandle` unlocks `2.93–3.11×` single-file scanning (`SCAN-007`) and recovers `2.56×` on `FileAccess.ReadWrite` handles, but oversubscribes multi-file `8×32 MiB` (`0.85×`, `132 MiB` pool vs `8.5 MiB`) and has no active product consumer blocked today. |

No additive API PR is recommended right now. `PublicAPI.Shipped.txt` and `PublicAPI.Unshipped.txt` remain untouched.

## 1. Consumer audit (`origin/main` @ `4a7ffea`)

Issue `#186` requires a named consumer workflow before promoting any additive entry point ("Ship none is valid per candidate").

### `CORE-BOUNDARY-001` (hash-free boundary scanning)

| Potential consumer | State on `origin/main` @ `4a7ffea` | Needs new Core API today? |
| --- | --- | --- |
| `ChunkShift.Patching` (`#182` A1a/A1b) | `src/ChunkShift.Patching/Application/BoundaryChunkingCheck.cs` already implements A1a internally, duplicating `fastcdc.gear.chunkshift.v1.64k` semantics (like `PatchHashing` per D3). `PATCH-APPLY-003` (`EVIDENCE-20260930-001`) proved `ChunkingCheck.Boundary` keeps `c = 8` CPU overhead at `13.39%` (`linux-x64`), `7.79%` (`linux-arm64`), and `8.02%` (`win-x64`) — below the `25%` gate; `#168` closed with option 3. | **No.** `BoundaryChunkingCheck` is a record-by-record validator (`Append(ReadOnlySpan<byte>)`), not a streaming `(Offset, Length)` emitter, and consuming a `0.1.1+` Core API would raise Patching's Core floor above `0.1.0` (which CI explicitly validates with `-p:ChunkShiftCoreVersion=0.1.0`). |
| Incremental rechunking (`#150` / `PATCH-INCR-001`) | Deferred (`DEFER / NO_PRODUCTION_ADOPT`, PR `#435`, `f281e65`, 2026-11-01) because full old-source CDC verification defeated the sublinear read gate (`1.00114×` target read, `1.314–1.395×` wall). | **No.** |
| Integrity + profile check (`#186` lane `V3`) | `CORE-VERIFY-003` adopted integrity-only `VerifyContentIntegrityAsync` (PR `#619`), which reports `ContentBoundariesVerified = false` when trusting manifest boundaries. Full verification (`VerifyAsync`) reports `true`. No consumer workflow requests a separate `V3` mode. | **No.** |
| `ChunkShift.Cli` | Exposes `create`, `inspect`, `plan`, `verify [--integrity-only]`, `patch` — no boundary-only command. | **No.** |
| `ChunkShift.Repository` | `RawPackScannerBridge` and `PrivatePackCoordinator` require cryptographic `ChunkId`s (`ChunkObjectKey`) for every emitted chunk. | **No.** |
| CDC workbench (`#136`) | Lives inside this repository under `benchmarks/` with `InternalsVisibleTo("ChunkShift.Benchmarks")`, so it already calls `ChunkBoundaryState` and `FastCdcAvx2` directly. | **No.** |

**Additional observation:** `BoundaryChunkingCheck` in `ChunkShift.Patching` uses a scalar gear loop (`FindNoCut`) rather than `FastCdcAvx2`. Core's `ChunkBoundaryState` runs `1.67×` faster (`29.88` vs `50.81 ms` on 64 MiB, `8/9` wins). If Patching apply CPU ever becomes a bottleneck again, mirroring `FastCdcAvx2` internally inside Patching preserves the Core `0.1.0` compatibility floor without expanding Core's public API.

### `CORE-SOURCE-001(a)` (`ReadOnlyMemory<byte>` scan source)

- `src/ChunkShift`, `src/ChunkShift.Cli`, `src/ChunkShift.Patching`, and `src/ChunkShift.Repository` contain **zero** `new MemoryStream` call sites.
- Only internal lab tools (`tools/repository-compression-lab/A24dCorpusGenerator.cs`, `tools/repository-locality-lab/WorkloadGenerator.cs`) and unit tests wrap `byte[]` in `MemoryStream` to call `ChunkScanner.ScanAsync`.
- `ChunkingKernel.ScanAsync` copies bytes read from `MemoryStream` into a `1 MiB` pooled buffer and compacts the pending chunk prefix (~6% of bytes on the 64 KiB profile), yet the measured steady-state wall gain at 64 MiB is only `5–10%` with zero CPU or allocation difference at `p50`.

### `CORE-SOURCE-001(b)` (`SafeFileHandle` / `RandomAccess` scan & verify source)

- **`ChunkShift.Cli`** (`CliApp.OpenRead`) opens read-only exact `FileStream`s (`FileAccess.Read`, `FileOptions.Asynchronous | FileOptions.SequentialScan`, `BufferSize = 64 KiB`). That already satisfies `CsmIntegrityVerifier.TryGetParallelFileState`, so CLI `verify --integrity-only` already runs internal `SafeFileHandle` + `RandomAccess.ReadAsync` parallelism (`W <= 4`).
- **`CsmIntegrityVerifier` guard nuance:** `TryGetParallelFileState` requires `content.GetType() == typeof(FileStream) && canSeekContent && !content.CanWrite`. A writable `FileStream` can legitimately hold unflushed user-space write-buffer bytes that `RandomAccess.ReadAsync` would bypass, so rejecting `content.CanWrite` is conservative and safe for `Stream`. However, it means callers passing a `FileAccess.ReadWrite` `FileStream` (or a `Stream` wrapper / subclass) silently fall back to sequential `V1` (`2.5–2.9×` slower on a single 64–256 MiB cached file).
- **`ChunkShift.Repository`** uses `SafeFileHandle` for native handle identity/provenance (`NativeHandleProvenance`, `NativeFilesystemProvenance`, `ExperimentalFilePreparation`, `RawPackDuplicateComparator`), and `tools/repository-ingest-lab/SourceRangeStream.cs` wraps `SafeFileHandle` + `RandomAccess.ReadAsync` in a custom forward-only `Stream`. Current ingest paths (`RawPackScannerBridge`, `PrivatePackCoordinator`) call `ChunkScanner.ScanAsync(Stream)` and have no active single-large-file parallel scan requirement.
- **`CORE011-SCAN-007` relationship:** `CORE011-SCAN-007-PARALLEL-EVIDENCE-20261227-001.md` rejected speculative parallel cutting as an always-on `ScanAsync(Stream)` default due to multi-file oversubscription regressions (`8×32 MiB`: `−3%` to `−21%`, `3–16.5×` pooled memory). A `SafeFileHandle` entry point is the natural carrier for an opt-in single-large-file `SCAN-007` API (and for bypassing `Stream`'s `CanWrite`/wrapper restriction in `VerifyContentIntegrityAsync`), once a named product consumer needs it.

## 2. Benchmark environment and methodology

- Environment: local Windows `10.0.26300` x64, `12th Gen Intel(R) Core(TM) i3-12100F` (`4` physical cores / `8` logical threads), local NVMe SSD, .NET `10.0.16` Release (`AVX2=True`).
- Frozen profile: `fastcdc.gear.chunkshift.v1.64k` (`Minimum = 16 KiB`, `Target = 64 KiB`, `Maximum = 256 KiB`).
- Execution: exclusive quiet-host slot (`core-boundary-source --rounds 9 --mem-rounds 11 --large-rounds 7`). All files warmed once untimed before each group (warm OS page cache). Each group ran 3 untimed warmup iterations, a single precise allocation probe (`GC.GetTotalAllocatedBytes(precise: true)` outside `Stopwatch`), a `200 ms` pause, then rotated alternating rounds (`r % lanes.Length`).
- **Exactness oracle (Step 1, fail-closed):** **PASS** across `empty`, `1B`, `min-1`, `min`, `min+1`, `max`, `max+1`, `16 MiB` random, `16 MiB` all-zero, and `16 MiB` periodic-17 — exact `(Offset, Length, ChunkId)` parity across `ChunkScanner.ScanAsync(MemoryStream)`, direct `ChunkBoundaryState`, `BoundaryChunkingCheck`, direct `ReadOnlyMemory<byte>` (including slice content equality), `SafeFileHandle` sequential (`256 KiB` / `1 MiB`), and `SafeFileHandle` parallel (`K = 2, 4, 8`) for both `BLAKE3-256` and `SHA-256`; plus exact `ManifestVerificationResult` (`IsValid`, `ContentBoundariesVerified`, `ManifestId`) parity across `VerifyAsync`, `VerifyContentIntegrityAsync` (RO and RW `FileStream`), and direct `SafeFileHandle` `W = 4` on `64 MiB`.
- `Pool MiB` in tables reports the bounded pooled-buffer budget per configuration (not process RSS). `Alloc KiB` is the single-shot process-wide `GC.GetTotalAllocatedBytes(precise: true)` delta.

## 3. Results

### 3a. Experiment A — `CORE-BOUNDARY-001` (64 MiB, 9 rotated rounds)

**In-memory (`64 MiB` `byte[]`, baseline = `Mem-FullScan-B3`):**

| Lane | Suite | p50 ms | p95 ms | min ms | max ms | IQR ms | GiB/s | vsBase | CPU ms | Alloc KiB | Pool MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Mem-FullScan-B3` | `BLAKE3` | 68.21 | 112.93 | 53.94 | 113.11 | 12.63 | 0.92 | 1.00× | 46.9 | 0.2 | 1.00 |
| `Mem-Boundary-CoreAvx2` | `none` | 29.88 | 50.75 | 22.54 | 52.99 | 22.90 | 2.09 | **2.28×** | 15.6 | 0.0 | 0.00 |
| `Mem-Boundary-PatchScalar` | `none` | 50.81 | 79.99 | 36.66 | 81.04 | 31.47 | 1.23 | 1.34× | 31.2 | 0.0 | 0.00 |
| `Mem-HashOnly-B3` | `BLAKE3` | 25.70 | 37.76 | 23.48 | 38.62 | 2.50 | 2.43 | 2.65× | 15.6 | 0.0 | 0.00 |
| `Mem-VerifyAsync-B3` | `BLAKE3` | 59.23 | 86.70 | 51.20 | 89.20 | 20.37 | 1.06 | 1.15× | 46.9 | 166.1 | 1.00 |
| `Mem-VerifyIntegrity-B3` | `BLAKE3` | 40.23 | 74.86 | 33.38 | 78.15 | 24.15 | 1.55 | 1.70× | 46.9 | 278.2 | 4.00 |
| `Mem-FullScan-S256` | `SHA256` | 85.83 | 140.24 | 64.07 | 153.05 | 45.52 | 0.73 | 0.79× | 62.5 | 0.2 | 1.00 |
| `Mem-HashOnly-S256` | `SHA256` | 44.75 | 68.25 | 37.00 | 68.57 | 7.51 | 1.40 | 1.52× | 31.2 | 0.0 | 0.00 |
| `Mem-VerifyAsync-S256` | `SHA256` | 81.51 | 143.62 | 65.16 | 159.78 | 30.31 | 0.77 | 0.84× | 78.1 | 166.3 | 1.00 |
| `Mem-VerifyIntegrity-S256` | `SHA256` | 61.15 | 123.18 | 48.44 | 132.68 | 16.85 | 1.02 | 1.12× | 62.5 | 278.4 | 4.00 |

**File (`64 MiB` `FileStream`, `64 KiB` buffer matching `CliApp.OpenRead`, baseline = `File-ScanAsync-B3`):**

| Lane | Suite | p50 ms | p95 ms | min ms | max ms | IQR ms | GiB/s | vsBase | CPU ms | Alloc KiB | Pool MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `File-ScanAsync-B3` | `BLAKE3` | 158.64 | 200.81 | 138.25 | 208.10 | 34.53 | 0.39 | 1.00× | 93.8 | 1.4 | 1.06 |
| `File-BoundaryOnly-CoreAvx2` | `none` | 123.18 | 245.95 | 99.96 | 318.27 | 22.42 | 0.51 | **1.29×** | 62.5 | 1.0 | 1.06 |
| `File-VerifyAsync-B3` | `BLAKE3` | 165.68 | 338.74 | 141.13 | 406.16 | 33.64 | 0.38 | 0.96× | 78.1 | 234.0 | 1.06 |
| `File-VerifyIntegrity-RO-B3` | `BLAKE3` | 48.42 | 128.53 | 39.96 | 133.43 | 18.43 | 1.29 | **3.28×** | 46.9 | 357.0 | 16.00 |
| `File-VerifyIntegrity-RW-B3` | `BLAKE3` | 107.80 | 337.45 | 73.92 | 354.50 | 47.54 | 0.58 | 1.47× | 46.9 | 415.4 | 4.06 |
| `File-ScanAsync-S256` | `SHA256` | 205.91 | 360.26 | 150.99 | 442.77 | 11.68 | 0.30 | 0.77× | 78.1 | 1.4 | 1.06 |
| `File-VerifyAsync-S256` | `SHA256` | 200.05 | 248.85 | 156.34 | 270.11 | 30.85 | 0.31 | 0.79× | 78.1 | 233.1 | 1.06 |
| `File-VerifyIntegrity-RO-S256` | `SHA256` | 62.88 | 99.09 | 40.64 | 99.15 | 36.37 | 0.99 | 2.52× | 78.1 | 354.5 | 16.00 |

### 3b. Experiment B — `CORE-SOURCE-001(a)` (`ReadOnlyMemory<byte>` vs `MemoryStream`, 11 rotated rounds)

| Size | Lane | Suite | p50 ms | p95 ms | min ms | max ms | IQR ms | GiB/s | vsBase | CPU ms | Alloc KiB | Pool MiB |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `1 MiB` | `MemoryStream-ScanAsync-B3` | `BLAKE3` | 0.98 | 6.36 | 0.84 | 6.97 | 3.21 | 1.00 | 1.00× | 0.0 | 0.2 | 1.00 |
| `1 MiB` | `ReadOnlyMemory-Direct-B3` | `BLAKE3` | 0.73 | 3.24 | 0.64 | 5.35 | 0.09 | 1.34 | 1.34× | 0.0 | 0.2 | 0.00 |
| `1 MiB` | `MemoryStream-ScanAsync-S256` | `SHA256` | 1.03 | 8.57 | 0.95 | 8.66 | 0.83 | 0.95 | 0.95× | 0.0 | 0.2 | 1.00 |
| `1 MiB` | `ReadOnlyMemory-Direct-S256` | `SHA256` | 1.03 | 6.55 | 0.88 | 7.38 | 4.41 | 0.95 | 0.95× | 0.0 | 0.2 | 0.00 |
| `16 MiB` | `MemoryStream-ScanAsync-B3` | `BLAKE3` | 26.86 | 40.84 | 15.45 | 48.41 | 10.20 | 0.58 | 1.00× | 0.0 | 0.2 | 1.00 |
| `16 MiB` | `ReadOnlyMemory-Direct-B3` | `BLAKE3` | 21.10 | 39.22 | 14.79 | 48.62 | 6.67 | 0.74 | 1.27× | 15.6 | 0.2 | 0.00 |
| `16 MiB` | `MemoryStream-ScanAsync-S256` | `SHA256` | 31.06 | 66.04 | 25.23 | 74.63 | 3.69 | 0.50 | 0.86× | 15.6 | 0.2 | 1.00 |
| `16 MiB` | `ReadOnlyMemory-Direct-S256` | `SHA256` | 29.96 | 59.89 | 24.04 | 72.97 | 6.92 | 0.52 | 0.90× | 15.6 | 0.2 | 0.00 |
| `64 MiB` | `MemoryStream-ScanAsync-B3` | `BLAKE3` | 69.40 | 110.73 | 51.49 | 128.43 | 24.14 | 0.90 | 1.00× | 46.9 | 0.2 | 1.00 |
| `64 MiB` | `ReadOnlyMemory-Direct-B3` | `BLAKE3` | 65.92 | 116.27 | 48.35 | 127.63 | 24.75 | 0.95 | **1.05×** | 46.9 | 0.2 | 0.00 |
| `64 MiB` | `MemoryStream-ScanAsync-S256` | `SHA256` | 81.91 | 173.28 | 69.09 | 206.93 | 29.08 | 0.76 | 0.85× | 62.5 | 0.2 | 1.00 |
| `64 MiB` | `ReadOnlyMemory-Direct-S256` | `SHA256` | 78.79 | 211.97 | 62.81 | 287.51 | 46.34 | 0.79 | 0.88× | 62.5 | 0.2 | 0.00 |

### 3c. Experiment C — `CORE-SOURCE-001(b)` (`SafeFileHandle` / `RandomAccess` vs `FileStream`, 7 rotated rounds)

**Single large file (`256 MiB` NVMe warm, baseline = `FileStream-ScanAsync-B3`):**

| Lane | Suite | p50 ms | p95 ms | min ms | max ms | IQR ms | GiB/s | vsBase | CPU ms | Alloc KiB | Pool MiB | Waste % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `FileStream-ScanAsync-B3` | `BLAKE3` | 302.39 | 468.94 | 218.87 | 525.18 | 62.70 | 0.83 | 1.00× | 296.9 | 1.6 | 1.06 | 0.00% |
| `FileStream-Buf256K-B3` | `BLAKE3` | 324.70 | 468.99 | 215.61 | 487.27 | 132.77 | 0.77 | 0.93× | 281.2 | 1.4 | 1.25 | 0.00% |
| `Handle-Seq-256K-B3` | `BLAKE3` | 305.60 | 510.70 | 218.22 | 523.41 | 207.56 | 0.82 | 0.99× | 312.5 | 0.8 | 1.00 | 0.00% |
| `Handle-Seq-1M-B3` | `BLAKE3` | 271.74 | 414.60 | 237.29 | 418.58 | 104.73 | 0.92 | 1.11× | 265.6 | 0.8 | 1.00 | 0.00% |
| `Handle-Par-K2-B3` | `BLAKE3` | 188.00 | 232.86 | 149.02 | 239.23 | 23.56 | 1.33 | 1.61× | 281.2 | 358.6 | 8.50 | 3.08% |
| `Handle-Par-K4-B3` | `BLAKE3` | 121.05 | 164.79 | 79.18 | 178.18 | 28.09 | 2.07 | **2.50×** | 312.5 | 363.5 | 16.50 | 3.08% |
| `Handle-Par-K8-B3` | `BLAKE3` | 88.54 | 158.44 | 78.36 | 166.27 | 55.52 | 2.82 | **3.42×** | 312.5 | 366.0 | 32.50 | 3.08% |
| `FileStream-VerifyInt-RO-B3` | `BLAKE3` | 77.47 | 112.29 | 58.61 | 122.21 | 22.85 | 3.23 | **3.90×** | 187.5 | 716.4 | 16.00 | 0.00% |
| `FileStream-VerifyInt-RW-B3` | `BLAKE3` | 223.29 | 300.41 | 180.22 | 317.79 | 42.39 | 1.12 | 1.35× | 187.5 | 774.3 | 4.06 | 0.00% |
| `Handle-VerifyInt-RW-W4-B3` | `BLAKE3` | 79.52 | 145.47 | 63.74 | 151.15 | 45.91 | 3.14 | **3.80×** | 218.8 | 701.7 | 16.00 | 0.00% |
| `FileStream-ScanAsync-S256` | `SHA256` | 412.51 | 466.80 | 312.05 | 480.54 | 58.91 | 0.61 | 0.73× | 375.0 | 1.4 | 1.06 | 0.00% |
| `Handle-Seq-256K-S256` | `SHA256` | 366.52 | 437.40 | 290.92 | 447.85 | 75.76 | 0.68 | 0.83× | 375.0 | 0.8 | 1.00 | 0.00% |
| `Handle-Par-K4-S256` | `SHA256` | 129.06 | 193.20 | 93.75 | 194.21 | 61.60 | 1.94 | 2.34× | 343.8 | 362.6 | 16.50 | 3.08% |

**Multi-file concurrent (`8×32 MiB = 256 MiB`, baseline = `MF-FileStream-ScanAsync-B3`):**

| Lane | Suite | p50 ms | p95 ms | min ms | max ms | IQR ms | GiB/s | vsBase | CPU ms | Alloc KiB | Pool MiB | Waste % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `MF-FileStream-ScanAsync-B3` | `BLAKE3` | 71.92 | 107.39 | 65.15 | 109.62 | 31.78 | 3.48 | 1.00× | 265.6 | 1038.2 | 8.50 | 0.00% |
| `MF-Handle-Seq-256K-B3` | `BLAKE3` | 81.90 | 111.95 | 68.09 | 115.60 | 29.00 | 3.05 | 0.88× | 296.9 | 8.7 | 8.00 | 0.00% |
| `MF-Handle-Par-K4-B3` | `BLAKE3` | 85.13 | 89.76 | 82.56 | 90.02 | 4.60 | 2.94 | **0.84×** | 328.1 | 377.3 | 132.00 | 2.77% |
| `MF-FileStream-VerifyInt-RO` | `BLAKE3` | 58.71 | 68.95 | 46.49 | 70.07 | 7.44 | 4.26 | 1.23× | 218.8 | 2357.5 | 128.00 | 0.00% |
| `MF-FileStream-VerifyInt-RW` | `BLAKE3` | 57.30 | 96.08 | 47.78 | 109.94 | 10.06 | 4.36 | 1.26× | 203.1 | 2846.7 | 32.50 | 0.00% |
| `MF-Handle-VerifyInt-RW-W4` | `BLAKE3` | 60.86 | 85.95 | 48.84 | 93.96 | 11.40 | 4.11 | 1.18× | 234.4 | 2344.0 | 128.00 | 0.00% |

### 3d. Paired per-round ratios (`baseline[r] / candidate[r]`)

| Group | Baseline → Candidate | Median ratio | min–max | Candidate wins |
| --- | --- | ---: | --- | ---: |
| `ExpA-Memory-64M` | `Mem-FullScan-B3` → `Mem-Boundary-CoreAvx2` | **2.34×** | 1.50–2.89× | 9/9 |
| `ExpA-Memory-64M` | `Mem-Boundary-PatchScalar` → `Mem-Boundary-CoreAvx2` | **1.67×** | 0.96–2.34× | 8/9 |
| `ExpA-Memory-64M` | `Mem-FullScan-B3` → `Mem-HashOnly-B3` | 2.40× | 1.77–4.59× | 9/9 |
| `ExpA-Memory-64M` | `Mem-FullScan-S256` → `Mem-HashOnly-S256` | 1.92× | 1.53–2.63× | 9/9 |
| `ExpA-Memory-64M` | `Mem-VerifyAsync-B3` → `Mem-VerifyIntegrity-B3` | 1.40× | 0.95–1.73× | 8/9 |
| `ExpA-Memory-64M` | `Mem-VerifyAsync-S256` → `Mem-VerifyIntegrity-S256` | 1.28× | 0.60–2.80× | 7/9 |
| `ExpA-File-64M` | `File-ScanAsync-B3` → `File-BoundaryOnly-CoreAvx2` | 1.32× | 0.57–1.60× | 8/9 |
| `ExpA-File-64M` | `File-VerifyAsync-B3` → `File-VerifyIntegrity-RO-B3` | **3.30×** | 1.51–5.43× | 9/9 |
| `ExpA-File-64M` | `File-VerifyIntegrity-RW-B3` → `File-VerifyIntegrity-RO-B3` | **2.52×** | 1.53–3.49× | 9/9 |
| `ExpB-1MiB` | `MemoryStream-ScanAsync-B3` → `ReadOnlyMemory-Direct-B3` | 1.26× | 1.00–9.59× | 10/11 |
| `ExpB-1MiB` | `MemoryStream-ScanAsync-S256` → `ReadOnlyMemory-Direct-S256` | 1.10× | 0.13–9.20× | 6/11 |
| `ExpB-16MiB` | `MemoryStream-ScanAsync-B3` → `ReadOnlyMemory-Direct-B3` | 1.22× | 0.73–1.49× | 7/11 |
| `ExpB-16MiB` | `MemoryStream-ScanAsync-S256` → `ReadOnlyMemory-Direct-S256` | 1.02× | 0.76–1.29× | 6/11 |
| `ExpB-64MiB` | `MemoryStream-ScanAsync-B3` → `ReadOnlyMemory-Direct-B3` | **1.06×** | 0.82–1.33× | 7/11 |
| `ExpB-64MiB` | `MemoryStream-ScanAsync-S256` → `ReadOnlyMemory-Direct-S256` | **1.10×** | 0.55–1.44× | 7/11 |
| `ExpC-Single-256M` | `FileStream-ScanAsync-B3` → `Handle-Seq-256K-B3` | **1.00×** | 0.63–1.23× | 5/7 |
| `ExpC-Single-256M` | `FileStream-ScanAsync-B3` → `Handle-Seq-1M-B3` | 1.13× | 0.72–1.30× | 5/7 |
| `ExpC-Single-256M` | `FileStream-ScanAsync-B3` → `Handle-Par-K2-B3` | 1.55× | 1.20–2.79× | 7/7 |
| `ExpC-Single-256M` | `FileStream-ScanAsync-B3` → `Handle-Par-K4-B3` | **2.93×** | 1.76–3.93× | 7/7 |
| `ExpC-Single-256M` | `FileStream-ScanAsync-B3` → `Handle-Par-K8-B3` | **3.11×** | 1.82–3.98× | 7/7 |
| `ExpC-Single-256M` | `FileStream-ScanAsync-S256` → `Handle-Seq-256K-S256` | 1.02× | 0.91–1.47× | 5/7 |
| `ExpC-Single-256M` | `FileStream-ScanAsync-S256` → `Handle-Par-K4-S256` | **2.88×** | 2.16–4.33× | 7/7 |
| `ExpC-Single-256M` | `FileStream-VerifyInt-RW-B3` → `FileStream-VerifyInt-RO-B3` | **2.90×** | 1.83–5.42× | 7/7 |
| `ExpC-Single-256M` | `FileStream-VerifyInt-RW-B3` → `Handle-VerifyInt-RW-W4-B3` | **2.56×** | 1.19–4.99× | 7/7 |
| `ExpC-Single-256M` | `FileStream-VerifyInt-RO-B3` → `Handle-VerifyInt-RW-W4-B3` | 0.88× | 0.40–1.77× | 2/7 |
| `ExpC-MultiFile-8x32M` | `MF-FileStream-ScanAsync-B3` → `MF-Handle-Seq-256K-B3` | 1.01× | 0.63–1.34× | 4/7 |
| `ExpC-MultiFile-8x32M` | `MF-FileStream-ScanAsync-B3` → `MF-Handle-Par-K4-B3` | **0.85×** | 0.73–1.24× | 3/7 |
| `ExpC-MultiFile-8x32M` | `MF-FileStream-VerifyInt-RW` → `MF-Handle-VerifyInt-RW-W4` | 0.98× | 0.80–1.17× | 3/7 |
| `ExpC-MultiFile-8x32M` | `MF-FileStream-VerifyInt-RO` → `MF-FileStream-VerifyInt-RW` | 1.02× | 0.64–1.12× | 5/7 |

## 4. Candidate minimal API shapes (deferred — do NOT add until a consumer is named)

Kept strictly for design continuity if a concrete consumer later satisfies `#186`'s promotion gate. None of these shapes modify `PublicAPI.Shipped.txt` or `PublicAPI.Unshipped.txt` today:

- **`CORE-BOUNDARY-001`:** separate method + result struct carrying no `ChunkId` (impossible to confuse with content identity):
  ```csharp
  public readonly record struct ChunkBoundary(long Offset, int Length);
  // on ChunkScanner:
  public static Task ScanBoundariesAsync(
      Stream source,
      Func<ChunkBoundary, ReadOnlyMemory<byte>, CancellationToken, ValueTask> handler,
      ChunkingProfileId? profileId = null,
      CancellationToken cancellationToken = default);
  ```
- **`CORE-SOURCE-001(a)`:** additive zero-copy overload reusing existing `ChunkScanHandler` and `ChunkScanOptions`:
  ```csharp
  public static Task ScanAsync(
      ReadOnlyMemory<byte> source,
      ChunkScanHandler handler,
      ChunkScanOptions? options = null,
      CancellationToken cancellationToken = default);
  ```
- **`CORE-SOURCE-001(b)`:** caller-owned `SafeFileHandle` overloads with no public worker-count knob (matching `#186`; single-file opt-in semantics and caller-owned stability/flush preconditions documented explicitly):
  ```csharp
  // on ChunkScanner (explicit opt-in carrier for single-large-file SCAN-007):
  public static Task ScanAsync(
      SafeFileHandle source,
      ChunkScanHandler handler,
      ChunkScanOptions? options = null,
      CancellationToken cancellationToken = default);

  // on ChunkManifest (bypasses FileStream.CanWrite / wrapper fallback for pinned handles):
  public static Task<ManifestVerificationResult> VerifyContentIntegrityAsync(
      SafeFileHandle content,
      Stream manifest,
      CancellationToken cancellationToken = default);
  ```

Reopen gates:
- **`CORE-BOUNDARY-001`:** an external consumer needing streaming `(Offset, Length)` cuts without `ChunkId` (or a Patching major/minor bump that drops Core `0.1.0` compatibility).
- **`CORE-SOURCE-001(a)`:** a product caller scanning large in-memory buffers without a `Stream` where removing the `1 MiB` pool rental matters.
- **`CORE-SOURCE-001(b)`:** a named single-large-file workflow needing `SCAN-007`'s `2.9–3.1×` speedup, or a Repository/host workflow holding pinned native `SafeFileHandle`s (or writable handles) needing `V2` parallel integrity verification.

## 5. Limitations

- Single local Windows x64 host (`i3-12100F`, 4C/8T) with warm OS page cache; cold-cache disk behavior and Linux/ARM64 numbers were not collected because all three candidates are `DEFER` with zero `src/` changes.
- Process CPU timings on Windows are quantized to the `15.625 ms` clock tick (affecting `1 MiB` and `16 MiB` CPU rows).
- Early rounds in `ExpA`/`ExpB`/`ExpC` showed transient wall-time spikes (reflected in `IQR` and `min–max`), likely from Windows background scheduling or late tiered-PGO stabilization after 3 warmups; paired per-round ratios and win counts are reported alongside raw `p50`/`p95`/`min`/`max`/`IQR` to keep every comparison transparent.
- `GC.GetTotalAllocatedBytes(precise: true)` is process-wide across threads, so multi-threaded `MF-*` allocation figures capture concurrent pool/task activity in addition to per-file allocations.
