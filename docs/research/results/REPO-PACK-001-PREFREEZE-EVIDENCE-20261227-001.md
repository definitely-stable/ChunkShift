# REPO-PACK-001 — Pre-Freeze Pack Size, FrameDirectory & R1-B4c Overlap Evidence

EvidenceId: `REPO-PACK-001/PREFREEZE-EVIDENCE-20261227-001`  
Status: **PROVISIONAL PRE-FREEZE MEASUREMENT (Pack v1 `#144` NOT frozen)**  
Owning issues: `#10`, `#133`, `#144`  
Lab tooling: `tools/repository-pack-lab/`  
Raw JSON data:
- `tools/repository-pack-lab/results/pack-size-matrix.json`
- `tools/repository-pack-lab/results/directory-encoding.json`
- `tools/repository-pack-lab/results/r1b4c-overlap.json`

## Environment & Provenance

- OS / Arch / Runtime: `Microsoft Windows 10.0.26300`, `X64`, `.NET 10.0.16`, `8` logical processors
- Hardware CRC32C backend reported by `RawPackCrc32C.AcceleratedBackend`: `sse42-x64`
- Workload (`pack-size-matrix`): `268,435,456` bytes (`256 MiB`) deterministic mixed corpus (40% text/code-like, 35% structured binary, 25% incompressible random), SHA-256 `4a9a99ef6c07e8a25dd0cc92ecfdd6bd27b9e6355bffeaed257a2152b9abf770`, `2,409` FastCDC chunks via real `ChunkScanner`
- Base commit: `614efa0` (`origin/main`) on branch `research/pre-144-pack-readiness`
- **Host caveat**: Local measurements ran on a shared workstation alongside other concurrent builds/runs. Absolute GiB/s figures are directional; structural overheads, ceiling utilization, exact output equivalence, relative hardware-CRC32C ratios, and paired `R1-B4c` comparisons are the decision-bearing observations. Hosted CI confirmation is required before promoting any scheduling default.

## 1. Pack-Size Target Matrix (`16 / 32 / 64 / 128 MiB`)

Protocol: `1` warmup + `5` measured samples per cell; hard ceilings held constant at `maxFrames = 65,536`, `maxIndexBytes = 8 MiB`, `maxFrameBytes = 16 MiB`.

Exact identity parity verified across every sample and target size:
- `chunkshift.blake3-256.v1` sequence digest: `32ad1ef0bbafa6bd31aa7e4d3c6b25249a47c9b5371fd8450bb5c782b3fe427e`
- `chunkshift.sha256.v1` sequence digest: `585a134dc009863cf5f7e5620fd573dd40b1f5da41fd2e444d3b1d1d0b2ea980`
- Output content digest (both suites, all targets): `4a9a99ef6c07e8a25dd0cc92ecfdd6bd27b9e6355bffeaed257a2152b9abf770`

| Suite | Target (MiB) | Packs | Min/Max Frames | Index B/chunk | Overhead % | Write Amp | Frame Ceil % | Index Ceil % | Finalize p50 (ms) | Rand Read p50 (µs) | Rebuild Portable (GiB/s) | Verify Accel CRC (GiB/s) | Accel / Portable | Restore p50 (GiB/s) | Peak WS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `blake3-256.v1` | 16 | 17 | 24 / 175 | 68.0 | 0.0621% | 1.000621 | 0.267% | 0.142% | 0.116 | 137.2 | 0.0774 | 0.1357 | 1.75x | 0.1595 | 68.95 |
| `blake3-256.v1` | 32 | 9 | 14 / 348 | 68.0 | 0.0616% | 1.000616 | 0.531% | 0.282% | 0.163 | 127.7 | 0.0969 | 0.2677 | 2.76x | 0.1694 | 74.38 |
| `blake3-256.v1` | 64 | 5 | 9 / 612 | 68.0 | 0.0613% | 1.000613 | 0.934% | 0.496% | 0.236 | 119.7 | 0.1666 | 0.3911 | 2.35x | 0.3544 | 74.38 |
| `blake3-256.v1` | 128 | 3 | 3 / 1226 | 68.0 | 0.0612% | 1.000612 | 1.871% | 0.994% | 0.422 | 132.7 | 0.1164 | 0.2488 | 2.14x | 0.1816 | 76.61 |
| `sha256.v1` | 16 | 17 | 24 / 175 | 68.0 | 0.0621% | 1.000621 | 0.267% | 0.142% | 0.111 | 146.2 | 0.0864 | 0.1764 | 2.04x | 0.1873 | 76.61 |
| `sha256.v1` | 32 | 9 | 14 / 348 | 68.0 | 0.0616% | 1.000616 | 0.531% | 0.282% | 0.164 | 146.9 | 0.0918 | 0.2049 | 2.23x | 0.1787 | 76.61 |
| `sha256.v1` | 64 | 5 | 9 / 612 | 68.0 | 0.0613% | 1.000613 | 0.934% | 0.496% | 0.258 | 154.1 | 0.1164 | 0.2430 | 2.09x | 0.2101 | 76.61 |
| `sha256.v1` | 128 | 3 | 3 / 1226 | 68.0 | 0.0612% | 1.000612 | 1.871% | 0.994% | 0.416 | 137.6 | 0.1859 | 0.3500 | 1.88x | 0.3044 | 76.61 |

Key findings:
1. **Structural overhead is negligible (`0.0612%–0.0621%`)** across all four targets; moving from `16 MiB` to `128 MiB` saves only `0.98 B/chunk` of fixed header/footer/trailer bytes.
2. **Hard ceilings have large headroom**: at `128 MiB`, `maxFrames = 1,226` (`1.87%` of `65,536`) and index size is `~81.4 KiB` (`0.99%` of `8 MiB`). Even with small 4 KiB average chunks, `32–64 MiB` stays well below `maxFrames = 65,536` and `maxIndexBytes = 8 MiB`.
3. **Finalization latency stays sub-millisecond** (`0.11–0.42 ms` p50) because `CompleteAsync` writes only cold metadata and flushes once.
4. **Hardware CRC32C (`sse42-x64`) accelerates verification by `1.75x–2.76x`** across every single cell on both hash suites.
5. **Measurement note on allocations**: `PackSizeMatrixRunner` captured `GC.GetAllocatedBytesForCurrentThread()` across `await` continuations, which migrated between thread-pool threads and produced invalid negative deltas (retained transparently in raw JSON, intentionally omitted from the summary table). Peak working set remained tightly bounded (`68.9–76.6 MiB`).

**Pre-#144 guidance**: Keep pack target size strictly **Repository/backend policy** (not a wire-format constant). `32–64 MiB` provides the best balance between pack count, remote range locality, finalize latency, and headroom under hard ceilings.

## 2. FrameDirectory Encoding Comparison (Monotone Offsets)

`HashIndex` (`36 B/frame`: `32 B ChunkId + 4 B Ordinal`) is held constant. Compared 5 FrameDirectory schemes across `N = 256 / 1,024 / 4,096 / 16,384 / 65,536` frames (realistic FastCDC size distribution with 50% raw / 50% compressed-like `stored < raw`, `20` decode samples, `10,000` random probes).

Representative results at `N = 65,536` frames (full matrix in `directory-encoding.json`):

| Scheme | Dir B/frame | Total Index B/frame | Dir Size @ 65,536 | Full Decode p50 (µs) | Full Decode p95 (µs) | Rand Lookup p50 (ns) | Rand Lookup p95 (ns) | Rand Avg (ns) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Fixed32_CurrentP0` | 32.000 | 68.000 | 2,097,152 B | 489.35 | 1,260.10 | 0 | 100 | 168.0 |
| `PrefixSumCompact24` | 24.000 | 60.000 | 1,572,864 B | 581.90 | 868.57 | 100 | 100 | 155.5 |
| `Compact16_Ckpt64` | 16.125 | 52.125 | 1,056,768 B | 506.60 | 777.45 | 100 | 100 | 176.2 |
| `VarintDelta_Ckpt64` | 9.632 | 45.632 | 631,249 B | 1,054.50 | 1,544.71 | 400 | 800 | 529.8 |
| `VarintDelta_Ckpt256` | 9.491 | 45.491 | 622,033 B | 979.90 | 1,331.55 | 1,500 | 3,000 | 1,631.4 |

Hostile-input safety checks (`allPassed = true`):
- `Fixed32` rejects non-monotone offsets.
- `Compact16_Ckpt64` rejects forged checkpoints.
- `VarintDelta` rejects uint32 overflow, truncated varints, and forged checkpoints.

**Pre-#144 guidance**: Because the 36 B `HashIndex` entry dominates per-frame index size, variable-length varint encoding saves only `~22.5 B/frame` (`0.034%` of a 64 KiB-chunk pack) while adding varint/checkpoint parsing complexity, `2.0x–2.2x` slower full decode, and `3x–9.7x` slower random lookups. Recommend **`PrefixSumCompact24` (`24 B/frame`: `offset:u64, rawLen:u32, storedLen:u32, crc32c:u32, encoding:u16, flags:u16`)** (or keeping `Fixed32` if `>4 GiB` single-frame lengths are ever required) for Pack v1 `#144`: fixed-width, direct O(1) offset lookup, zero varint/checkpoint attack surface.

## 3. `R1-B4c` Bounded Build/Verify Overlap Disposition

Compared current serial `build → close → verify → next` against bounded depth-1 overlap (`max 2 in-flight packs`, `max pending bytes = 2 × target`) on `256 MiB` deterministic input, alternating execution order per round (`1` warmup + `5` measured paired rounds).

| Suite | Target (MiB) | Packs | Serial p50 (ms) | Verify Share % | Overlap p50 (ms) | Paired Median Speedup | Pairs Favoring Overlap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `blake3-256.v1` | 16 | 17 | 5,411.13 | 47.92% | 2,833.96 | **1.928x** | 5 / 5 |
| `blake3-256.v1` | 32 | 9 | 5,849.75 | 47.11% | 3,208.47 | **1.842x** | 5 / 5 |
| `sha256.v1` | 16 | 17 | 7,195.11 | 46.67% | 3,083.71 | **2.260x** | 5 / 5 |
| `sha256.v1` | 32 | 9 | 5,494.43 | 43.81% | 3,029.19 | **1.729x** | 5 / 5 |

- Fault-abort invariant check: `PASS` (`faultAbortCleanedAllFiles = true`).
- Exact logical digest parity: `PASS` across all `20/20` measured pairs.
- **Disposition**: **`ADOPT_AFTER_HOSTED_CONFIRMATION`**. Bounded depth-1 verify overlap eliminates nearly half of serial ingest wall time under portable CRC32C. Before adopting in production coordinator code, run hosted CI confirmation **both with portable and hardware CRC32C**, because accelerating CRC32C lowers the verify share. `R1-B4c` does **not** alter the Pack wire format and therefore does **not** block `#144`.

## Limitations

- Single local Windows x64 host with concurrent background load; Linux x64/ARM64 hosted runs are required before promoting `R1-B4c` or locking default pack targets.
- Cross-thread `GC.GetAllocatedBytesForCurrentThread()` values in `pack-size-matrix.json` and `r1b4c-overlap.json` are invalid across `await` and excluded from claims.
- No remote HTTP/S3/R2 range-request latency measured here (covered by `#146` / `#148`).
