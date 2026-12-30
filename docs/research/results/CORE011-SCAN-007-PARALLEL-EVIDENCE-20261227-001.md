# CORE011-SCAN-007 — Exact Speculative Parallel Cutting of Seekable Sources Evidence (2026-12-27)

Status: local engineering decision evidence for `#153` (`CORE011-SCAN-007`) and `#152` (multi-file concurrency lane), plus coupled `CORE011-SCAN-006` (hash-only parallelism) comparison.

- Base commit (`origin/main`): `614efa0` (with `CORE011-SCAN-002` `FastCdcAvx2` active in the sequential baseline, subsequently merged in PR `#624`, commit `9ff88f6`)
- Environment: local Windows 10.0.26300 x64, 12th Gen Intel Core i3-12100F (4 physical cores / 8 logical threads), local NVMe SSD, .NET `10.0.16` Release (`ChunkShift.Benchmarks core011-scan007`)
- Frozen profile: `fastcdc.gear.chunkshift.v1.64k` (`Minimum = 16 KiB`, `Target = 64 KiB`, `Maximum = 256 KiB`)
- Harness: `benchmarks/ChunkShift.Benchmarks/Scan007BenchmarkHarness.cs`

## 1. Algorithm & Contract Design

### Same-Coordinates Convergence Theorem

A FastCDC cut resets all boundary state (`chunkLength = 0`, `gearHash = 0`). Consequently, two executions over the same byte sequence that share any cut position `P` produce identical cuts for all bytes `>= P`.

### Bounded-Memory Sliding-Window Pipelined Construction

To preserve Core's bounded-memory invariant even for 10–100 GiB files, the prototype divides `[initialPosition, Length)` into bounded segments of size `S = 4 MiB` (configurable) with at most `K` segments in flight simultaneously (no wave barrier):

1. **Bounded pooled memory**: `K` segment buffers (`K × 4 MiB`) + `carryTail` (`256 KiB`) + `stitchBuf` (`256 KiB`) = `K × 4 MiB + 0.5 MiB` regardless of file size (`8.5 / 16.5 / 32.5 MiB` for `K = 2 / 4 / 8`).
2. **Parallel read + speculative cut + speculative hash**:
   - Exact `FileStream` (`source.GetType() == typeof(FileStream)`): each worker reads its segment offset directly via `RandomAccess.ReadAsync` (or `RandomAccess.Read` for sync handles) on `SafeFileHandle`, speculatively cuts from local offset 0 (stopping before any incomplete non-EOF tail), and speculatively hashes each completed chunk (`BLAKE3-256` or `SHA-256`).
   - Non-`FileStream` seekable sources (`MemoryStream`, etc.): coordinator fills the segment buffer sequentially and dispatches speculative cutting + hashing to the worker slot.
3. **Exact ordered reconciliation & emission**:
   - Coordinator awaits only the head slot (sliding window — remaining `K - 1` workers keep running without barrier stalls).
   - If `carryLen > 0`, copies `carryTail` + `min(Maximum - carryLen, segLen)` bytes into `stitchBuf` (`BytesCopied` counted), finds and emits the straddling chunk (including the subtle FastCDC v1 case where `segBuf[0]` triggers a cut of length `carryLen`, yielding `localPos = 0` and instant convergence).
   - Advances true sequential cuts inside `segBuf` until `localPos` coincides with any speculative cut start `spec[specIdx].Start`, then emits all remaining pre-hashed chunks of `segBuf` in strict order, awaiting each callback before delivering the next.
   - Immediately recycles the slot buffer to launch the next segment.
4. **Adversarial worst-case bound & adaptive guard**:
   - On misaligned all-zero / periodic inputs where cuts never converge, wasted speculative work is strictly bounded by `(K - 1) / K` per window (and `<= (K - 1)` segments per batch).
   - An adaptive guard skips speculative hashing on consecutive forced-`Maximum` cuts and disables speculation after consecutive non-converging segments, draining remaining bytes sequentially.
5. **Contract preservation**: caller-owned stream (never disposed), `Position` set to EOF on success, non-zero initial `Position` supported (`chunk.Offset` remains 0-relative), cooperative cancellation via linked `CancellationTokenSource` with guaranteed worker drain before returning pooled buffers.

### Exactness Verification

1. **Harness self-checks (`Scan007BenchmarkHarness` Step 1)**: 100% exact `(Offset, Length, ChunkId)` and borrowed-memory hash parity + final `Stream.Position` across `MemoryStream`, `FileStream`, non-zero initial offset (`77777`), 64 MiB `FileStream`, 16 MiB all-zero, and 16 MiB periodic-17 for `K = 1, 2, 4, 8` across both `BLAKE3-256` and `SHA-256`.
2. **`#137` Differential Fuzz Oracle (merged in PR `#623`, commit `4954d58`)**: executed `ScannerDifferentialOracle.VerifyParallelSegmentScannerAsync` (`checkWastedWorkBound: true`, `K = 1/2/4/8`, `8` random jitter trials, cut-relative splits `cut - 1 / cut / cut + 1 / [cut, cut + Minimum)`, forced-Maximum splits, all-zero/periodic inputs, long convergence, multi-segment straddles) on both `Stable64K` and `Compact(256, 1024, 4096)` across both `BLAKE3-256` and `SHA-256`, on both `net8.0` and `net10.0` — **100% PASS**.

## 2. Single-File Scaling & `SCAN-006` Comparison

Quiet-host measurements (`core011-scan007 --rounds 7 --segment-mib 4 --size-mib 64 --large-mib 256`, 7 alternating rounds for 64 MiB, 5 alternating rounds for 256 MiB, OS page cache warm after warmup):

### 2a. 64 MiB Single-File Scaling (`FileStream` & `MemoryStream`, `SCAN-006` vs `SCAN-007`)

| Mode | Suite | Config | p50 (ms) | p95 (ms) | Throughput (GiB/s) | vs `K=1` | CPU (ms) | Pool (MiB) | Waste % | Conv p50/p95 (KiB) | Copy (KiB) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `file` | `BLAKE3` | `Prod-Seq(K=1)` | 60.07 | 71.49 | 1.04 | 1.00× | 78.1 | 1.00 | 0.00% | — | 4,143 |
| `file` | `BLAKE3` | `SCAN006-Hash4` | 54.46 | 63.28 | 1.15 | 1.10× | 78.1 | 4.25 | 0.00% | — | 938 |
| `file` | `BLAKE3` | `SCAN007-K2` | 36.20 | 37.04 | 1.73 | **1.66×** | 62.5 | 8.50 | 2.06% | 79 / 182 | 4,603 |
| `file` | `BLAKE3` | `SCAN007-K4` | 24.80 | 29.04 | 2.52 | **2.42×** | 93.8 | 16.50 | 2.06% | 79 / 182 | 4,603 |
| `file` | `BLAKE3` | `SCAN007-K8` | 21.41 | 28.43 | 2.92 | **2.81×** | 78.1 | 32.50 | 2.06% | 79 / 182 | 4,603 |
| `file` | `SHA256` | `Prod-Seq(K=1)` | 99.99 | 174.03 | 0.63 | 1.00× | 93.8 | 1.00 | 0.00% | — | 4,143 |
| `file` | `SHA256` | `SCAN006-Hash4` | 60.44 | 89.05 | 1.03 | 1.65× | 93.8 | 4.25 | 0.00% | — | 938 |
| `file` | `SHA256` | `SCAN007-K2` | 44.05 | 45.13 | 1.42 | **2.27×** | 78.1 | 8.50 | 2.06% | 79 / 182 | 4,603 |
| `file` | `SHA256` | `SCAN007-K4` | 30.64 | 32.97 | 2.04 | **3.26×** | 93.8 | 16.50 | 2.06% | 79 / 182 | 4,603 |
| `file` | `SHA256` | `SCAN007-K8` | 23.75 | 28.80 | 2.63 | **4.21×** | 78.1 | 32.50 | 2.06% | 79 / 182 | 4,603 |
| `memory` | `BLAKE3` | `Prod-Seq(K=1)` | 51.79 | 59.12 | 1.21 | 1.00× | 46.9 | 1.00 | 0.00% | — | 4,143 |
| `memory` | `BLAKE3` | `SCAN006-Hash4` | 52.31 | 81.95 | 1.19 | 0.99× | 46.9 | 4.25 | 0.00% | — | 938 |
| `memory` | `BLAKE3` | `SCAN007-K2` | 34.14 | 50.61 | 1.83 | **1.52×** | 62.5 | 8.50 | 2.06% | 79 / 182 | 4,603 |
| `memory` | `BLAKE3` | `SCAN007-K4` | 24.60 | 39.59 | 2.54 | **2.11×** | 62.5 | 16.50 | 2.06% | 79 / 182 | 4,603 |
| `memory` | `BLAKE3` | `SCAN007-K8` | 19.84 | 35.90 | 3.15 | **2.61×** | 62.5 | 32.50 | 2.06% | 79 / 182 | 4,603 |
| `memory` | `SHA256` | `Prod-Seq(K=1)` | 91.54 | 114.92 | 0.68 | 1.00× | 62.5 | 1.00 | 0.00% | — | 4,143 |
| `memory` | `SHA256` | `SCAN006-Hash4` | 63.24 | 130.33 | 0.99 | 1.45× | 78.1 | 4.25 | 0.00% | — | 938 |
| `memory` | `SHA256` | `SCAN007-K2` | 49.71 | 91.97 | 1.26 | **1.84×** | 78.1 | 8.50 | 2.06% | 79 / 182 | 4,603 |
| `memory` | `SHA256` | `SCAN007-K4` | 28.53 | 59.86 | 2.19 | **3.21×** | 62.5 | 16.50 | 2.06% | 79 / 182 | 4,603 |
| `memory` | `SHA256` | `SCAN007-K8` | 18.85 | 32.95 | 3.32 | **4.86×** | 78.1 | 32.50 | 2.06% | 79 / 182 | 4,603 |

### 2b. 256 MiB Large-File `FileStream` Scaling (64 bounded 4 MiB segments)

| Suite | `K` | p50 (ms) | p95 (ms) | Throughput (GiB/s) | vs `K=1` | CPU (ms) | Pool (MiB) | Waste % | Conv p50 / p95 / max (KiB) | Copy (KiB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BLAKE3` | `K=1` | 303.08 | 330.63 | 0.82 | 1.00× | 312.5 | 1.00 | 0.00% | — | 15,184 |
| `BLAKE3` | `K=2` | 164.63 | 174.96 | 1.52 | **1.84×** | 296.9 | 8.50 | 2.63% | 91 / 245 / 396 | 19,014 |
| `BLAKE3` | `K=4` | 99.64 | 125.30 | 2.51 | **3.04×** | 312.5 | 16.50 | 2.63% | 91 / 245 / 396 | 19,014 |
| `BLAKE3` | `K=8` | 88.27 | 94.24 | 2.83 | **3.43×** | 343.8 | 32.50 | 2.63% | 91 / 245 / 396 | 19,014 |
| `SHA256` | `K=1` | 320.93 | 344.98 | 0.78 | 1.00× | 312.5 | 1.00 | 0.00% | — | 15,184 |
| `SHA256` | `K=2` | 171.97 | 200.58 | 1.45 | **1.87×** | 312.5 | 8.50 | 2.63% | 91 / 245 / 396 | 19,014 |
| `SHA256` | `K=4` | 108.90 | 119.89 | 2.30 | **2.95×** | 375.0 | 16.50 | 2.63% | 91 / 245 / 396 | 19,014 |
| `SHA256` | `K=8` | 97.80 | 116.00 | 2.56 | **3.28×** | 343.8 | 32.50 | 2.63% | 91 / 245 / 396 | 19,014 |

**Coupled `SCAN-006` assessment**: Parallelizing hashing alone (`SCAN006-Hash4`, sequential cutting) yields only `0.99×–1.10×` on `BLAKE3` (where cutting is already ~50% of work and `Parallel.For` overhead offsets the remaining hash fraction) and `1.45×–1.65×` on `SHA-256`. By contrast, `SCAN-007` parallelizes reading, cutting, and hashing together, achieving **2.42×–3.43×** on `BLAKE3` and **2.95×–4.86×** on `SHA-256` with only **2.06–2.63% wasted speculative bytes** and median convergence in **79–91 KiB** (~1.3 chunks, p95 `<= 245 KiB`, max `396 KiB`).

## 3. Adversarial Worst-Case Inputs (Misaligned All-Zero & Periodic-17)

16 MiB inputs scanned with misaligned `4 MiB + 12,345` byte segments so forced `Maximum` (256 KiB) cuts never coincide with segment starts:

| Input | Config | p50 (ms) | p95 (ms) | vs `K=1` | CPU (ms) | Waste % | Converged Segments |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `AllZero-16M` | `Seq(K=1)` | 15.32 | 18.56 | 1.00× | 15.6 | 0.0% | 0/0 |
| `AllZero-16M` | `K4-Naive` | 14.19 | 17.21 | 1.08× | 46.9 | 74.9% | 0/3 |
| `AllZero-16M` | `K4-Adaptive` | 13.21 | 16.02 | 1.16× | 15.6 | 74.9% | 0/3 |
| `Periodic17-16M` | `Seq(K=1)` | 15.41 | 16.63 | 1.00× | 15.6 | 0.0% | 0/0 |
| `Periodic17-16M` | `K4-Naive` | 13.01 | 14.86 | 1.18× | 15.6 | 74.9% | 0/3 |
| `Periodic17-16M` | `K4-Adaptive` | 13.05 | 14.69 | 1.18× | 15.6 | 74.9% | 0/3 |

- Exactness is 100% preserved even at `0/3` convergence.
- Wasted speculative bytes match the theoretical `(K - 1) / K = 75.0%` upper bound on a single 4-segment prime (`74.9%` observed), while `K4-Adaptive` cuts wasted hash CPU on `AllZero-16M` (`46.9 ms -> 15.6 ms`) by suppressing speculative hashing on consecutive forced-`Maximum` cuts and disabling speculation on subsequent segments of longer adversarial files.

## 4. Critical `#152` Multi-File Concurrency Lane (`4×64 MiB` & `8×32 MiB`)

Aggregate throughput across `N` files scanned simultaneously (256 MiB aggregate payload per round, 5 alternating rounds), comparing:
- `SeqPerFile(K=1)`: current production `ChunkScanner.ScanAsync` (natural inter-file parallelism, `1 MiB` pooled per file);
- `Unthrottled(K=4)`: every file runs `SCAN-007` with `K=4` (`16.5 MiB` pooled per file);
- `Budgeted(K<=4)`: process-wide static worker-slot budget (`Environment.ProcessorCount` total slots);
- `ActiveGate(K=4|1)`: runs `K=4` only when `activeScans == 1`, falling back to `K=1` when `activeScans > 1`.

### 4a. `4×64 MiB` (4 concurrent files on 8 logical threads — half-saturated)

| Suite | Policy | p50 (ms) | p95 (ms) | Agg GiB/s | vs `K=1` | CPU (ms) | Peak Pool (MiB) | Waste % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BLAKE3` | `SeqPerFile(K=1)` | 91.34 | 108.55 | 2.74 | 1.00× | 265.6 | **4.00** | **0.00%** |
| `BLAKE3` | `Unthrottled(K=4)` | 73.11 | 82.53 | 3.42 | **1.25×** | 312.5 | 66.00 (16.5×) | 2.72% |
| `BLAKE3` | `Budgeted(K<=4)` | 105.38 | 127.66 | 2.37 | 0.87× | 343.8 | 46.50 (11.6×) | 1.97% |
| `BLAKE3` | `ActiveGate(K=4|1)` | 84.17 | 95.92 | 2.97 | 1.09× | 328.1 | 19.50 (4.9×) | 0.52% |
| `SHA256` | `SeqPerFile(K=1)` | 107.38 | 126.25 | 2.33 | 1.00× | 359.4 | **4.00** | **0.00%** |
| `SHA256` | `Unthrottled(K=4)` | 81.00 | 87.78 | 3.09 | **1.33×** | 375.0 | 66.00 (16.5×) | 2.72% |
| `SHA256` | `Budgeted(K<=4)` | 126.81 | 140.38 | 1.97 | 0.85× | 359.4 | 46.50 (11.6×) | 1.97% |
| `SHA256` | `ActiveGate(K=4|1)` | 114.35 | 120.80 | 2.19 | 0.94× | 343.8 | 19.50 (4.9×) | 0.52% |

### 4b. `8×32 MiB` (8 concurrent files on 8 logical threads — saturated)

| Suite | Policy | p50 (ms) | p95 (ms) | Agg GiB/s | vs `K=1` | CPU (ms) | Peak Pool (MiB) | Waste % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `BLAKE3` | **`SeqPerFile(K=1)`** | **61.20** | **67.99** | **4.09** | **1.00×** | 281.2 | **8.00** | **0.00%** |
| `BLAKE3` | `Unthrottled(K=4)` | 66.81 | 69.68 | 3.74 | **0.92× (−8%)** | 296.9 | 132.00 (16.5×) | 2.27% |
| `BLAKE3` | `Budgeted(K<=4)` | 64.44 | 87.28 | 3.88 | **0.95× (−5%)** | 265.6 | 50.50 (6.3×) | 0.79% |
| `BLAKE3` | `ActiveGate(K=4|1)` | 67.54 | 78.46 | 3.70 | **0.91× (−9%)** | 296.9 | 23.50 (2.9×) | 0.15% |
| `SHA256` | **`SeqPerFile(K=1)`** | **70.65** | **80.21** | **3.54** | **1.00×** | 328.1 | **8.00** | **0.00%** |
| `SHA256` | `Unthrottled(K=4)` | 72.51 | 87.50 | 3.45 | **0.97× (−3%)** | 359.4 | 132.00 (16.5×) | 2.27% |
| `SHA256` | `Budgeted(K<=4)` | 89.76 | 102.29 | 2.79 | **0.79× (−21%)** | 343.8 | 50.50 (6.3×) | 0.79% |
| `SHA256` | `ActiveGate(K=4|1)` | 74.33 | 86.18 | 3.36 | **0.95× (−5%)** | 343.8 | 23.50 (2.9×) | 0.15% |

**Critical `#152` insight**:
1. Under saturated multi-file concurrency (`8×32 MiB`), sequential-per-file `ChunkScanner.ScanAsync` (`K=1`, with `FastCdcAvx2`) achieves **4.09 GiB/s BLAKE3 / 3.54 GiB/s SHA-256** with **8 MiB** total pooled memory and **0% wasted work** — **beating every intra-file parallel policy** (`Unthrottled`, `Budgeted`, and `ActiveGate`) by **3–21%** while using **3×–16.5× less pooled memory**.
2. Static global worker budgeting (`Budgeted`) performs *worse* than `SeqPerFile` on both `4×64 MiB` (`−13% to −15%`) and `8×32 MiB` (`−5% to −21%`) due to **straggler tail imbalance**: the first scans grab worker slots and finish early while later scans are forced to `K=1` and stretch overall batch latency.
3. Even `ActiveGate` still lets the first arriving scan allocate `16.5 MiB` and spawn 4 workers before the remaining 7 scans increment `activeScans`, causing a `−5% to −9%` batch regression and `2.9×` higher pooled memory.

## 5. Disposition (`CORE011-SCAN-007` & `CORE011-SCAN-006`)

- **`CORE011-SCAN-007` as always-on Class S default inside `ChunkScanner.ScanAsync(Stream)`**: **REJECT / DEFER**.
  1. Regresses saturated multi-file concurrent workloads (`#152`, `8×32 MiB`) by `−3% to −21%` across all tested throttling policies (`Unthrottled`, `Budgeted`, `ActiveGate`) while inflating pooled memory `3×–16.5×` (`8 MiB -> 23.5–132 MiB`).
  2. Violates Core's host-policy boundary (`AGENTS.md`): silently spawning thread-pool fan-out and allocating `16.5–32.5 MiB` inside a generic `Stream` API conflicts with host concurrency and `>RAM` memory budgets.
  3. `RandomAccess` on `FileStream.SafeFileHandle` bypasses user-space `FileStream` buffering and requires exact-type guards (`typeof(FileStream)`).
- **`CORE011-SCAN-007` as explicit opt-in / dedicated seekable file-handle entry point (Class A, e.g. `#186` `CORE-SOURCE-001`b or explicit single-large-file API)**: **EVIDENCE_READY / DEFER TO API DESIGN**.
  - Proven 100% exact (`#137` oracle verified across `BLAKE3` & `SHA-256`, `K=1/2/4/8`, all adversarial cases) with **2.4×–4.9× single-file speedup** (`2.83 GiB/s` BLAKE3 / `2.56 GiB/s` SHA-256 on 256 MiB NVMe `FileStream`), bounded memory (`16.5–32.5 MiB`), and `< 2.7%` speculative waste.
  - Should only be exposed when the caller explicitly knows it is scanning a single large seekable file (rather than running a multi-file concurrent pool).
- **`CORE011-SCAN-006` (bounded cross-chunk hash-only parallelism)**: **DEFER / SUPERSEDED BY `SCAN-007` FOR SEEKABLE SOURCES** (only `0.99×–1.10×` on `BLAKE3` due to sequential boundary cutting + dispatch overhead; only worth revisiting for large non-seekable streams with `SHA-256` if a concrete non-seekable bottleneck arises).

## 6. Limitations

- Local Windows x64 NVMe measurements with warm OS page cache after warmup on 4 physical cores / 8 logical threads (`i3-12100F`); cold-cache NVMe behavior on 1–100 GiB files and high-core-count Linux servers (`16–64` cores) remains to be validated when an explicit Class A entry point is scheduled.
- No production `src/ChunkShift/` files were modified for `SCAN-007` (`PublicAPI.Shipped.txt` untouched); the prototype and full benchmark suite live in `benchmarks/ChunkShift.Benchmarks/Scan007BenchmarkHarness.cs`.
