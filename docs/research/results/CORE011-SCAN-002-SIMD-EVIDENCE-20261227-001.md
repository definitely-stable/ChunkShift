# CORE011-SCAN-002 — Multi-Lane Scalar / AVX2 SIMD / Two-Stage SS-CDC FastCDC Evidence (2026-12-27)

Status: local engineering decision evidence for `#153` (`CORE011-SCAN-002`, lanes `002a`, `002b`, `002c`). Hosted Linux x64/ARM64 JIT, NativeAOT, and `cross-arch-determinism` confirmation runs in GitHub Actions CI and Heavy validation.

- Base commit (`origin/main`): `614efa0` (branch `perf/153-scan002-scan007`)
- Environment: local Windows 10.0.26300 x64, 12th Gen Intel Core i3-12100F (4 physical cores / 8 logical threads), .NET `10.0.16` Release (`ChunkShift.Benchmarks`)
- Hardware ISA flags: `SSE2=True`, `AVX=True`, `AVX2=True`, `AVX512F=False`, `AdvSimd=False`, `Vector256.IsHardwareAccelerated=True`, `Vector512.IsHardwareAccelerated=False`
- Frozen profile: `fastcdc.gear.chunkshift.v1.64k` (`Minimum = 16 KiB`, `Target = 64 KiB`, `Maximum = 256 KiB`)
- Prior baseline context: PR `#615` (`docs/research/results/CORE011-SCAN-002-003-LOCAL-EVIDENCE-20261227-001.md`) rejected single-chain scalar micro-optimizations (`002a0`: 4× unroll `+5.1%`, `Unsafe.Add` `+1.3%`) and adopted `CORE011-SCAN-003` B2 buffer topology (`IoBufferSize = 256 KiB`, `bufferCapacity = 1 MiB`).

## 1. Exactness Argument & Verification

In the frozen FastCDC v1 Gear recurrence `h = unchecked((h << 1) + G[b])` over `uint64` (ring arithmetic mod `2^64`), every byte's contribution shifts left by 1 per update and drops out completely after 64 updates (`2^k ≡ 0 mod 2^64` for all `k >= 64`). With frozen v1 semantics (hashing starts from `h = 0` at chunk-relative position `Minimum`), at every chunk-relative position `p >= Minimum + 63`, the 64-bit hash `h(p)` equals the exact 64-byte window hash over `[p - 63, p]`.

- Chunk-relative positions `[Minimum, Minimum + 62]` (at most 63 bytes per chunk) keep the exact zero-started scalar recurrence.
- For `p >= Minimum + 63`, independent lanes starting at `pos + j * B` (`j >= 1`, `B >= 64`) warm up over the 63 preceding bytes `[pos + j * B - 63, pos + j * B - 1]`, which are strictly in-bounds (`>= pos + 1 >= 0`) even when streaming `ChunkBoundaryState.Scan` begins mid-chunk at `source[0]`.
- Cold hit resolution (`ResolveEarliestHit`) scans lanes in ascending byte order (`0 .. k - 1`) and uses the saved `blockStartH0` for lane 0 whenever `tStart < 63`, guaranteeing zero negative indexing and exact earliest-hit precedence even when a later lane hits at a smaller step `t` than an earlier lane.
- When a super-block completes with no hit, lane `k - 1`'s final 64-bit hash carries forward into `_gearHash`, preserving bit-identical 64-bit state across arbitrary stream read boundaries.

### Equivalence Evidence

1. **16 MiB `f08` checksum parity**: every candidate kernel reproduced the exact scalar reference cut sequence (`225` chunks, checksum `2792183927968080176`) plus 7 adversarial/edge buffers (`all-zero-512k`, `periodic-512k`, `Minimum + 62/63/64`, `Target + 128`, `Maximum`) and compact profile `(128, 512, 2048)`.
2. **`#137` Differential Fuzz Oracle (merged in PR `#623`, commit `4954d58`)**: executed `ScannerDifferentialOracle.VerifyBoundaryFinder`, `VerifyStreamPropertiesP1ToP6Async`, `VerifyStreamOrderingAndBorrowLifetimeAsync`, and `VerifyStreamCancellationAndFaultsAsync` on both `net8.0` and `net10.0` (`24/24` PASS on each TFM) against:
   - Production `ChunkBoundaryState.Scan` (AVX2 `8L + 4L`) on `Stable64K` and `Compact(256, 1024, 4096)`;
   - Parameterized `FastCdcAvx2.ScanRegionParameterized` across all 8 geometries `k ∈ {4, 8} × B ∈ {256, 512, 1024, 4096}` (covering `Minimum + 62/63/64` switchover, lane/block edges, 63-byte warm-up interiors, multi-candidate OR-groups, strict/relaxed `Target` switch within one group, and non-aligned subsequent chunks);
   - Production `ChunkScanner.ScanAsync` across both `BLAKE3-256` (`chunkshift.blake3-256.v1`) and `SHA-256` (`chunkshift.sha256.v1`).
3. **Permanent unit suite**: `tests/ChunkShift.Tests/Chunking/FastCdcAvx2Tests.cs` (`net8.0` and `net10.0`) + full `ChunkShift.Tests` suite (`872/872` PASS on `net8.0` and `net10.0`).
4. **Independent reference preservation**: `FastCdcScalar.FindCut` and `ChunkingReference.Chunk` remain 100% pure scalar, so every test and benchmark continues to differentially validate AVX2 `ChunkBoundaryState.Scan` against the independent scalar reference.

## 2. Step 2 — 64-Bit Gear Table Gather Prerequisite (`002b`)

Quiet-host measurement (`core011-scan002 --rounds 15 --warmup 48`, 16 MiB, pure Gear step with no cut predicate, 15 alternating rounds):

| Probe (no predicate) | p50 (ns/B) | p95 (ns/B) | min (ns/B) | Throughput (GiB/s) | vs 1L Scalar |
| --- | ---: | ---: | ---: | ---: | ---: |
| `Chain-Scalar1L` | 0.5464 | 0.5917 | 0.5125 | 1.70 | 1.00× |
| `Chain-Scalar2L` | 0.3471 | 0.4022 | 0.2718 | 2.68 | 1.57× |
| `Chain-Scalar4L` | 0.2634 | 0.3411 | 0.2135 | 3.54 | 2.07× |
| `Chain-Avx2Gather4L-B1` (byte-by-byte `vpgatherdq`) | 0.4459 | 0.4809 | 0.3914 | 2.09 | 1.23× |
| `Chain-Avx2Gather4L-U32` (batched `uint` + `vpgatherdq`) | 0.2871 | 0.3267 | 0.2434 | 3.24 | 1.90× |
| `Chain-Avx2Gather8L-U32` (2× `vpgatherdq`) | 0.2974 | 0.3360 | 0.2430 | 3.13 | 1.84× |
| **`Chain-Avx2Load4L` (scalar L1 loads + `Vector256.Create`)** | **0.2630** | **0.3215** | **0.1973** | **3.54** | **2.08×** |
| `Chain-Avx2Load8L` (scalar L1 loads + 2× `Vector256.Create`) | 0.2819 | 0.3612 | 0.2366 | 3.30 | 1.94× |

**Key finding**: Scalar L1d table loads into `Vector256<ulong>` (`Chain-Avx2Load4L`, `0.2630 ns/B`, `2.08×`) **outperform** `vpgatherdq` (`0.2871–0.4459 ns/B`) even on Alder Lake where `vpgatherdq` is relatively fast — AND avoid `vpgatherdq` entirely, making the kernel immune to Intel Downfall `vpgather` microcode penalties (Skylake/Ice Lake/Tiger Lake hosted runners) and AMD Zen microcoded gather latency, while requiring zero `unsafe` blocks.

## 3. Step 3 — Full Boundary Scan Matrix (`002a`, `002b`, `002c`)

Quiet-host measurement (`core011-scan002 --rounds 15 --warmup 48`, 16 MiB/sample, 15 alternating rounds; `ProdScan` reflects integrated `FastCdcAvx2` in `ChunkBoundaryState.Scan`, while `ScalarLocals` is pure scalar `FastCdcScalar.FindCut`):

| Variant | Lane | p50 (ns/B) | p95 (ns/B) | min (ns/B) | GiB/s | vs `ScalarLocals` | vs `ChainFloor` |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `ScalarLocals` (pure scalar reference) | baseline | 0.4592 | 0.5655 | 0.4079 | 2.03 | 1.00× | 1.11× |
| `ChainFloor` (single-chain floor) | floor | 0.5085 | 0.5875 | 0.4174 | 1.83 | 0.90× | 1.00× |
| **`ProdScan` (`ChunkBoundaryState.Scan` + `FastCdcAvx2`)** | **adopted** | **0.3454** | **0.4038** | **0.2380** | **2.70** | **1.33×** | **1.47×** |
| `002a-Scalar2L-B1024` | 002a | 0.4669 | 0.6664 | 0.3916 | 1.99 | 0.98× | 1.09× |
| `002a-Scalar2L-B2048` | 002a | 0.4638 | 0.6553 | 0.3738 | 2.01 | 0.99× | 1.10× |
| `002a-Scalar4L-B512` | 002a | 0.4300 | 0.5752 | 0.3597 | 2.17 | 1.07× | 1.18× |
| `002a-Scalar4L-B1024` | 002a | 0.4554 | 0.5834 | 0.3407 | 2.04 | 1.01× | 1.12× |
| `002a-Scalar4L-B2048` | 002a | 0.4291 | 0.6032 | 0.3343 | 2.17 | 1.07× | 1.18× |
| `002a-Scalar4L-B4096` | 002a | 0.4532 | 0.5875 | 0.3518 | 2.05 | 1.01× | 1.12× |
| `002a-Scalar8L-B1024` | 002a | 0.5671 | 0.7183 | 0.4270 | 1.64 | 0.81× | 0.90× |
| `002b-Avx2Gather4L-B512` | 002b | 0.3285 | 0.3837 | 0.2971 | 2.84 | 1.40× | 1.55× |
| `002b-Avx2Gather4L-B1024` | 002b | 0.3263 | 0.4340 | 0.2886 | 2.85 | 1.41× | 1.56× |
| `002b-Avx2Gather4L-B2048` | 002b | 0.3836 | 0.4289 | 0.2868 | 2.43 | 1.20× | 1.33× |
| `002b-Avx2Gather8L-B1024` | 002b | 0.3507 | 0.3988 | 0.3083 | 2.66 | 1.31× | 1.45× |
| `002b-Avx2Load4L-B1024` | 002b | 0.3132 | 0.3932 | 0.2364 | 2.97 | 1.47× | 1.62× |
| **`002b-Avx2Load4L-B2048`** | **002b** | **0.2833** | **0.3956** | **0.2339** | **3.29** | **1.62×** | **1.79×** |
| `002b-Avx2Load8L-B512` | 002b | 0.3204 | 0.4107 | 0.2541 | 2.91 | 1.43× | 1.59× |
| **`002b-Avx2Load8L-B1024`** | **002b** | **0.2851** | **0.3760** | **0.2389** | **3.27** | **1.61×** | **1.78×** |
| `002b-Avx2Load8L-B2048` | 002b | 0.2886 | 0.4152 | 0.2564 | 3.23 | 1.59× | 1.76× |
| `002c-SsCdcEager-4L` | 002c | 1.1343 | 1.2712 | 0.9452 | 0.82 | 0.40× | 0.45× |
| `002c-SsCdcLazy-4L-B1024` | 002c | 0.5685 | 0.7713 | 0.4798 | 1.64 | 0.81× | 0.89× |

Standalone `f08` 4-second window check (`f08 --target 65536 --seconds 4 --warmup-seconds 2`):
- `Scan` (integrated `FastCdcAvx2`): `0.4448 ns/B` (`536` passes) vs `ScalarLocals` `0.5802 ns/B` (`411` passes, **1.30× faster**) and `ChainFloor` `0.5194 ns/B` (**1.17× faster than the single-chain floor**).

`DOTNET_JitDisasm` verification of `FastCdcAvx2.Scan8L`:
- Confirmed zero per-byte bounds checks, zero stack spills in the active 8-lane loop (`r15, r12, r11, rbx, r10, r9, rsi, rcx` hold all 8 lane pointers; `ymm2`/`ymm3` hold the 8 hash lanes; `ymm4` accumulates `vpand + vpcmpeqq + vpor`; single `vptest ymm4, ymm4` + `jne` per 256 bytes), and zero stack spills in the 63-step negative-`nint` warmup loop.

## 4. Step 4 — End-to-End Cut + Hash Impact

### 4a. Paired Alternating In-Memory Cut + Hash (`core011-scan002`, 15 rounds, 16 MiB)

| Hash Suite | Scalar Baseline p50 (p95) | `002b` AVX2 p50 (p95) | End-to-End Gain |
| --- | ---: | ---: | ---: |
| `BLAKE3-256` (`chunkshift.blake3-256.v1`) | 13.115 ms / 1,220.0 MiB/s (13.713 ms) | **9.993 ms / 1,601.1 MiB/s (11.196 ms)** | **+31.2% (1.31×)** |
| `SHA-256` (`chunkshift.sha256.v1`) | 16.965 ms / 943.1 MiB/s (17.498 ms) | **13.851 ms / 1,155.1 MiB/s (14.683 ms)** | **+22.5% (1.22×)** |

### 4b. Production `ChunkScanner.ScanAsync` (`core011-scan`, 64 MiB, 8 rounds, unmodified baseline vs integrated `FastCdcAvx2`)

| Mode | Suite | Baseline min / p50 (MiB/s) | Candidate min / p50 (MiB/s) | min / p50 Gain |
| --- | --- | ---: | ---: | ---: |
| `memory` | `BLAKE3-256` | 53.44 / 57.71 ms (1,109.0) | **48.26 / 54.92 ms (1,165.3)** | **+10.7% / +5.1%** |
| `memory` | `SHA-256` | 67.68 / 72.63 ms (881.2) | **62.73 / 71.78 ms (891.6)** | **+7.9% / +1.2%** |
| `fragmented-memory` | `BLAKE3-256` | 53.65 / 60.01 ms (1,066.4) | **48.19 / 56.10 ms (1,140.8)** | **+11.3% / +7.0%** |
| `fragmented-memory` | `SHA-256` | 69.61 / 72.34 ms (884.7) | **62.54 / 69.32 ms (923.2)** | **+11.3% / +4.4%** |
| `file-sequential` | `BLAKE3-256` | 68.78 / 75.21 ms (850.9) | 66.04 / 76.45 ms (837.2) | +4.1% / −1.6% (page-cache/I/O noise) |
| `file-sequential` | `SHA-256` | 84.81 / 89.57 ms (714.5) | **80.31 / 87.62 ms (730.4)** | **+5.6% / +2.2%** |

Note: `core011-scan` baseline vs candidate ran as two separate processes during shared-host activity; the quiet-host paired alternating run (§4a) and `ProdScan` vs `ScalarLocals` (§3) provide the clean controlled A/B comparison (`1.33×–1.62×` boundary speedup, `+22.5%–31.2%` CPU-bound cut+hash speedup). On quiet host (separate `SCAN-007` benchmark harness `Prod-Seq(K=1)` baseline, tracked in the follow-up PR), integrated `ChunkScanner.ScanAsync` reached `1.21 GiB/s` (`51.79 ms` on 64 MiB `memory` BLAKE3) and `1.04 GiB/s` (`60.07 ms` on 64 MiB `file` BLAKE3), up from `~1.01 GiB/s` (`62 ms`) / `~0.82 GiB/s` (`76.6 ms`) in PR `#615`.

## 5. Architecture & Cross-Platform Notes (AVX-512 & ARM64 NEON)

- **AVX-512 (`Vector512<ulong>`)**: `Avx512F.IsSupported` is `false` on this Alder Lake i3-12100F host. A `Vector512` 8-lane path is not integrated into `src/ChunkShift/` without measured AVX-512 hardware evidence (and AVX-512 downclocking / gather characteristics vary significantly across Xeon/EPYC generations).
- **ARM64 NEON (`AdvSimd.Arm64`) feasibility note**: ARM64 NEON provides 128-bit registers (`Vector128<ulong>` = 2 lanes) with `AdvSimd.ShiftLeftLogical`, `AdvSimd.Add`, `AdvSimd.And`, `AdvSimd.Arm64.CompareEqual`, and `AdvSimd.Or`. A 4-lane (`2 × Vector128<ulong>`) or 8-lane (`4 × Vector128<ulong>`) NEON backend using the exact same scalar-L1-load + SIMD-update+predicate structure is structurally feasible with zero `unsafe` code, and ARM64 CPUs have 32 SIMD registers (zero spill risk). However, because `FastCdcScalar` already runs at `ScalarLocals / ChainFloor = 1.23` on ARM64 (F08 evidence) and no ARM64 host is available locally, an ARM64 NEON path is **DEFERRED** pending direct ARM64 hardware benchmarking; on ARM64, `Avx2.IsSupported` constant-folds to `false` and the AVX2 path is dead-code-eliminated by JIT and NativeAOT.

## 6. Dispositions (`CORE011-SCAN-002`)

| Sub-lane | Verdict | Rationale |
| --- | --- | --- |
| `002a` (`k=2/4/8` scalar lanes + OR-reduction) | **REJECT** | Even with register-frugal 16-step group OR-reduction, scalar predicate ALU (`((h & mask) - 1)`) erodes chain parallelism (`0.81×–1.07×` vs `ScalarLocals`). |
| `002b` (AVX2 `Vector256<ulong>` scalar-L1-load `8L + 4L`, `B = 1024`) | **ADOPT** | Integrated in `src/ChunkShift/Chunking/FastCdcAvx2.cs` + `ChunkBoundaryState.cs`. Beats single-chain `ChainFloor` by **1.47×–1.78×**, speeds boundary scanning by **1.33×–1.61×**, delivers **+22.5% to +31.2%** end-to-end CPU-bound scan speedup across BLAKE3 and SHA-256, zero heap allocations, zero threads, zero `unsafe`, zero `vpgather` (Downfall-immune), zero public API changes, 100% `#137` oracle verified. |
| `002b` (AVX2 `vpgatherdq` gather) | **REJECT** | Slower than scalar L1 loads (`0.326` vs `0.283–0.285 ns/B`), requires `unsafe`, and suffers Downfall / Zen gather penalties on cloud runners. |
| `002b` (AVX-512 / ARM64 NEON) | **DEFER** | Requires dedicated AVX-512 and ARM64 hardware measurement before adoption. |
| `002c` (two-stage SS-CDC, eager & lazy) | **REJECT** | Eager (`0.40×`) wastes work on ~22% skipped `[0, Minimum)` prefixes and must evaluate both `StrictMask` and `RelaxedMask` per byte (`RelaxedMask` is not a bitwise subset of `StrictMask` in `FastCdcMasks`); lazy (`0.81×`) is bottlenecked by scalar bitmap packing without AVX-512 `k`-mask registers. |

## 7. Limitations

- Local Windows x64 JIT measurements on one consumer Alder Lake CPU (`i3-12100F`, 4C/8T).
- Confirmatory hosted Linux x64 (Xeon/EPYC), Linux ARM64, NativeAOT (`DOTNET_JitDisasm` / AOT codegen), and `cross-arch-determinism` validation runs in GitHub Actions CI and Heavy validation.
