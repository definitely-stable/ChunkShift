# CORE011-SCAN-002 / CORE011-SCAN-003 — Local Evidence (2026-12-27)

Status: local engineering evidence supporting Draft PR for `#153`. Hosted Linux x64/ARM64/NativeAOT and `cross-arch-determinism` validation runs in GitHub Actions CI and Heavy validation.

- Base commit (`origin/main`): `fb40269649212edc30bcbf7e2a59a36213110c3d`
- Environment: local Windows x64, .NET 10 Release (`ChunkShift.Benchmarks`)
- Profile: frozen `fastcdc.gear.chunkshift.v1.64k` (`Minimum = 16 KiB`, `Target = 64 KiB`, `Maximum = 256 KiB`)
- Output equivalence: exact checksum match (`2792183927968080176`) on `f08`, exact `ChunkingReference.Chunk` match on every `core011-scan` and `core011-attribution` sample, plus full `#137` `ScannerDifferentialFuzzTests` pass.

## 1. CORE011-SCAN-002 — Boundary Loop Micro-Optimizations (REJECT)

4-second measured window after warmup (`f08 --target 65536 --seconds 4 --warmup-seconds 2`):

| Variant | `Scan` (ns/byte) | `ScalarLocals` (ns/byte) | Verdict |
| --- | ---: | ---: | --- |
| Baseline (`origin/main`) | 0.407874 | 0.407950 | Retain |
| Candidate A (`MemoryMarshal` + `Unsafe.Add` + 4x unroll) | 0.428882 (+5.1%) | 0.417838 (+2.4%) | REJECT |
| Candidate A2 (`MemoryMarshal` + `Unsafe.Add`, no unroll) | 0.413317 (+1.3%) | 0.411253 (+0.8%) | REJECT |

The loop-carried gear hash chain limits scalar FastCDC boundary latency, and the .NET 10 JIT already eliminates per-byte bounds checks. All Candidate A/A2 edits were reverted.

## 2. CORE011-SCAN-003 — Scanner I/O Buffer Topology (CANDIDATE B2 SELECTED)

Candidates tested against unmodified baseline (`IoBufferSize = 64 KiB`, `bufferCapacity = 256 KiB` for the 64 KiB profile):

- **B1**: `IoBufferSize = 256 KiB`, `bufferCapacity = 512 KiB`
- **B2**: `IoBufferSize = 256 KiB`, `bufferCapacity = 1 MiB` (`Math.Max(chunkCapacity, 4 * IoBufferSize)`)

### Structural counters (`core011-attribution`, 16 MiB, 201 chunks)

| Mode | Metric | Baseline | B1 (256K/512K) | B2 (256K/1M) | B2 vs Baseline |
| --- | --- | ---: | ---: | ---: | ---: |
| `memory` / `file-sequential` | `readCalls` | 258 | 65 | 65 | **−74.8% (4.0×)** |
| `memory` / `file-sequential` | `bytesCopied` | 4,079,778 | 3,177,211 | 1,211,632 | **−70.3% (3.37×)** |
| `fragmented-memory` | `readCalls` | 1,693 | 1,679 | 1,679 | −0.8% |
| `fragmented-memory` | `bytesCopied` | 4,547,596 | 3,333,257 | 965,874 | **−78.8% (4.71×)** |

64 MiB `core011-scan` (`memory` / `file-sequential`): `readCalls` dropped **1,030 → 257 (−75.0%, 4.0×)**.

### End-to-end throughput (`core011-scan`, 10 alternating rounds)

| Workload | Suite | Baseline p50 (MiB/s) | B1 p50 (MiB/s) | B2 p50 (MiB/s) | B2 p50 gain | Baseline → B2 p95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 16 MiB `file-sequential` | BLAKE3-256 | 22.41 ms (714.0) | 21.48 ms (744.8) | 18.89 ms (846.8) | **+18.6%** | 46.50 → 23.42 |
| 16 MiB `file-sequential` | SHA-256 | 23.01 ms (695.3) | 21.80 ms (734.0) | 20.02 ms (799.2) | **+14.9%** | 26.54 → 21.50 |
| 64 MiB `file-sequential` | BLAKE3-256 | 87.14 ms (734.4) | 77.28 ms (828.1) | 76.60 ms (835.5) | **+13.8%** | 90.61 → 77.69 |
| 64 MiB `file-sequential` | SHA-256 | 90.85 ms (704.5) | 81.98 ms (780.6) | 81.38 ms (786.5) | **+11.6%** | 95.08 → 91.27 |
| 16 MiB `memory` | BLAKE3-256 | 15.61 ms (1025.1) | 16.81 ms (951.6) | 16.19 ms (988.6) | −3.6% (noise) | 109.26 → 24.61 |
| 16 MiB `memory` | SHA-256 | 16.68 ms (959.5) | 18.29 ms (874.7) | 16.84 ms (950.3) | −1.0% | 18.93 → 19.37 |
| 64 MiB `memory` | BLAKE3-256 | 61.87 ms (1034.4) | 61.60 ms (1038.9) | 62.02 ms (1032.0) | −0.2% | 65.89 → 66.48 |
| 64 MiB `memory` | SHA-256 | 66.16 ms (967.4) | 66.51 ms (962.3) | 66.54 ms (961.8) | −0.6% | 67.54 → 67.93 |
| 64 MiB `fragmented-memory` | BLAKE3-256 | 62.85 ms (1018.2) | 62.71 ms (1020.6) | 63.06 ms (1014.9) | −0.3% | 64.13 → 65.14 |
| 64 MiB `fragmented-memory` | SHA-256 | 66.76 ms (958.7) | 66.95 ms (955.9) | 66.61 ms (960.8) | +0.2% | 73.69 → 73.76 |

## Limitations

- Single-host local Windows x64 JIT measurements (`file-sequential` ran against OS page cache after warmup).
- Confirmatory Linux x64/ARM64 JIT + NativeAOT and >RAM bounded-memory validation runs in GitHub Actions Heavy validation.
- B2 increases peak pooled buffer size from `256 KiB` to `1 MiB` per active scan (`ArrayPool<byte>.Shared`), still strictly bounded and well under the 128 MiB >RAM envelope.
