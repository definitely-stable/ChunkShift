# CORE011-SCAN-ADVSIMD — ARM64 `AdvSimd.Arm64` Multi-Lane FastCDC Evidence (2026-12-30)

Status: **REJECT** — hosted `ubuntu-24.04-arm` engineering decision evidence for `#153` (`CORE011-SCAN-002`, ARM64 NEON / `AdvSimd.Arm64` follow-up to PR `#624`). Production `ChunkBoundaryState` dispatch and `src/ChunkShift/Chunking/FastCdcAdvSimd.cs` were removed after proving exactness and measuring consistent regressions across **two independent Arm Neoverse generations** (Neoverse V3 and Neoverse N2).

- Base commit (`origin/main`): `4a7ffea`
- Prototype/exactness commit: `fba1beb` (GitHub PR merge ref `8997c833`)
- Clean REJECT revert commit: `ff55a07` (GitHub PR merge ref `abe5aa34`)
- Frozen profile: `fastcdc.gear.chunkshift.v1.64k` (`Minimum = 16 KiB`, `Target = 64 KiB`, `Maximum = 256 KiB`)
- Workload: 16 MiB deterministic input (`seed = 0x0f085ca22026`, `225` chunks, reference cut checksum `2792183927968080176`), 20 alternating forward/reverse rounds per variant after Tier-1 warmup (`48` calls with pauses)
- Harness: `benchmarks/ChunkShift.Benchmarks/AdvSimdBenchmarkHarness.cs` (`core011-scan-advsimd`), workflow `.github/workflows/core011-scan-advsimd.yml`
- Shared registry note: `benchmarks/experiments/research-registry.v1.json` and `docs/research/EXPERIMENT-INDEX.md` are intentionally left unchanged in this PR to avoid merge conflicts with active PR `#631`; `CORE011-SCAN-002` remains `EVIDENCE_READY` for the adopted x64 AVX2 path (`PR #624`).

## 1. Environments (Two Independent Hosted `ubuntu-24.04-arm` Runners)

| Run | GitHub Actions RunId | Commit / Merge Ref | OS / Runtime | ARM Core (`MIDR`) | Cores / ISA |
| --- | --- | --- | --- | --- | --- |
| Run 1 (prototype live in `src/`) | `52809688129` | `fba1beb` / `8997c833` | Ubuntu 24.04.5 LTS, .NET `10.0.16` | `0x41` / `0xd84` (**Arm Neoverse V3**) | 4 cores; `AdvSimd=True`, `AdvSimd.Arm64=True`, `Aes=True`, `sve`, `sve2` |
| Run 2 (clean REJECT + `f08`) | `52812298829` | `ff55a07` / `abe5aa34` | Ubuntu 24.04.5 LTS, .NET `10.0.16` | `0x41` / `0xd49` (**Arm Neoverse N2**) | 4 cores; `AdvSimd=True`, `AdvSimd.Arm64=True`, `Aes=True`, `sve`, `sve2` |

Note: Run 1 exited with code 2 after completing the full benchmark and uploading its artifact (`core011-scan-advsimd-52809688129`, 53,486-byte JSON) because the trailing `f08` step omitted `--variant`. Run 2 fixed the `f08` loop (`Scan`, `ScalarLocals`, `ChainFloor`) and exited `success`.

## 2. Exactness & Cross-Architecture Proof (`fba1beb`)

The prototype `FastCdcAdvSimd` (`8L + 4L`, `B = 1024`, scalar L1d loads into `Vector128<ulong>`, `CMTST` via `AdvSimd.Arm64.CompareTest`, `UMINV` via `AdvSimd.Arm64.MinAcross`, zero `unsafe` code) was verified bit-for-bit equivalent to `FastCdcScalar.FindCut` and `ChunkingReference.Chunk`:

1. **Harness Step 1 (both ARM64 runners)**: all 26 benchmark kernels + `ProdScan` + `ScalarBoundaryScan` matched the scalar reference across 16 MiB (`225` chunks, checksum `2792183927968080176`), 7 adversarial/edge buffers (`all-zero-512k`, `periodic-512k`, `Minimum + 62/63/64`, `Target + 128`, `Maximum`), and compact profile `(128, 512, 2048)`.
2. **Hosted `heavy-validation` (`52809687736` on `fba1beb`)**:
   - `native (linux-x64)`: **success**
   - `native (linux-arm64)`: **success** — ran `FastCdcAdvSimdTests` (geometries `k ∈ {4, 8} × B ∈ {64, 256, 512, 1024, 2048, 4096}`, streaming read schedules, mid-chunk first-63-byte hit splits, edge lengths across `BLAKE3-256` and `SHA-256`, zero/0xFF/periodic corpora, zero-mask & carry-state checks), `ScannerDifferentialOracle.VerifyAdvSimdBoundaryFinderIfSupported` on `Stable64K` and `Compact(256, 1024, 4096)`, independent vectors, extended fuzz suites, and `linux-arm64` NativeAOT package-smoke parity.
   - `cross-arch-determinism`: **success** — identical JIT/NativeAOT x64 vs ARM64 outputs.
3. **Hosted `ci.yml` (`52809687796`), `codeql.yml` (`52809687622`), `dependency-review` (`52809687104`), `conventional-title` (`52809687822`) on `fba1beb`**: all **success**.

## 3. Step 2 — Pure Gear Chain Throughput Probe (no predicate, 16 MiB, 20 alternating rounds)

| Probe (no predicate) | V3 (`0xd84`) p50 (ns/B) | V3 GiB/s | V3 vs 1L | N2 (`0xd49`) p50 (ns/B) | N2 GiB/s | N2 vs 1L |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `Chain-Scalar1L` | 0.3423 | 2.72 | 1.00× | 0.3634 | 2.56 | 1.00× |
| `Chain-Scalar2L` | 0.2878 | 3.24 | 1.19× | 0.3213 | 2.90 | 1.13× |
| **`Chain-Scalar4L`** | **0.2470** | **3.77** | **1.39×** | **0.2676** | **3.48** | **1.36×** |
| `Chain-Scalar8L` | 0.3196 | 2.91 | 1.07× | 0.3870 | 2.41 | 0.94× |
| `Chain-AdvSimdLoad2L` (`Vector128.Create`) | 0.7810 | 1.19 | 0.44× | 0.8402 | 1.11 | 0.43× |
| `Chain-AdvSimdLoad4L` (`Vector128.Create`) | 0.8199 | 1.14 | 0.42× | 0.7884 | 1.18 | 0.46× |
| `Chain-AdvSimdLoad8L` (`Vector128.Create`) | 0.8611 | 1.08 | 0.40× | 0.7940 | 1.17 | 0.46× |
| `Chain-AdvSimdAddSelf4L` (`Add(h,h)`) | 0.8231 | 1.13 | 0.42× | 0.7516 | 1.24 | 0.48× |
| `Chain-AdvSimdAddSelf8L` (`Add(h,h)`) | 0.8608 | 1.08 | 0.40× | 0.7815 | 1.19 | 0.47× |
| `Chain-AdvSimdLd1-4L` (`unsafe` `ldr d` + `ld1`) | 0.3196 | 2.91 | 1.07× | 0.3232 | 2.88 | 1.12× |
| `Chain-AdvSimdLd1-8L` (`unsafe` `ldr d` + `ld1`) | 0.3255 | 2.86 | 1.05× | 0.4088 | 2.28 | 0.89× |

**Root cause**:
1. Unlike x64 (where scalar L1d loads into `Vector256<ulong>` ran at `2.08×` single-chain scalar), **safe `Vector128.Create` table loads cross the integer-to-NEON bank (`fmov`/`ins`) and hit a throughput wall of `0.75–0.86 ns/B` regardless of lane count (2L, 4L, or 8L)** — `2.1×–2.5×` slower than single-chain scalar `Chain-Scalar1L` even with **no predicate**.
2. Bypassing GPRs entirely via `unsafe` `AdvSimd.LoadVector64` + `AdvSimd.LoadAndInsertScalar` (`ldr d` + `ld1 {v.d}[1]`) eliminates the GPR→NEON transfer penalty (`0.3196–0.3232 ns/B` for 4L), yet still trails `Chain-Scalar4L` (`0.2470–0.2676 ns/B`) by `1.21×–1.29×` because `ld1 {v.d}[1]` lacks scaled-register addressing (`[xTbl, xIdx, lsl #3]`) and competes on NEON/load issue ports.

## 4. Step 3 — Full Boundary Scan Matrix (16 MiB, 20 alternating rounds)

| Variant | Family | V3 (`0xd84`) p50 (sd / p95) | V3 GiB/s | V3 vs `ScalarLocals` | N2 (`0xd49`) p50 (sd / p95) | N2 GiB/s | N2 vs `ScalarLocals` |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **`ScalarLocals`** | baseline | **0.2804** (0.0566 / 0.3839) | **3.32** | **1.00×** | **0.3522** (0.0093 / 0.3728) | **2.64** | **1.00×** |
| `ScalarBoundaryScan` | baseline | 0.2989 (0.0716 / 0.4565) | 3.12 | 0.94× | 0.3534 (0.0117 / 0.3691) | 2.64 | 1.00× |
| `ProdScan` (Run 1: AdvSimd; Run 2: scalar) | prod | 0.5672 (0.0062 / 0.5779) | 1.64 | **0.49×** | 0.3506 (0.0152 / 0.3818) | 2.66 | **1.00×** |
| `ChainFloor` (in-process Step 3; see §6 note) | floor | 0.3669 (0.0816 / 0.4274) | 2.54 | 0.76× | 0.5207 (0.0108 / 0.5255) | 1.79 | 0.68× |
| `Scalar2L-B1024` | scalar-ml | 0.3336 (0.0138 / 0.3390) | 2.79 | 0.84× | 0.4310 (0.0030 / 0.4349) | 2.16 | 0.82× |
| `Scalar4L-B1024` | scalar-ml | 0.3175 (0.0026 / 0.3199) | 2.93 | 0.88× | 0.4130 (0.0018 / 0.4148) | 2.26 | 0.85× |
| `Scalar4L-B2048` | scalar-ml | 0.3077 (0.0082 / 0.3271) | 3.03 | 0.91× | 0.4060 (0.0026 / 0.4094) | 2.29 | 0.87× |
| `Scalar8L-B1024` | scalar-ml | 0.3128 (0.0416 / 0.3436) | 2.98 | 0.90× | 0.4065 (0.0027 / 0.4118) | 2.29 | 0.87× |
| `AdvSimd-2L-Cmtst-B1024` | advsimd | 1.1021 (0.1200 / 1.1343) | 0.85 | 0.25× | 1.0757 (0.0015 / 1.0786) | 0.87 | 0.33× |
| `AdvSimd-4L-Cmtst-B512` | advsimd | 0.6229 (0.0015 / 0.6240) | 1.50 | 0.45× | 0.5919 (0.0010 / 0.5935) | 1.57 | 0.60× |
| `AdvSimd-4L-Cmtst-B1024` | advsimd | 0.6017 (0.0020 / 0.6048) | 1.55 | 0.47× | 0.5753 (0.0018 / 0.5785) | 1.62 | 0.61× |
| `AdvSimd-4L-Cmtst-B2048` | advsimd | 0.5853 (0.0093 / 0.6073) | 1.59 | 0.48× | 0.5617 (0.0024 / 0.5653) | 1.66 | 0.63× |
| `AdvSimd-4L-Cmtst-B4096` | advsimd | 0.5561 (0.0189 / 0.6045) | 1.67 | 0.50× | 0.5472 (0.0499 / 0.5641) | 1.70 | 0.64× |
| `AdvSimd-4L-Cmeq-B1024` | advsimd | 0.6685 (0.0032 / 0.6748) | 1.39 | 0.42× | 0.6359 (0.0294 / 0.6505) | 1.46 | 0.55× |
| `AdvSimd-4L-AddSelf-B1024` | advsimd | 0.5988 (0.0021 / 0.6027) | 1.56 | 0.47× | 0.5758 (0.0020 / 0.5783) | 1.62 | 0.61× |
| `AdvSimd-4L-G16-B1024` | advsimd | 0.6040 (0.0021 / 0.6070) | 1.54 | 0.46× | 0.5777 (0.0014 / 0.5792) | 1.61 | 0.61× |
| `AdvSimd-4L-G64-B1024` | advsimd | 0.5981 (0.0027 / 0.6017) | 1.56 | 0.47× | 0.5743 (0.0023 / 0.5784) | 1.62 | 0.61× |
| `AdvSimd-6L-Cmtst-B1024` | advsimd | 0.8063 (0.0070 / 0.8154) | 1.16 | 0.35× | 0.7430 (0.0015 / 0.7463) | 1.25 | 0.47× |
| `AdvSimd-8L-Cmtst-B512` | advsimd | 0.5839 (0.0021 / 0.5881) | 1.60 | 0.48× | 0.5564 (0.0019 / 0.5605) | 1.67 | 0.63× |
| `AdvSimd-8L-Cmtst-B1024` | advsimd | 0.5505 (0.0084 / 0.5717) | 1.69 | 0.51× | 0.5331 (0.0023 / 0.5373) | 1.75 | 0.66× |
| `AdvSimd-8L-Cmtst-B2048` | advsimd | 0.5255 (0.0163 / 0.5660) | 1.77 | 0.53× | 0.5181 (0.0035 / 0.5241) | 1.80 | 0.68× |
| `AdvSimd-8L-Cmeq-B1024` | advsimd | 0.8532 (0.0085 / 0.8748) | 1.09 | 0.33× | 0.7635 (0.0020 / 0.7659) | 1.22 | 0.46× |
| `AdvSimd-8L-AddSelf-B1024` | advsimd | 0.5499 (0.0064 / 0.5680) | 1.69 | 0.51× | 0.5266 (0.0024 / 0.5303) | 1.77 | 0.67× |
| `AdvSimd-8L-G16-B1024` | advsimd | 0.5480 (0.0071 / 0.5665) | 1.70 | 0.51× | 0.5335 (0.0029 / 0.5391) | 1.75 | 0.66× |
| `AdvSimd-8L-G64-B1024` | advsimd | 0.5484 (0.0091 / 0.5698) | 1.70 | 0.51× | 0.5345 (0.0018 / 0.5370) | 1.74 | 0.66× |
| `AdvSimd-8L4L-B1024` (Run 1: `-Prod`) | advsimd | 0.5585 (0.0034 / 0.5649) | 1.67 | 0.50× | 0.5401 (0.0015 / 0.5421) | 1.72 | 0.65× |
| `AdvSimd-8L-U64Bytes-B1024` | advsimd | 0.7895 (0.0064 / 0.7971) | 1.18 | 0.36× | 0.7607 (0.0021 / 0.7645) | 1.22 | 0.46× |
| `AdvSimdLd1-4L-Cmtst-B1024` | diag-ld1 | 0.4045 (0.0048 / 0.4143) | 2.30 | 0.69× | 0.3997 (0.0022 / 0.4029) | 2.33 | 0.88× |
| `AdvSimdLd1-8L-Cmtst-B1024` | diag-ld1 | 0.3995 (0.0087 / 0.4250) | 2.33 | 0.70× | 0.3921 (0.0024 / 0.3972) | 2.38 | 0.90× |
| `AdvSimdLd1-8L-Cmtst-B2048` | diag-ld1 | 0.3905 (0.0185 / 0.4390) | 2.38 | 0.72× | 0.3941 (0.0027 / 0.4007) | 2.36 | 0.89× |

Microarchitectural sub-observations (consistent on both V3 and N2):
- `CMTST` (`AdvSimd.Arm64.CompareTest`) beats `And + CompareEqual` (`0.5331–0.5505` vs `0.7635–0.8532 ns/B` on `8L-B1024`, `1.43×–1.55×` faster).
- `Add(h, h)` is indistinguishable from `ShiftLeftLogical(h, 1)` (`±0.006 ns/B`).
- Group sizes `16`, `32`, and `64` are within `~1%` of each other.
- Batched `ulong` byte loads (`AdvSimd-8L-U64Bytes-B1024`) regress severely (`0.7607–0.7895 ns/B`).
- Even safe multi-lane scalar (`Scalar2L`/`4L`/`8L` with branchless `((h & mask) - 1) | ...` OR-reduction) trails `ScalarLocals` (`0.82×–0.91×`).

## 5. Step 4 — Paired Alternating Boundary + Cut/Hash A/B (16 MiB, 20 rounds)

### Run 1 — Arm Neoverse V3 (`0xd84`, `52809688129`, `FastCdcAdvSimd` live in `ProdScan`)

| Mode | Suite | Baseline p50 (MiB/s, sd, p95) | Candidate p50 (MiB/s, sd, p95) | Gain (Speedup) |
| --- | --- | ---: | ---: | ---: |
| `boundary-256k-window` | none | `ScalarBoundaryScan` 5.008 ms (3,195.0, 0.044, 5.095) | `ProdScan` 9.589 ms (1,668.5, 0.024, 9.621) | **−47.8% (0.522×)** |
| `boundary-state-256k` | `BLAKE3-256` | `ScalarBoundaryScan` 17.423 ms (918.3, 0.025, 17.469) | `ProdScan` 21.922 ms (729.9, 0.037, 21.985) | **−20.5% (0.795×)** |
| `find-cut` | `BLAKE3-256` | `ScalarLocals` 17.190 ms (930.7, 0.026, 17.223) | `AdvSimd-8L-Cmtst-B2048` 21.185 ms (755.3, 0.103, 21.515) | **−18.9% (0.811×)** |
| `boundary-state-256k` | `SHA-256` | `ScalarBoundaryScan` 13.389 ms (1,195.0, 0.017, 13.416) | `ProdScan` 17.883 ms (894.7, 0.212, 18.389) | **−25.1% (0.749×)** |
| `find-cut` | `SHA-256` | `ScalarLocals` 13.160 ms (1,215.8, 0.030, 13.196) | `AdvSimd-8L-Cmtst-B2048` 17.310 ms (924.3, 0.141, 17.575) | **−24.0% (0.760×)** |

### Run 2 — Arm Neoverse N2 (`0xd49`, `52812298829`, `ProdScan` reverted to scalar)

| Mode | Suite | Baseline p50 (MiB/s, sd, p95) | Candidate p50 (MiB/s, sd, p95) | Gain (Speedup) |
| --- | --- | ---: | ---: | ---: |
| `boundary-256k-window` | none | `ScalarBoundaryScan` 6.013 ms (2,660.7, 0.172, 6.265) | `ProdScan` (scalar) 5.801 ms (2,758.2, 0.045, 5.875) | +3.7% (1.037×) |
| `find-cut-only` | none | `ScalarLocals` 6.009 ms (2,662.7, 0.128, 6.177) | `AdvSimd-8L4L-B1024` 9.075 ms (1,763.0, 0.025, 9.114) | **−33.8% (0.662×)** |
| `boundary-state-256k` | `BLAKE3-256` | `ScalarBoundaryScan` 19.097 ms (837.8, 0.046, 19.154) | `ProdScan` (scalar) 18.724 ms (854.5, 0.052, 18.818) | +2.0% (1.020×) |
| `find-cut` | `BLAKE3-256` | `ScalarLocals` 18.547 ms (862.7, 0.102, 18.677) | `AdvSimd-8L-Cmtst-B2048` 21.408 ms (747.4, 0.026, 21.436) | **−13.4% (0.866×)** |
| `find-cut-diag-ld1` | `BLAKE3-256` | `ScalarLocals` 18.378 ms (870.6, 0.043, 18.426) | `AdvSimdLd1-8L-Cmtst-B1024` 19.199 ms (833.4, 0.021, 19.232) | **−4.3% (0.957×)** |
| `boundary-state-256k` | `SHA-256` | `ScalarBoundaryScan` 14.463 ms (1,106.3, 0.242, 14.763) | `ProdScan` (scalar) 14.737 ms (1,085.7, 0.085, 14.903) | −1.9% (0.981×) |
| `find-cut` | `SHA-256` | `ScalarLocals` 14.683 ms (1,089.7, 0.344, 14.746) | `AdvSimd-8L-Cmtst-B2048` 16.982 ms (942.2, 0.023, 17.011) | **−13.5% (0.865×)** |
| `find-cut-diag-ld1` | `SHA-256` | `ScalarLocals` 14.386 ms (1,112.2, 0.334, 14.701) | `AdvSimdLd1-8L-Cmtst-B1024` 14.739 ms (1,085.6, 0.033, 14.755) | **−2.4% (0.976×)** |

## 6. Standalone `f08` Cross-Check (Run 2, Neoverse N2 `0xd49`, 4 s window)

| Variant | Passes | Bytes | ns/B | Checksum | Unhashed Fraction |
| --- | ---: | ---: | ---: | --- | ---: |
| `Scan` (pure scalar) | 696 | 11,676,942,336 | 0.3428 | `2792183927968080176` | 0.2197 |
| `ScalarLocals` | 691 | 11,593,056,256 | 0.3451 | `2792183927968080176` | 0.2197 |
| `ChainFloor` | 850 | 14,260,633,600 | 0.2806 | `4809069123148402224` | 0.2197 |

`ScalarLocals / ChainFloor = 0.3451 / 0.2806 = 1.23`, reproducing the historical ARM64 `f08` ratio cited in `CORE011-SCAN-002-SIMD-EVIDENCE-20261227-001.md` §5. Note the discrepancy on `ChainFloor` between standalone `f08` (`0.2806 ns/B`) and Step 3 inside `AdvSimdBenchmarkHarness` (`0.5207 ns/B` on N2, `0.3669 ns/B` on V3), while `ScalarLocals` matches closely (`0.3451` vs `0.3522 ns/B`, `2.0%`). This does not affect any `AdvSimd` vs `ScalarLocals` comparison; all `AdvSimd` verdicts are derived directly against `ScalarLocals` / `ScalarBoundaryScan` in paired alternating rounds.

## 7. Disposition & Follow-Up

| Candidate | Verdict | Rationale |
| --- | --- | --- |
| ARM64 `AdvSimd.Arm64` (`Vector128.Create`, `8L + 4L`, `2L/4L/6L/8L`, `B=512..4096`) | **REJECT** | Exact across all tested inputs and `heavy-validation` (`52809687736`), but **regresses severely on both Arm Neoverse V3 (`0.49×–0.53×` boundary, `−18.9%` to `−25.1%` end-to-end) and Neoverse N2 (`0.65×–0.68×` boundary, `−13.4%` to `−13.5%` end-to-end)**. Dispatch and prototype removed from `src/ChunkShift/` and `tests/ChunkShift.Tests/`. |
| ARM64 `AdvSimd.Arm64` `unsafe` direct `ld1` (`AdvSimdLd1-*`) | **REJECT** | Eliminates GPR→NEON transfer penalty but still loses to `ScalarLocals` on both Neoverse V3 (`0.69×–0.72×`) and Neoverse N2 (`0.88×–0.90×`; `−2.4%` to `−4.3%` end-to-end) while requiring `unsafe`. |

Uninvestigated future options (outside this PR's `AdvSimd` scope):
- **`SVE2` (`System.Runtime.Intrinsics.Arm.Sve`, `net10.0+` only)**: both `0xd84` and `0xd49` expose `sve`/`sve2`, which provides predicated vector gather (`LD1D`) without GPR→SIMD bank transfers. Requires dedicated evaluation given `net8.0` does not support `Sve`.
- **Scalar multi-lane with reduced predicate cost**: `Chain-Scalar4L` reached `0.2470 ns/B` (V3) / `0.2676 ns/B` (N2) without predicate, suggesting a non-NEON integer-only experiment could test cheaper predicate accumulation against `ScalarLocals`.
