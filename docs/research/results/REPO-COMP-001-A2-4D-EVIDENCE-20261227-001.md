# REPO-COMP-001 A2.4d — Decoder Cost, Zstd Level, and Granularity Matrix vs Accelerated Raw (C0H)

- **EvidenceId**: `REPO-COMP-001/A2-4D-EVIDENCE-20261227-001`
- **ExperimentId**: `REPO-COMP-001`
- **Issue refs**: `#138`, `#144`, `#146`, `#147`, `#10`
- **Status**: `EVIDENCE_READY` (pre-Pack-v1 encoding characterization; Pack v1 `#144` is **NOT** frozen)
- **Prior stages**: A0–A2.4c (`PRs #534–#545`). A2.4c (`febd29f7`, hosted run `46838866961`) demonstrated that symmetric hardware CRC32C accelerates both raw (`C0H`) and compressed (`B2`), and set the next question: *"characterize decoder costs / representation and level choice against accelerated raw (not more CRC folding). Keep both suites and per-host strata."*

## 1. Environment, Toolchain, and Methodology

| Property | Value |
| --- | --- |
| Host CPU | 12th Gen Intel Core i3-12100F (4 cores / 8 logical processors) |
| Host OS / Arch | Microsoft Windows 10.0.26300 (`win-x64`) |
| Host RAM | 31.8 GiB (`34,142,830,592` B) |
| Runtime | `.NET 10.0.16` (SDK `10.0.405`), Release build |
| Zstd backend (C#) | `ZstdSharp.Port 0.9.1` |
| Independent oracle | Python `3.14` stdlib `compression.zstd` (`tools/repository-compression-lab/audit_a24d_comp002.py`) |
| CRC32C backend | `sse42-x64` (`RawPackCrc32C.Append(..., accelerated: true)`) + `DOTNET_EnableHWIntrinsic=0` `portable` equivalence verified |
| Chunking profile | Shipping Core `ChunkScanner` (`fastcdc.gear.chunkshift.v1.64k`), **unmodified** |
| Suites | Both `BLAKE3` (`blake3`) and `SHA-256` (`sha256`), reported separately |
| Lab format | Private `CSCLAB03` (`tools/repository-compression-lab/A24dPackFormat.cs`), explicitly lab-only and **NOT** Pack v1 |
| Measurement structure | 1 full warmup block + **5 counterbalanced measured blocks** (alternating forward/reverse variant order), 256 deterministic SHA-256-seeded uncached random lookups + full sequential restore (1-group cache) per block; encode median of 3 builds (2 for L9); separate profiled stage-attribution pass; separate 3-run repack pass (`100% / 75% / 50%` live) |

### Scope Caveats

1. **Local Windows x64 shared-host evidence**: Timing measurements were collected on a single Windows x64 workstation (warm OS page cache; no disk-cold claim). Byte counts, group geometry, read/decode amplification, and exact `ChunkId` equivalence are platform-invariant. Hosted multi-platform (Linux x64 / Linux ARM64 / Windows x64) confirmatory runs remain required before flipping any production default.
2. **No Pack v1 freeze**: `CSCLAB03` is a private experiment container. To ensure fair physical-size comparison against raw P0 (`C0H`, metadata `168 + 68*N` B), tables report both raw `CSCLAB03` savings and Pack v1-equivalent savings (`Pv1%`: single-chunk `168 + 68*N` B; grouped `168 + 68*N + 32*G` B).

## 2. Corpora (Calibration, Holdout, and Real Binary Cross-Check)

All multi-version streams (`4 MiB` per version, `v1..v6`) were chunked by the real shipping `ChunkScanner` (`fastcdc.gear.chunkshift.v1.64k`) and deduplicated by `ChunkObjectKey`:
- **Calibration (`-cal`)**: unique deduplicated chunks across `v1..v3`.
- **Holdout (`-holdout`)**: strictly disjoint *new* unique chunks introduced in `v4..v6` (excluding all `v1..v3` keys).
- **Real binary cross-check (`real-dotnet-bins`)**: deduplicated chunks of compiled Release `.NET 10` assemblies (`ChunkShift.dll`, `ChunkShift.Repository.dll`, `ChunkShift.Repository.CompressionLab.dll`, `ZstdSharp.dll`, `Blake3.dll`).

| Corpus | Split | Unique Chunks | Raw Bytes | Mean Chunk (B) | Logical SHA-256 (prefix) |
| --- | --- | ---: | ---: | ---: | --- |
| `code-text-cal` | calibration | 126 | 9,936,364 | 78,860.0 | `41f349f93280` |
| `code-text-holdout` | holdout | 156 | 12,582,912 | 80,659.7 | `8a24fbbfc7e3` |
| `managed-binary-cal` | calibration | 124 | 8,614,868 | 69,474.7 | `18f2eef65dc2` |
| `managed-binary-holdout` | holdout | 177 | 12,582,912 | 71,089.9 | `6d3ae3ffb1d4` |
| `game-asset-mixed-cal` | calibration | 82 | 7,622,174 | 92,953.3 | `e1afdb90ad58` |
| `game-asset-mixed-holdout` | holdout | 71 | 6,892,642 | 97,079.5 | `3f8ca7f9e4e3` |
| `incompressible-ctrl-cal` | calibration | 99 | 8,298,844 | 83,826.7 | `8e077d181064` |
| `incompressible-ctrl-holdout` | holdout | 66 | 5,418,892 | 82,104.4 | `52f204670200` |
| `real-dotnet-bins` | real-binary-crosscheck | 20 | 1,291,776 | 64,588.8 | `2db553de730e` |

Both `blake3` and `sha256` produced identical chunk counts, raw byte totals, group counts, and compressed payload sizes across every corpus (zero suite drift in physical framing).

## 3. Holdout & Real-Binary Matrix vs Accelerated Raw (`C0H`)

Every variant uses hardware `sse42-x64` CRC32C and bounded reusable payload scratch buffers. Every random and sequential read verified exact `ChunkId` (BLAKE3 or SHA-256) and full restored stream SHA-256 against `C0H`.

### 3.1 `BLAKE3` (`HashSuiteIds.Blake3256V1`) — Holdout + Real Binaries

| Corpus | Variant | Save% (`CSCLAB03`) | Pv1% | Enc MiB/s | Rand p50 (µs) | Rand p95 (µs) | p95 / C0H | Fetch Amp | Dec Amp | Seq MiB/s | Seq / C0H | Raw Grps |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `code-text-holdout` | `C0H` | 0.00 | 0.00 | 127.5 | 66.8 | 204.3 | 1.00 | 1.00 | 1.00 | 464.5 | 1.00 | 156/156 |
| `code-text-holdout` | `Z1-L1` | 93.28 | 93.32 | 262.6 | 65.0 | 175.0 | 0.86 | 0.07 | 1.00 | 439.3 | 0.95 | 0/156 |
| `code-text-holdout` | `Z1-L3` | 93.07 | 93.11 | 310.1 | 64.9 | 166.7 | 0.82 | 0.07 | 1.00 | 316.7 | 0.68 | 0/156 |
| `code-text-holdout` | `Z1-L6` | 93.55 | 93.59 | 106.7 | 65.9 | 203.7 | 1.00 | 0.06 | 1.00 | 478.1 | 1.03 | 0/156 |
| `code-text-holdout` | `Z1-L9` | 93.81 | 93.85 | 82.2 | 60.9 | 152.3 | 0.74 | 0.06 | 1.00 | 551.9 | 1.19 | 0/156 |
| `code-text-holdout` | `G-C4-L3` | 93.49 | 93.49 | 391.4 | 161.5 | 305.5 | 1.50 | 0.26 | 4.00 | 556.1 | 1.20 | 0/39 |
| `code-text-holdout` | `G-C16-L3` | 93.52 | 93.52 | 342.2 | 523.0 | 974.6 | 4.77 | 1.01 | 15.80 | 545.1 | 1.17 | 0/10 |
| `code-text-holdout` | `G-256K-L1` | 93.76 | 93.76 | 537.3 | 119.8 | 200.4 | 0.98 | 0.17 | 2.72 | 573.0 | 1.23 | 0/61 |
| `code-text-holdout` | `G-256K-L3` | 93.31 | 93.31 | 495.0 | 135.0 | 449.8 | 2.20 | 0.18 | 2.72 | 567.9 | 1.22 | 0/61 |
| `code-text-holdout` | `G-1M-L3` | 93.53 | 93.53 | 473.1 | 411.1 | 823.6 | 4.03 | 0.80 | 12.51 | 546.6 | 1.18 | 0/13 |
| `managed-binary-holdout` | `C0H` | 0.00 | 0.00 | 107.7 | 62.3 | 177.7 | 1.00 | 1.00 | 1.00 | 566.2 | 1.00 | 177/177 |
| `managed-binary-holdout` | `Z1-L1` | 49.96 | 50.01 | 115.1 | 130.1 | 327.8 | 1.84 | 0.50 | 1.00 | 285.5 | 0.50 | 0/177 |
| `managed-binary-holdout` | `Z1-L3` | 50.57 | 50.62 | 103.1 | 135.9 | 395.1 | 2.22 | 0.49 | 1.00 | 282.6 | 0.50 | 0/177 |
| `managed-binary-holdout` | `Z1-L6` | 52.63 | 52.67 | 32.5 | 127.1 | 307.0 | 1.73 | 0.47 | 1.00 | 363.6 | 0.64 | 0/177 |
| `managed-binary-holdout` | `Z1-L9` | 52.82 | 52.87 | 30.5 | 124.3 | 276.0 | 1.55 | 0.47 | 1.00 | 340.5 | 0.60 | 0/177 |
| `managed-binary-holdout` | `G-C4-L3` | 54.25 | 54.25 | 97.6 | 380.4 | 672.2 | 3.78 | 1.78 | 3.91 | 336.5 | 0.59 | 0/45 |
| `managed-binary-holdout` | `G-C16-L3` | 56.95 | 56.95 | 125.9 | 1,396.2 | 3,628.3 | 20.42 | 6.69 | 15.57 | 364.4 | 0.64 | 0/12 |
| `managed-binary-holdout` | `G-256K-L1` | 52.43 | 52.43 | 132.1 | 322.4 | 483.1 | 2.72 | 1.43 | 3.02 | 373.6 | 0.66 | 0/60 |
| `managed-binary-holdout` | `G-256K-L3` | 52.98 | 52.98 | 112.2 | 320.5 | 509.7 | 2.87 | 1.42 | 3.02 | 353.1 | 0.62 | 0/60 |
| `managed-binary-holdout` | `G-1M-L3` | 56.85 | 56.85 | 98.3 | 1,270.6 | 3,238.0 | 18.22 | 5.90 | 13.57 | 339.2 | 0.60 | 0/13 |
| `game-asset-mixed-holdout` | `C0H` | 0.00 | 0.00 | 126.8 | 74.9 | 178.9 | 1.00 | 1.00 | 1.00 | 623.2 | 1.00 | 71/71 |
| `game-asset-mixed-holdout` | `Z1-L1` | 21.19 | 21.23 | 106.8 | 150.0 | 402.7 | 2.25 | 0.78 | 1.00 | 452.9 | 0.73 | 27/71 |
| `game-asset-mixed-holdout` | `Z1-L3` | 22.15 | 22.18 | 126.1 | 144.7 | 359.3 | 2.01 | 0.77 | 1.00 | 437.6 | 0.70 | 27/71 |
| `game-asset-mixed-holdout` | `Z1-L6` | 22.74 | 22.77 | 71.6 | 131.2 | 353.4 | 1.98 | 0.76 | 1.00 | 418.7 | 0.67 | 26/71 |
| `game-asset-mixed-holdout` | `Z1-L9` | 23.02 | 23.05 | 42.2 | 127.4 | 342.8 | 1.92 | 0.76 | 1.00 | 327.5 | 0.53 | 26/71 |
| `game-asset-mixed-holdout` | `G-C4-L3` | 22.50 | 22.50 | 122.7 | 431.5 | 625.0 | 3.49 | 3.06 | 3.97 | 435.3 | 0.70 | 0/18 |
| `game-asset-mixed-holdout` | `G-C16-L3` | 23.65 | 23.65 | 120.9 | 1,596.9 | 3,023.9 | 16.90 | 11.69 | 15.35 | 391.4 | 0.63 | 0/5 |
| `game-asset-mixed-holdout` | `G-256K-L1` | 20.74 | 20.74 | 120.5 | 276.9 | 459.9 | 2.57 | 1.73 | 2.19 | 456.3 | 0.73 | 5/34 |
| `game-asset-mixed-holdout` | `G-256K-L3` | 22.28 | 22.28 | 122.0 | 280.1 | 440.0 | 2.46 | 1.70 | 2.19 | 449.9 | 0.72 | 5/34 |
| `incompressible-ctrl-holdout` | `C0H` | 0.00 | 0.00 | 148.3 | 69.1 | 153.4 | 1.00 | 1.00 | 1.00 | 591.8 | 1.00 | 66/66 |
| `incompressible-ctrl-holdout` | `Z1-L3` | -0.04 | 0.00 | 217.5 | 63.3 | 139.7 | 0.91 | 1.00 | 1.00 | 662.0 | 1.12 | 66/66 |
| `incompressible-ctrl-holdout` | `G-C4-L3` | -0.01 | -0.01 | 204.0 | 134.2 | 227.7 | 1.48 | 3.97 | 3.97 | 694.9 | 1.17 | 17/17 |
| `incompressible-ctrl-holdout` | `G-1M-L3` | 0.00 | 0.00 | 182.7 | 323.4 | 465.0 | 3.03 | 11.47 | 11.47 | 646.9 | 1.09 | 6/6 |
| `real-dotnet-bins` | `C0H` | 0.00 | 0.00 | 143.2 | 48.2 | 82.8 | 1.00 | 1.00 | 1.00 | 741.5 | 1.00 | 20/20 |
| `real-dotnet-bins` | `Z1-L1` | 57.97 | 58.02 | 151.8 | 124.8 | 223.4 | 2.70 | 0.41 | 1.00 | 352.9 | 0.48 | 0/20 |
| `real-dotnet-bins` | `Z1-L3` | 60.60 | 60.65 | 82.5 | 124.7 | 241.5 | 2.92 | 0.39 | 1.00 | 383.4 | 0.52 | 0/20 |
| `real-dotnet-bins` | `Z1-L6` | 63.04 | 63.09 | 42.9 | 126.4 | 230.4 | 2.78 | 0.36 | 1.00 | 205.5 | 0.28 | 0/20 |
| `real-dotnet-bins` | `Z1-L9` | 63.32 | 63.37 | 31.0 | 129.1 | 272.1 | 3.29 | 0.36 | 1.00 | 319.9 | 0.43 | 0/20 |
| `real-dotnet-bins` | `G-C4-L3` | 61.65 | 61.65 | 92.9 | 422.0 | 741.5 | 8.96 | 1.51 | 3.98 | 361.4 | 0.49 | 0/5 |
| `real-dotnet-bins` | `G-C16-L3` | 62.23 | 62.24 | 79.4 | 1,635.7 | 4,086.2 | 49.35 | 5.11 | 13.82 | 355.0 | 0.48 | 0/2 |
| `real-dotnet-bins` | `G-256K-L1` | 58.09 | 58.09 | 154.3 | 359.4 | 498.8 | 6.02 | 1.46 | 3.49 | 395.5 | 0.53 | 0/6 |
| `real-dotnet-bins` | `G-256K-L3` | 61.61 | 61.61 | 69.2 | 404.4 | 612.1 | 7.39 | 1.34 | 3.49 | 385.3 | 0.52 | 0/6 |
| `real-dotnet-bins` | `G-1M-L3` | 62.23 | 62.24 | 96.6 | 1,668.9 | 3,814.4 | 46.07 | 5.11 | 13.82 | 354.4 | 0.48 | 0/2 |

### 3.2 `SHA-256` (`HashSuiteIds.Sha256V1`) — Key Holdout & Real-Binary Strata

| Corpus | Variant | Pv1% | Enc MiB/s | Rand p50 (µs) | Rand p95 (µs) | p95 / C0H | Fetch Amp | Dec Amp | Seq MiB/s | Seq / C0H |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `code-text-holdout` | `C0H` | 0.00 | 113.0 | 78.9 | 216.0 | 1.00 | 1.00 | 1.00 | 268.3 | 1.00 |
| `code-text-holdout` | `Z1-L1` | 93.32 | 602.7 | 76.1 | 201.5 | 0.93 | 0.07 | 1.00 | 427.9 | 1.59 |
| `code-text-holdout` | `Z1-L3` | 93.11 | 282.1 | 78.4 | 227.2 | 1.05 | 0.07 | 1.00 | 256.9 | 0.96 |
| `code-text-holdout` | `G-C4-L3` | 93.49 | 377.2 | 177.8 | 333.7 | 1.54 | 0.26 | 4.00 | 581.0 | 2.17 |
| `code-text-holdout` | `G-1M-L3` | 93.53 | 394.0 | 402.1 | 748.7 | 3.47 | 0.80 | 12.51 | 426.6 | 1.59 |
| `managed-binary-holdout` | `C0H` | 0.00 | 112.7 | 73.8 | 203.8 | 1.00 | 1.00 | 1.00 | 398.6 | 1.00 |
| `managed-binary-holdout` | `Z1-L1` | 50.01 | 106.3 | 141.6 | 380.2 | 1.87 | 0.50 | 1.00 | 273.4 | 0.69 |
| `managed-binary-holdout` | `Z1-L3` | 50.62 | 105.2 | 142.9 | 367.7 | 1.80 | 0.49 | 1.00 | 286.6 | 0.72 |
| `managed-binary-holdout` | `Z1-L6` | 52.67 | 47.1 | 133.7 | 310.6 | 1.52 | 0.47 | 1.00 | 291.4 | 0.73 |
| `managed-binary-holdout` | `Z1-L9` | 52.87 | 33.9 | 133.4 | 312.4 | 1.53 | 0.47 | 1.00 | 269.7 | 0.68 |
| `managed-binary-holdout` | `G-C4-L3` | 54.25 | 89.2 | 373.6 | 727.6 | 3.57 | 1.78 | 3.91 | 281.8 | 0.71 |
| `managed-binary-holdout` | `G-256K-L3` | 52.98 | 118.5 | 331.2 | 531.6 | 2.61 | 1.42 | 3.02 | 285.2 | 0.71 |
| `managed-binary-holdout` | `G-1M-L3` | 56.85 | 106.6 | 1,228.1 | 2,726.8 | 13.38 | 5.90 | 13.57 | 334.7 | 0.84 |
| `game-asset-mixed-holdout` | `C0H` | 0.00 | 135.9 | 95.6 | 274.5 | 1.00 | 1.00 | 1.00 | 544.5 | 1.00 |
| `game-asset-mixed-holdout` | `Z1-L3` | 22.18 | 129.3 | 158.7 | 419.9 | 1.53 | 0.77 | 1.00 | 410.3 | 0.75 |
| `game-asset-mixed-holdout` | `G-C4-L3` | 22.50 | 118.6 | 465.0 | 952.2 | 3.47 | 3.06 | 3.97 | 367.5 | 0.68 |
| `game-asset-mixed-holdout` | `G-1M-L3` | 23.62 | 97.4 | 1,095.1 | 1,959.0 | 7.14 | 7.97 | 10.40 | 372.2 | 0.68 |
| `incompressible-ctrl-holdout` | `C0H` | 0.00 | 113.6 | 87.1 | 180.9 | 1.00 | 1.00 | 1.00 | 495.9 | 1.00 |
| `incompressible-ctrl-holdout` | `Z1-L3` | 0.00 | 202.7 | 81.0 | 176.7 | 0.98 | 1.00 | 1.00 | 497.9 | 1.00 |
| `real-dotnet-bins` | `C0H` | 0.00 | 164.1 | 62.6 | 112.6 | 1.00 | 1.00 | 1.00 | 600.4 | 1.00 |
| `real-dotnet-bins` | `Z1-L1` | 58.02 | 134.5 | 135.6 | 259.8 | 2.31 | 0.41 | 1.00 | 330.1 | 0.55 |
| `real-dotnet-bins` | `Z1-L3` | 60.65 | 99.7 | 142.6 | 268.5 | 2.38 | 0.39 | 1.00 | 316.1 | 0.53 |
| `real-dotnet-bins` | `G-C4-L3` | 61.65 | 85.2 | 448.1 | 763.3 | 6.78 | 1.51 | 3.98 | 304.8 | 0.51 |
| `real-dotnet-bins` | `G-1M-L3` | 62.24 | 94.9 | 1,687.3 | 3,584.8 | 31.84 | 5.11 | 13.82 | 324.4 | 0.54 |

Calibration strata (`-cal`) tracked holdout closely across all 4 families: e.g., on `managed-binary-cal` (`blake3`), `Z1-L3` saved `51.23%` (`p95 = 239.1 µs`, `2.06x C0H`), `G-C4-L3` saved `57.31%` (`5.62x C0H`, `3.98x` decode amp), `G-256K-L3` saved `56.65%` (`5.70x C0H`, `3.26x` decode amp), and `G-1M-L3` saved `60.49%` (`20.61x C0H`, `13.92x` decode amp).

## 4. Allocations, Scratch Bounds, and Stage Attribution

With bounded reusable scratch arrays (`A24dPackReader`), random-read allocations across all compressed variants match raw `C0H` (only caller-owned result arrays are allocated: `~18.67 MiB` vs `18.76 MiB` for 256 lookups on `managed-binary-holdout`):

| Variant (`managed-binary-holdout`, `blake3`) | Verify Wall (ms) | Verify Alloc (B) | Payload Scratch (B) | Rand Unwraps | Seq Unwraps | Rand p95 Min–Max (µs) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `C0H` | 27.77 | 109,072 | 0 | 0 | 0 | 151.5–241.9 |
| `Z1-L1` | 32.02 | 536,768 | 338,844 | 256 | 177 | 313.7–608.7 |
| `Z1-L3` | 37.16 | 530,936 | 333,014 | 256 | 177 | 358.3–450.6 |
| `Z1-L6` | 32.37 | 527,840 | 329,922 | 256 | 177 | 265.8–443.2 |
| `Z1-L9` | 27.92 | 526,504 | 328,586 | 256 | 177 | 274.0–295.3 |
| `G-C4-L3` | 28.94 | 889,912 | 706,780 | 256 | 45 | 651.0–832.9 |
| `G-256K-L3` | 33.68 | 574,912 | 390,104 | 256 | 60 | 420.6–1,729.7 |
| `G-1M-L3` | 33.18 | 1,716,464 | 1,536,917 | 256 | 13 | 2,492.0–4,846.7 |
| `G-C16-L3` | 32.60 | 2,718,496 | 2,539,054 | 256 | 12 | 2,320.4–4,861.5 |

### Stage Attribution (Separate Profiled Pass, Hardware `sse42-x64` CRC32C)

| Suite | Corpus | Variant | Total (ms, 3×256) | ZstdDecode | StoredCRC | LogicalHash | PayloadRead | Envelope | Alloc/Copy |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `blake3` | `managed-binary-holdout` | `Z1-L1` | 152.55 | 60.2% | 2.5% | 20.0% | 12.8% | 0.1% | 4.1% |
| `blake3` | `managed-binary-holdout` | `Z1-L3` | 141.64 | 59.1% | 2.9% | 18.6% | 15.1% | 0.1% | 3.9% |
| `blake3` | `managed-binary-holdout` | `Z1-L6` | 138.30 | 48.7% | 2.5% | 29.0% | 14.8% | 0.1% | 4.6% |
| `blake3` | `managed-binary-holdout` | `Z1-L9` | 159.10 | 52.6% | 2.2% | 16.6% | 24.5% | 0.1% | 3.6% |
| `blake3` | `managed-binary-holdout` | `G-C4-L3` | 317.69 | 74.6% | 4.5% | 7.7% | 10.6% | 0.0% | 2.3% |
| `blake3` | `managed-binary-holdout` | `G-256K-L3` | 331.34 | 69.3% | 5.7% | 8.4% | 9.7% | 0.0% | 6.6% |
| `blake3` | `managed-binary-holdout` | `G-1M-L3` | 1,511.35 | 83.0% | 3.2% | 2.6% | 10.4% | 0.0% | 0.7% |
| `sha256` | `managed-binary-holdout` | `Z1-L3` | 274.86 | 31.8% | 13.2% | 31.9% | 16.0% | 0.0% | 6.9% |
| `sha256` | `managed-binary-holdout` | `G-1M-L3` | 1,662.37 | 78.3% | 7.4% | 3.4% | 10.0% | 0.0% | 0.8% |

**Key attribution findings**:
1. With hardware CRC32C (`sse42-x64`), `StoredCRC` drops from `~27.6%` (portable A2.4b) to **`0.6–2.9%`** on BLAKE3 (`Z1`), confirming no further CRC folding is worthwhile.
2. **Zstd decode dominates compressed binary reads** (`49–60%` for `Z1`, exploding to **`75–83%`** for grouped frames because every random lookup decodes `3–15.6×` unneeded sibling bytes!).
3. **Compression level (`L1/L3/L6/L9`) does NOT eliminate decode overhead**: `Z1-L1` decodes at essentially the same speed as `Z1-L3`, while `L6`/`L9` slow encode by `3.0–3.5×` for only `+2.0–2.7` percentage points additional savings. `L3` (with `L1` as fast-ingest policy option) is the clean Pareto knee.

## 5. Raw-Fallback Guard Threshold Sweep (`Z1-L3`, Holdout)

| Corpus (`blake3`) | MinSavings = `0 bps` | `200 bps` (2%) | `500 bps` (5%) | `1000 bps` (10%) |
| --- | --- | --- | --- | --- |
| `code-text-holdout` | 0.00% raw / 93.19% save | 0.00% raw / 93.19% save | 0.00% raw / 93.19% save | 0.00% raw / 93.19% save |
| `managed-binary-holdout` | 0.00% raw / 50.67% save | 0.00% raw / 50.67% save | 0.00% raw / 50.67% save | 0.56% raw / 50.65% save |
| `game-asset-mixed-holdout` | 38.03% raw / 22.20% save | 38.03% raw / 22.20% save | 38.03% raw / 22.20% save | 45.07% raw / 21.69% save |
| `incompressible-ctrl-holdout` | 100.00% raw / 0.00% save | 100.00% raw / 0.00% save | 100.00% raw / 0.00% save | 100.00% raw / 0.00% save |

A runtime policy guard of **`>= 5%` (`500 bps`) net savings** (outside persisted format identity) avoids paying decode CPU for marginal `<5%` savings while preserving 100% of compressible savings on all tested holdout corpora and storing 100% of incompressible chunks raw.

## 6. Copy-Through vs Decode+Re-encode Repack (`managed-binary-cal`)

| Suite | Variant | Live% | Copy-Through: Copied / Rewritten | Copy-Through Wall (ms) | Copy-Through GiB/s | Decode+Reencode Wall (ms) | Decode+Reencode GiB/s | Speedup |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `blake3` | `Z1-L3` | 100% | 124 / 0 | 11.58 | **0.69** | 191.91 | 0.04 | **16.6×** |
| `blake3` | `Z1-L3` | 75% | 98 / 0 | 11.65 | **0.52** | 91.48 | 0.07 | **7.9×** |
| `blake3` | `Z1-L3` | 50% | 64 / 0 | 8.29 | **0.53** | 65.46 | 0.07 | **7.9×** |
| `blake3` | `G-C4-L3` | 100% | 31 / 0 | 12.70 | 0.63 | 102.41 | 0.08 | 8.1× |
| `blake3` | `G-C4-L3` | 75% | 12 / 19 | 49.91 | 0.12 | 88.39 | 0.07 | 1.8× |
| `blake3` | `G-C4-L3` | 50% | 3 / 28 | 55.00 | **0.08** | 53.38 | 0.08 | **1.0×** |
| `blake3` | `G-256K-L3` | 75% | 17 / 21 | 37.13 | 0.16 | 58.94 | 0.10 | 1.6× |
| `blake3` | `G-256K-L3` | 50% | 5 / 30 | 59.86 | **0.07** | 60.56 | 0.07 | **1.0×** |
| `blake3` | `G-1M-L3` | 75% | 1 / 8 | 62.68 | 0.10 | 68.36 | 0.09 | 1.1× |
| `blake3` | `G-1M-L3` | 50% | 0 / 9 | 53.43 | **0.08** | 50.36 | 0.09 | **0.9×** |
| `sha256` | `Z1-L3` | 100% | 124 / 0 | 13.87 | **0.58** | 86.47 | 0.09 | **6.2×** |
| `sha256` | `Z1-L3` | 50% | 64 / 0 | 5.96 | **0.74** | 56.10 | 0.08 | **9.4×** |
| `sha256` | `G-C4-L3` | 50% | 3 / 28 | 36.74 | 0.12 | 44.09 | 0.10 | 1.2× |
| `sha256` | `G-1M-L3` | 50% | 0 / 9 | 60.99 | **0.07** | 46.10 | 0.10 | **0.8×** |

**Crucial repack finding**: Per-chunk framing (`Z1`) preserves **100% byte-only copy-through** at *every* liveness ratio (`7.9–16.6×` faster than decode+re-encode). Under realistic GC churn (`50–75%` live chunks), bounded groups (`G-C4`, `G-256K`, `G-1M`, `G-C16`) experience **61–100% partial-group invalidation**, collapsing copy-through repack back to full decode+re-encode speed (`0.07–0.12 GiB/s`).

## 7. Independent Verification & Negative Integrity Gate

1. **Independent Python 3.14 (`compression.zstd`) audit**: `py -3.14 tools/repository-compression-lab/audit_a24d_comp002.py a24d <out>` independently parsed, CRC32C-checked, decompressed, and verified exact logical SHA-256 on **18/18** retained `CSCLAB03` images (`9` variants × `2` suites on `managed-binary-holdout`).
2. **Hostile/corruption self-test**: `--compression-a24d-selftest` passed on **both** native `sse42-x64` and `DOTNET_EnableHWIntrinsic=0` `portable` runs, rejecting **22/22** negative cases (`11` per suite: truncated file, payload bitflip CRC, payload bitflip zstd decode, raw-length mismatch, stored-length mismatch, missing dict, wrong dict ID, corrupted hash-index ordering, decompression exceeding declared raw length, valid decompress with wrong `ChunkId`, unexpected dict in dict-free frame).
3. **Python unit suite**: `py -3.14 -m unittest discover -s tools/repository-compression-lab -p "test_*.py" -v` -> **68/68 PASS**.
4. **Repository tests**: `dotnet test tests/ChunkShift.Repository.Tests/ChunkShift.Repository.Tests.csproj -c Release` -> **480/480 PASS** (including `RawPackCrc32CAccelerationTests`).

## 8. Summary Verdict for A2.4d

- **Per-chunk zstd (`Z1`, level 3 default / level 1 fast option) + per-chunk raw fallback + hardware CRC32C** captures `50.6%` (`managed-binary`), `60.7%` (`real-dotnet-bins`), `93.1%` (`code-text`), and `22.2%` (`game-asset-mixed`) physical savings with `0.00%` incompressible bloat, `1.00×` decode amplification, `<= 0.49×` binary fetch amplification, and **100% copy-through repack mobility** at every liveness ratio.
- **Bounded seekable chunk groups (`4 / 16 chunks / 256 KiB / 1 MiB`)** add only `+1.0–6.3 pp` extra savings on holdout binaries while inflating random decode amplification to `3.0–15.6×`, random p95 latency to `2.6–49× C0H`, and destroying copy-through repack under partial liveness. **DEFER** from Pack v1.
