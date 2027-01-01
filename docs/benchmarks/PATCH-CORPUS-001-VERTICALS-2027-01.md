# PATCH-CORPUS-001 — Applied Benchmark Corpus Across New Verticals (Games, >2 GiB, AI/SQLite, Desktop)

EvidenceId: `PATCH-CORPUS-001-EVIDENCE-20270101-001`  
ExperimentId: `PATCH-CORPUS-001`  
Status: `EVIDENCE_READY`  
Owning issue(s): #7  
Implementation PR(s): — (zero `src/` changes; applied measurement & guidance corpus)  
Date: 2027-01-01

Related documents:
- Practical game-asset guide: [GAME-ASSET-PACKAGING-GUIDE.md](GAME-ASSET-PACKAGING-GUIDE.md)
- Standalone harness & generators: [tools/verticals-benchmark-lab/README.md](../../tools/verticals-benchmark-lab/README.md)
- Machine-readable evidence ledger: [patch-corpus-001-verticals-20270101.json](../../benchmarks/experiments/patch-corpus-001-verticals-20270101.json)

---

## 1. Purpose & Prior Gaps Closed

Prior ChunkShift evidence explicitly noted three unmeasured product domains:

- `docs/benchmarks/CDC-0.1-REAL-CORPUS.md` §5: *"Neither game family is a PAK/IoStore or Unity bundle"* and *"There is no true DB or VM image family."*
- `docs/research/results/PATCH-PREFREEZE-001-EVIDENCE-20260928-001.md` §Limitations: *"Game assets, installers and databases are not represented."*
- `docs/research/results/PATCH-APPLY-001-EVIDENCE-20260929-001.md` §Limitations: D17/A2 bounded apply memory (`<= 64 MiB` over idle) was inferred beyond the pre-freeze corpus rather than measured on `> 2 GiB` (`> int.MaxValue`) artifacts.

`PATCH-CORPUS-001` evaluates the unmodified shipped `ChunkShift` + `ChunkShift.Patching` public APIs (`origin/main` @ `4896021`) across **23 measured scenarios spanning 4 applied verticals** — including **honest negative and neutral boundaries** — with 100% bit-for-bit `SHA-256` reconstruction verification and 14/14 independent `tools/csp-fixtures/decode.py` conformance checks.

**No production code under `src/`, no `PublicAPI.*.txt`, and no persisted format/profile/hash semantics were modified.**

---

## 2. Provenance, Methodology & Environment

### 2.1 Synthetic Container Provenance Disclosure

All benchmark inputs in this study are **deterministic, procedurally generated, spec-accurate binary containers** built from fixed 64-bit seeds (zero proprietary/commercial game archives or third-party AI model weights are committed to or required by this repository). Specifically:

- **Vertical 1 (Game Containers)** implements real binary container specifications: Godot PCK v2 (`GDPC`), UnityFS v7 (`UnityFS`, including native `liblz4.so.1` 128 KiB `ChunkBasedCompression` and `lzma.FORMAT_ALONE` solid stream), and unencrypted Unreal `.pak` v8 (`0x5A6F12E1` footer + SHA-1 index hash).
- **Vertical 2 (>2 GiB)** uses a deterministic streaming 1 MiB region generator (`3.0 GiB = 3,221,225,472 B > int.MaxValue`) with unique per-region seeds (no artificial intra-file self-deduplication).
- **Vertical 3 (AI Artifacts & Local Databases)** uses real `sqlite3` `3.53.1` databases with FTS5 full-text indexes, spec-accurate `GGUF` v3 headers/KV metadata/32-byte-aligned tensor blocks, and real `onnx.proto3` wire-format `ModelProto`/`GraphProto`/`NodeProto`/`TensorProto` protobuf files. SQLite here is strictly evaluated as an **application/user data artifact** (catalog + FTS5 index), completely unrelated to ChunkShift repository metadata or trust/rollback boundaries (`RFC-0006`, `REPOSITORY-R1C-*`).
- **Vertical 4 (Desktop App Folder)** combines 98 real `.NET 11.0.1` runtime DLLs (`26,213,728 B`) with generated application assemblies/configs, UI assets, a 60.6 MB real SQLite+FTS5 catalog, and a 67.3 MB uncompressed `.pak` resource bundle (`163` files, `~163.5 MB`).

### 2.2 Exact Execution Record

| Field | Value |
| --- | --- |
| `ExperimentId` | `PATCH-CORPUS-001` |
| `RunId` | `PATCH-CORPUS-001/RUN-20270101-001-4896021-linux-x64` |
| `EvidenceId` | `PATCH-CORPUS-001-EVIDENCE-20270101-001` |
| Commit | `48960218d82e6c2761d7f34a10912f23543d6ac7` (`4896021`, branch `bench/r1-verticals-corpus`, `dirty: true` because untracked lab/evidence files lived in the branch during execution; `git diff origin/main -- src/` = 0 lines) |
| Timestamp (UTC) | `2027-01-01T10:31:38Z` |
| Host OS / Kernel | `Linux-6.18.65-x86_64-with-glibc2.39` (`x86_64`) |
| Hardware | `Intel(R) Xeon(R) CPU @ 2.00GHz`, 4 logical CPUs, 16,010.6 MiB RAM (15,197.6 MiB avail), 81.61 GiB free disk |
| .NET SDKs / Runtimes | SDKs `10.0.204`, `11.0.101`; Runtimes `8.0.34`, `10.0.8`, `11.0.1` (JIT, Release) |
| Native / Python Tools | Python `3.14.10` (`compression.zstd`, `lzma`), SQLite `3.53.1` (`FTS5: true`), `liblz4.so.1` (`10904`), `Blake3 3.1.0`, `ZstdSharp.Port 0.9.1` (`net10.0`) / inbox `System.IO.Compression.Zstandard` (`net11.0`) |
| `ProfileId` | `fastcdc.gear.chunkshift.v1.64k` (16 KiB min / 64 KiB target / 256 KiB max) |
| `ProfileFingerprint` | `054e6ced561558147f9c35dc66c64142fd4562d21132f0dc51e00544c04200a0` |
| `HashSuiteId` | `chunkshift.blake3-256.v1` |
| Encoder / Apply Policy | Public defaults: `CspEncoderPolicy.Default` (zstd L19, 4 dict chunks, max 8 candidates, 256 KiB radius, H2-W2 workers) and `CspApplier` default boundary re-chunk check ON |
| Wire Baseline Codec | `targetZstdBytes` / `fullZstdBytes` / `fileDiffZstdBytes`: streaming zstd quality 3 |
| Idle RSS Baselines (3-run median) | `net11.0`: `22,896,640 B` (`21.84 MiB`; V2 sub-run median `22,880,256 B` / `21.82 MiB`); `net10.0`: `24,223,744 B` (`23.10 MiB`; V2 sub-run median `24,170,496 B` / `23.05 MiB`) |

### 2.3 Reproduction Commands

```bash
dotnet build tools/verticals-benchmark-lab/ChunkShift.VerticalsLab.csproj -c Release
python3 tools/verticals-benchmark-lab/generators.py --self-test
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals all \
  --output benchmarks/experiments/patch-corpus-001-verticals-20270101.json
```

All metrics in this report preserve the distinction required by `M0-LAB.md` between **chunk reuse (`ReusedBytes / TargetBytes`)**, **unique missing bytes (`UniqueMissingBytes`)**, and **actual physical CSP bytes (`CspBytes`)**.

---

## 3. Executive Summary: Where ChunkShift Wins vs Where It Does Not

| Vertical & Regime | Representative Scenario | Full Raw / zstd | CSP / Hybrid Wire | Reuse % | Savings vs zstd | Verdict |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| **V1 — Uncompressed / Per-Asset Game Archives** | `v1-godot-pck-shifted`, `v1-unityfs-uncompressed`, `v1-unreal-pak-zstd-per-asset` | 34.4–67.8 MB / 32.8–33.1 MB | **946–959 KB** | 94.5–95.7% | **97.1%** (34–35×) | **Strong Win** |
| **V1 — UnityFS LZ4 (Aligned)** | `v1-unityfs-lz4-aligned` | 41.56 MB / 33.66 MB | **995 KB** | **95.6%** | **97.0%** (33.8×) | **Strong Win** (8.5× faster Create than shifted) |
| **V1 — UnityFS LZ4 (Shifted Pitfall)** | `v1-unityfs-lz4-shifted` | 41.56 MB / 33.66 MB | 1.23 MB | **57.3%** | 96.3% (27.3×) | **Packaging Pitfall** (raw reuse collapses; Create slows 8.5×) |
| **V1 — UnityFS LZMA Solid** | `v1-unityfs-lzma-solid` | 29.20 MB / 29.20 MB | **16.78 MB** | **41.7%** | **42.5%** (1.74×) | **Negative Boundary** (17.7× larger CSP; avoid solid streams) |
| **V2 — >2 GiB Large Binary (3.0 GiB)** | `v2-multigb-3g-1pct-shift` (`net11.0`) | 3.000 GiB / — | **21.90 MiB** | **98.85%** | **99.29%** vs raw (140×) | **Strong Win** (`+52.38 MiB` Apply RSS, `1.008×` extra disk) |
| **V3 — SQLite + FTS5 (No VACUUM)** | `v3-sqlite-fts5-1pct` / `10pct` | 60.6–63.3 MB / 21.0–22.5 MB | **505 KB / 3.00 MB** | 53.9% / 15.3% | **97.6% / 86.6%** | **Strong Win** (base-dict zstd recovers partial chunk churn) |
| **V3 — SQLite + FTS5 (`VACUUM`)** | `v3-sqlite-fts5-1pct-vacuum` | 59.78 MB / 18.82 MB | **15.61 MB** | **2.9%** | **17.0%** (1.21×) | **Degradation Boundary** (`VACUUM` bloats 1% patch 31×) |
| **V3 — GGUF / ONNX Metadata or Small Weight Edit** | `v3-gguf-v3-meta-shift`, `v3-onnx-head-2pct` | 67.1 MB / 62.0–67.1 MB | **31 KB – 1.38 MB** | **97.6–99.9%** | **97.9–99.95%** | **Strong Win** (>2,000× on metadata/graph shift) |
| **V3 — GGUF / ONNX Full Re-Quant / Retrain** | `v3-gguf-v3-requant`, `v3-onnx-full-retrain` | 67.1 MB / 62.0–67.1 MB | **62.2–67.2 MB** | **0.0%** | **-0.1% / -0.2%** | **Negative Boundary** (no reuse; ship full compressed target) |
| **V4 — Desktop App (Code-Only)** | `v4-desktop-code-only` | 163.5 MB / 69.7 MB | **712 KB** (vs 850 KB file-diff zstd) | — | **16.2%** vs file-diff zstd | **Neutral Boundary** (file-level SHA-256 diff already saves 98.8%) |
| **V4 — Desktop App (Code + Data)** | `v4-desktop-code-small-data` / `heavy` | 163.5–166.2 MB / 70.0–71.4 MB | **1.53 MB / 7.38 MB** | — | **97.2% / 86.9%** vs file-diff zstd | **Strong Win** (**35.7× / 7.6×** smaller than file-level diff) |

---

## 4. Vertical 1 — Game Containers (`net11.0`)

All 8 container variants pack the **exact same 64.0 MiB logical asset set** (48 assets: 12 BC7-like DDS textures = 24 MiB, 10 mesh buffers = 15 MiB, 6 PCM WAVs = 12 MiB, 6 high-entropy OggS streams = 9 MiB, 6 JSON scene tables = 3 MiB, 8 UTF-8 scripts = 1 MiB) and apply the **exact same canonical 4.08% logical edit** (`~2.63 MiB` delta: 3 edited scripts incl. +4 KiB growth, 15% + 8 KiB level mutation, 1 replaced 2.0 MiB texture, and 1 new 512 KiB DLC texture).

| Scenario | Base B | Target B | Target zstd B | Unique Missing B | CSP B | Reuse % | Savings vs Full | Savings vs zstd | Create ms | Apply ms | Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `v1-godot-pck-shifted` | 67,112,128 | 67,648,800 | 33,032,442 | 3,370,725 | **945,992** | 95.02% | 98.60% | 97.14% | 7,095.7 | 664.4 | PASS |
| `v1-godot-pck-aligned` | 67,174,400 | 67,829,760 | 32,951,493 | 3,655,085 | **946,684** | 94.61% | 98.60% | 97.13% | 8,191.7 | 1,476.4 | PASS |
| `v1-unityfs-uncompressed` | 67,110,974 | 67,647,594 | 33,066,261 | 3,369,519 | **946,367** | 95.02% | 98.60% | 97.14% | 6,674.3 | 705.5 | PASS |
| `v1-unityfs-lz4-shifted` | 41,333,872 | 41,564,988 | 33,664,061 | **16,007,429** | **1,233,218** | **57.29%** | 97.03% | 96.34% | **30,047.9** | 837.0 | PASS |
| `v1-unityfs-lz4-aligned` | 41,327,697 | 41,559,028 | 33,660,032 | **1,814,221** | **994,724** | **95.63%** | 97.61% | 97.04% | **3,541.9** | **436.7** | PASS |
| `v1-unityfs-lzma-solid` *(neg)* | 29,074,559 | 29,204,255 | 29,202,093 | **17,038,090** | **16,781,514** | **41.66%** | **42.54%** | **42.53%** | 26,716.1 | 3,862.7 | PASS |
| `v1-unreal-pak-uncompressed` | 67,309,202 | 67,849,955 | 33,109,796 | 3,751,058 | **948,178** | 94.47% | 98.60% | 97.14% | 8,023.3 | 631.9 | PASS |
| `v1-unreal-pak-zstd-per-asset` | 34,234,002 | 34,422,499 | 32,843,498 | **1,484,465** | **959,203** | **95.69%** | 97.21% | 97.08% | **2,187.6** | 1,068.8 | PASS |

### Key Vertical 1 Observations

1. **Content-defined shift resilience works out of the box on uncompressed and per-asset-compressed containers**: `v1-godot-pck-shifted`, `v1-unityfs-uncompressed`, `v1-unreal-pak-uncompressed`, and `v1-unreal-pak-zstd-per-asset` all achieve **94.5–95.7% raw chunk reuse** and **946–959 KB CSP patches** (**97.1% savings vs full zstd**, ~34.5× smaller) even when mid-archive edits shift downstream offsets.
2. **Per-asset compression is the fastest mode**: `v1-unreal-pak-zstd-per-asset` achieves the highest reuse (`95.69%`), smallest `UniqueMissingBytes` (`1,484,465 B`), fastest Create (`2.19 s`), and half the on-disk archive footprint (`34.4 MB` vs `67.8 MB`).
3. **UnityFS LZ4 128 KiB block-shift pitfall (`lz4-shifted` vs `lz4-aligned`)**: When a contiguous CAB stream grows early in the bundle (`lz4-shifted`), every subsequent 128 KiB LZ4 compression window shifts by the growth delta, collapsing exact chunk reuse from **`95.63%` -> `57.29%`**, inflating `UniqueMissingBytes` **8.8×** (`1.81 MB -> 16.01 MB`), and slowing patch Create **8.5×** (`3.54 s -> 30.05 s`). CSP's base-dictionary zstd rescues much of the wire size (`1.23 MB`), but aligning/separating mutable entries (`lz4-aligned`) eliminates the churn entirely (`995 KB`, `3.54 s` Create, `437 ms` Apply).
4. **Honest negative boundary — solid LZMA (`v1-unityfs-lzma-solid`)**: Single-stream LZMA preserves chunks only *prior* to the first modified byte (`levels/lvl_02.scn`, ~41.7% into the sorted CAB) and invalidates 100% of bytes downstream, inflating the CSP patch to **`16,781,514 B`** (**17.7× larger** than `v1-unityfs-uncompressed`). An edit near byte 0 collapses reuse to ~0%.

Actionable packaging recipes for Godot, Unity, and Unreal/PAK CI pipelines are published in [GAME-ASSET-PACKAGING-GUIDE.md](GAME-ASSET-PACKAGING-GUIDE.md).

---

## 5. Vertical 2 — Multi-Gigabyte File (`3.0 GiB > int.MaxValue`, Isolated Child Processes)

Both scenarios exceed `int.MaxValue` (`2,147,483,647 B`):
- **`v2-multigb-3g-1pct-shift`**: `3,221,225,472 B` (`3.000 GiB`) base -> 31 scattered 1 MiB mutated regions (**10 strictly above `2.0 GiB`**) + a **64 KiB (`65,536 B`) insertion at offset `1.5 GiB` (`1,610,612,736`)** that shifts the entire upper 1.5 GiB across the 2 GiB boundary (`target = 3,221,291,008 B`). Measured in isolated child processes on **both `net11.0` and `net10.0`**.
- **`v2-multigb-3g-5pct`**: `3,221,225,472 B` base -> 154 scattered 1 MiB mutated regions (**46 strictly above `2.0 GiB`**) (`target = 3,221,225,472 B`). Measured in isolated child processes on `net11.0`.

### 5.1 Wire Size, Reuse & Correctness

| Scenario & TFM | Target B (`> 2 GiB`) | Base / Target Chunks | Reused B | Unique Missing B | CSP B (MiB) | Reuse % | Savings vs Full | SHA-256 Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `v2-multigb-3g-1pct-shift` (`net11.0`) | 3,221,291,008 | 38,469 / 38,447 | 3,184,378,890 | 36,912,118 | **22,963,797** (21.90 MiB) | **98.85%** | **99.29%** (140.3×) | PASS |
| `v2-multigb-3g-1pct-shift` (`net10.0`) | 3,221,291,008 | 38,469 / 38,447 | 3,184,378,890 | 36,912,118 | **22,963,797** (21.90 MiB) | **98.85%** | **99.29%** (140.3×) | PASS |
| `v2-multigb-3g-5pct` (`net11.0`) | 3,221,225,472 | 38,469 / 38,513 | 3,042,476,664 | 178,748,808 | **94,704,726** (90.32 MiB) | **94.45%** | **97.06%** (34.0×) | PASS |

### 5.2 Isolated Child-Process Memory (`VmHWM`), Extra Disk & Latency

| Scenario & TFM | Phase | Wall Time (s) | Idle `VmHWM` (MiB) | Peak `VmHWM` (MiB) | `VmHWM - Idle` (MiB) | Peak Extra Disk (B / GiB) | Extra Disk Ratio vs Target | `PendingFile` Observed |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `v2-multigb-3g-1pct-shift` (`net11.0`) | Create | 72.44 (+8.56 CSM+Plan) | 21.82 | 149.51 | **+127.69** | 25,734,353 (0.024 GiB) | 0.008× | — |
| `v2-multigb-3g-1pct-shift` (`net11.0`) | **Apply** | **42.71** (+10.94 SHA) | 21.82 | **74.20** | **+52.38** | 3,245,640,479 (3.023 GiB) | **1.008×** | **true** |
| `v2-multigb-3g-1pct-shift` (`net10.0`) | Create | 83.09 (+8.26 CSM+Plan) | 23.05 | 107.30 | **+84.25** | 25,734,353 (0.024 GiB) | 0.008× | — |
| `v2-multigb-3g-1pct-shift` (`net10.0`) | **Apply** | **59.77** (+11.38 SHA) | 23.05 | **74.28** | **+51.23** | 3,245,640,479 (3.023 GiB) | **1.008×** | **true** |
| `v2-multigb-3g-5pct` (`net11.0`) | Create | 348.49 (+8.22 CSM+Plan) | 21.82 | 167.65 | **+145.83** | 97,477,658 (0.091 GiB) | 0.030× | — |
| `v2-multigb-3g-5pct` (`net11.0`) | **Apply** | **38.03** (+11.17 SHA) | 21.82 | **74.68** | **+52.86** | 3,317,315,872 (3.089 GiB) | **1.030×** | **true** |

*Extra disk accounting*:
- **Create** `peakExtraDiskBytes` measures the isolated `workDir` holding `base.csm + target.csm + patch.csp` (excluding pre-existing `base.bin` & `target.bin`): `25,734,353 B` = `1.39 MB base.csm + 1.39 MB target.csm + 22.96 MB patch.csp`.
- **Apply** `peakExtraDiskBytes` measures the isolated `workDir` holding `base.csm + patch.csp + PendingFile staging / reconstructed output.bin` (excluding pre-existing `base.bin`): `3,245,640,479 B` = `1,385,674 B base.csm + 22,963,797 B patch.csp + 3,221,291,008 B` (exactly **1.00× target** staged via atomic `PendingFile`, never 2×). *(Note: the JSON's `totalApplyExtraDiskBytes` field adds `patch + base.csm` a second time because the harness placed them inside `workDir`; `peakExtraDiskBytes` / `peakWorkDirBytes` is the exact, non-double-counted total.)*

### 5.3 Key >2 GiB Findings & External Context

1. **D17/A2 bounded apply memory holds at 3.0 GiB**: Across all three isolated 3.0 GiB runs, Apply RSS stays at **`+51.23` to `+52.86 MiB` over idle** — strictly below the **64 MiB over-idle allowance** of `PATCH-APPLY-001` despite reconstructing a 3.0 GiB target (`~41×` larger than peak RSS) with full boundary re-chunk verification enabled.
2. **`net11.0` inbox `Zstandard` vs `net10.0` `ZstdSharp.Port 0.9.1`**: Both produce **identical `22,963,797 B` patch sizes**. On `net11.0`, Apply is **1.40× faster** (`42.71 s` vs `59.77 s`) and Create is **1.15× faster** (`72.44 s` vs `83.09 s`) with identical Apply RSS (`+52.38` vs `+51.23 MiB`). `net11.0` Create RSS is `+43.44 MiB` higher (`+127.69` vs `+84.25 MiB`) because .NET 11's inbox `ZstandardCompressionOptions` does not yet expose `DictionaryHashLog=20`/`DictionaryChainLog=20` workspace caps that `net10.0` configures on `ZstdSharp` (while `WindowLog2=20` still bounds the CSP wire frame identically).
3. **Documented external context (Velopack)**: Per `docs/architecture/ECOSYSTEM-EXPANSION-ROADMAP-20261208.md` §12, external documentation (`docs.velopack.io/packaging/deltas`) documents a `2 GiB` ceiling for zstd-based whole-file deltas (and no external competitor benchmark was executed here; external tool documentation is cited strictly as context, not as a ChunkShift qualification claim). Because ChunkShift uses 64-bit offsets, content-defined 64 KiB chunks, and per-chunk bounded dictionary windows (`<= 1 MiB`), `> 2 GiB` single-file patching works natively with bounded ~52 MiB client Apply RSS and 1× atomic staging disk.

---

## 6. Vertical 3 — AI Artifacts & Local Databases (`net11.0`)

All 9 scenarios run at ~60–67 MB scale (~733–861 FastCDC chunks) using real SQLite 3.53.1 + FTS5 databases, spec-accurate GGUF v3 binaries, and real `onnx.proto3` wire-format protobufs.

| Scenario | Base B | Target B | Target zstd B | Unique Missing B | CSP B | Reuse % | Savings vs Full | Savings vs zstd | Create ms | Apply ms | Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `v3-sqlite-fts5-1pct` | 60,633,088 | 60,633,088 | 21,034,902 | 27,940,234 | **504,731** | 53.92% | **99.17%** | **97.60%** | 90,765.5 | 807.1 | PASS |
| `v3-sqlite-fts5-10pct` | 60,633,088 | 63,344,640 | 22,467,350 | 53,656,698 | **3,004,895** | 15.29% | **95.26%** | **86.63%** | 178,163.2 | 1,425.8 | PASS |
| `v3-sqlite-fts5-1pct-vacuum` *(neg)* | 60,633,088 | 59,781,120 | 18,817,026 | 58,030,736 | **15,613,958** | **2.93%** | 73.88% | **17.02%** | 231,635.8 | 5,900.1 | PASS |
| `v3-gguf-v3-meta-shift` | 67,115,648 | 67,116,512 | 67,101,463 | 59,042 | **31,380** | **99.91%** | **99.95%** | **99.95%** | 237.4 | 14,481.1* | PASS |
| `v3-gguf-v3-lora-2pct` | 67,115,648 | 67,115,648 | 67,101,245 | 1,577,331 | **1,375,128** | **97.65%** | **97.95%** | **97.95%** | 2,666.5 | 12,913.2* | PASS |
| `v3-gguf-v3-requant` *(neg)* | 67,115,648 | 67,115,648 | 67,101,221 | 67,115,648 | **67,181,517** | **0.00%** | **-0.10%** | **-0.12%** | 111,713.3 | 645.7 | PASS |
| `v3-onnx-meta-postproc` | 67,095,801 | 67,095,966 | 62,026,713 | 145,358 | **32,199** | **99.78%** | **99.95%** | **99.95%** | 231.9 | 549.9 | PASS |
| `v3-onnx-head-2pct` | 67,095,801 | 67,095,860 | 62,026,472 | 1,617,687 | **1,326,439** | **97.59%** | **98.02%** | **97.86%** | 2,288.0 | 559.2 | PASS |
| `v3-onnx-full-retrain` *(neg)* | 67,095,801 | 67,095,851 | 62,027,486 | 67,095,851 | **62,165,342** | **0.00%** | 7.35% | **-0.22%** | 106,707.7 | 793.2 | PASS |

*\*Apply latency note*: `v3-gguf-v3-meta-shift` (`14.48 s`) and `v3-gguf-v3-lora-2pct` (`12.91 s`) experienced host overlayfs `fsync` writeback stalls during `PendingFile.CommitAsync` (`Flush(flushToDisk: true)`), compared to `550–807 ms` on equivalent 64 MiB applies (`v3-onnx-*`, `v3-gguf-v3-requant`).

### Key Vertical 3 Observations

1. **SQLite + FTS5 demonstrates why CSP encoding-1 (base-dictionary zstd) matters**: Because 4 KiB SQLite pages scatter updates across 64 KiB FastCDC chunks, a 1% SQL transaction leaves only `53.92%` exact chunk reuse (`27.94 MB` unique missing bytes) and a 10% transaction leaves `15.29%` exact chunk reuse (`53.66 MB` unique missing bytes). Yet CSP's base-chunk dictionary zstd compresses those partially modified chunks down to **`504,731 B`** (**120× smaller than raw, 41.7× smaller than zstd**) at 1% and **`3,004,895 B`** (**21.1× smaller than raw, 7.5× smaller than zstd**) at 10%.
2. **Honest degradation boundary — SQLite `VACUUM`**: Running `VACUUM` after the exact same 1% SQL transaction repacks every B-tree and FTS5 page, collapsing reuse to `2.93%` and bloating the patch **30.9×** (`504,731 B -> 15,613,958 B`, only `17.0%` smaller than full zstd) while inflating Create time to `231.6 s`. **Guidance**: checkpoint WAL (`PRAGMA wal_checkpoint(TRUNCATE)`) before shipping SQLite deltas, and avoid `VACUUM` between incremental patch releases (reserve `VACUUM` for major baseline resets).
3. **GGUF v3 & ONNX metadata/graph-shift wins (>2,000×)**: Growing `tokenizer.chat_template` (+512 B) in GGUF v3 or inserting 2 post-processing `NodeProto`s before initializers in ONNX shifts *every downstream weight offset* across 64 MiB — yet FastCDC resynchronizes immediately, emitting **`31,380 B`** (`GGUF`, `99.91%` reuse, **2,139×** smaller) and **`32,199 B`** (`ONNX`, `99.78%` reuse, **2,084×** smaller) in `< 240 ms` Create! Partial fine-tuning (`lora-2pct`, `head-2pct`) tracks the exact weight delta (~`1.33–1.38 MB`, **~98.0% savings**).
4. **Honest negative boundary — full re-quantization / full retraining**: When 100% of weight tensors change (`v3-gguf-v3-requant`, `v3-onnx-full-retrain`), reuse is `0.00%` and CSP adds ~`0.1–0.2%` framing overhead over full zstd while spending `107–112 s` on Create dictionary trials. **Guidance**: check `ChunkPatch.PlanAsync` first (takes `~53–58 ms`); when `ReuseRatio` is near zero on high-entropy model weights, skip delta creation and serve the full artifact directly.

---

## 7. Vertical 4 — Desktop App Folder Control Benchmark (`net11.0`)

Consistent with `PATCH-TREE-001` (which retained per-file CSP v1 and deferred persisted tree manifests) and `ECOSYSTEM-EXPANSION-ROADMAP-20261208.md` §5, Vertical 4 evaluates **host-level orchestration over shipped per-file CSP v1** against two standard desktop update baselines across a `163`-file, `~163.5 MB` Avalonia/.NET-style desktop install directory (`98` real `.NET 11.0.1` runtime DLLs = `26.2 MB`, `app/*` = `2.1 MB`, `assets/*` = `7.3 MB`, `data/catalog.db` = `60.6 MB` SQLite+FTS5, `data/resources.pak` = `67.3 MB` uncompressed `.pak`):

1. **Full Folder**: raw bytes and deterministic PAX `tar` + zstd Q3 (`fullZstdBytes`).
2. **File-Level SHA-256 Diff**: transfer only modified/added files (`tar` + zstd Q3) + zstd JSON tree index (`fileDiffZstdBytes`).
3. **Hybrid File-Level SHA-256 + Per-File CSP v1**: skip unchanged files by SHA-256; emit per-file CSP v1 (with `min(csp, fileZstd)` fallback) for modified files `>= 1 MiB`; ship smaller modified/added files + JSON tree index via zstd Q3 (`hybridCspBytes`). Every single reconstructed file in the target tree is verified bit-for-bit against target SHA-256.

### 7.1 Directory-Level Apples-to-Apples Wire Comparison

| Release Transition | Modified Files (Large / Small) | Full Raw B | Full zstd B | File-Diff Raw B | File-Diff zstd B | Hybrid SHA-256+CSP B | Hybrid vs File-Diff zstd | Hybrid vs Full zstd | Create ms | Apply ms | Tree Verified |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `v4-desktop-code-only` *(neutral)* | 1 / 5 (`MyApp.dll` + 5 small) | 163,521,340 | 69,741,544 | 2,197,421 | **849,566** | **712,079** | **16.18% (1.19×)** | 98.98% (97.9×) | 3,767.8 | 2,455.8 | PASS |
| `v4-desktop-code-small-data` | 3 / 5 (+2% DB + 2% PAK) | 163,521,340 | 69,970,115 | 130,139,707 | **54,817,846** | **1,534,136** | **97.20% (35.73×)** | **97.81% (45.6×)** | 124,457.8 | 2,126.8 | PASS |
| `v4-desktop-code-heavy-data` | 3 / 5 (+10% DB + 10% PAK) | 166,228,796 | 71,366,238 | 132,847,163 | **56,209,790** | **7,376,763** | **86.88% (7.62×)** | **89.66% (9.67×)** | 201,821.1 | 15,269.0 | PASS |

### 7.2 Per-File Breakdown for Large Modified Files (`>= 1 MiB`)

| Transition | File | Target B | Target zstd B | Unique Missing B | CSP B | Reuse % | CSP vs File zstd |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `code-only` | `app/MyApp.dll` | 1,228,800 | 506,649 | 1,228,800 | 249,857 | 0.00% | 2.03× |
| `code-small-data` | `app/MyApp.dll` | 1,228,800 | 506,649 | 1,228,800 | 249,857 | 0.00% | 2.03× |
| `code-small-data` | `data/catalog.db` (2%) | 60,633,088 | 21,083,813 | 36,563,148 | **721,765** | 39.70% | **29.21×** |
| `code-small-data` | `data/resources.pak` (2%) | 67,309,202 | 32,825,134 | 1,436,627 | **100,294** | 97.87% | **327.29×** |
| `code-heavy-data` | `app/MyApp.dll` | 1,228,800 | 506,649 | 1,228,800 | 249,857 | 0.00% | 2.03× |
| `code-heavy-data` | `data/catalog.db` (10%) | 63,340,544 | 22,471,047 | 54,726,978 | **3,001,266** | 13.60% | **7.49×** |
| `code-heavy-data` | `data/resources.pak` (10%) | 67,309,202 | 32,919,670 | 7,552,505 | **3,663,413** | 88.78% | **8.99×** |

*(In all three transitions, `smallAndAddedZstdBytes` = `454,435–454,437 B` and `treeIndexZstdBytes` = `7,785–7,790 B`.)*

### 7.3 Desktop Updater Decision Matrix

| Application Release Profile | Recommended Strategy | Rationale from Measured Data |
| --- | --- | --- |
| **Pure code/config updates** (only small DLLs/JSON/UI assets change; large bundled data files untouched) | **File-level SHA-256 diff + zstd** | Already eliminates **98.78%** of full zstd wire size (`69.74 MB -> 850 KB`). Adding CSP saves only `137 KB` (`1.19×`) at the cost of extra manifest/patch build complexity. |
| **Apps shipping mutable large local data** (SQLite catalogs, offline indexes, resource `.pak`/bundles, embedded AI models `>= 1 MiB`) | **Host-level Hybrid: File-level SHA-256 skip + per-file ChunkShift CSP v1** | File-level diff degrades to ~`21%` savings (`54.8–56.2 MB`) as soon as large files change; per-file CSP v1 recovers **`1.53 MB` (35.7×)** on 2% edits and **`7.38 MB` (7.6×)** on 10% edits with zero tree-manifest format lock-in. |
| **Full major rebase / re-quantized model / post-`VACUUM` reset** | **Direct full zstd download** (gated by `PlanAsync` reuse check) | Avoids paying L19 Create CPU when `ReuseRatio` collapses near 0%. |

---

## 8. Independent Semantic & Conformance Verification

- [x] **100% C# Apply SHA-256 Verification (23/23)**: Every single scenario across V1 (8), V2 (3, incl. `net10.0` + `net11.0`), V3 (9), and V4 (3 full-tree reconstructions) passed `ChunkPatch.ApplyAsync` (default boundary re-chunk check ON) with bit-for-bit `SHA-256` match against target.
- [x] **100% Independent Python `tools/csp-fixtures/decode.py` Verification (14/14)**:
  - **7 Full-Size Structure / CRC-32C / Embedded-TCSM / `FileDigest` / PIDX / BASE Checks** (verifying CSP v1 steps A–E independently without C# code):
    - `v1-godot-pck-shifted` (`67,648,800 B`, 818 chunks, 40 entries, `945,992 B` patch) — **PASS**
    - `v1-unityfs-lz4-aligned` (`41,559,028 B`, 534 chunks, 28 entries, `994,724 B` patch) — **PASS**
    - **`v2-multigb-3g-1pct-shift` (`3,221,291,008 B > int.MaxValue`, 38,447 chunks, 440 entries, `22,963,797 B` patch)** — **PASS** (`57.95 s`)
    - `v3-sqlite-fts5-1pct` (`60,633,088 B`, 764 chunks, 297 entries, `504,731 B` patch) — **PASS**
    - `v3-gguf-v3-meta-shift` (`67,116,512 B`, 841 chunks, 1 entry, `31,380 B` patch) — **PASS**
    - `v3-onnx-meta-postproc` (`67,095,966 B`, 861 chunks, 2 entries, `32,199 B` patch) — **PASS**
    - `v4-desktop-sample:app/MyApp.dll` (`1,228,800 B`, 13 chunks, 13 entries, `249,857 B` patch) — **PASS**
  - **7 Full End-to-End `decode.py --base --base-manifest` Applies** (`verdict == "valid"` + exact `outputSha256` match on 4 MiB conformance mirrors covering every vertical):
    - `mirror-v1-godot-pck-4m`, `mirror-v1-unityfs-lz4-aligned-4m`, `mirror-v2-multigb-4m-shift`, `mirror-v3-sqlite-fts5-4m`, `mirror-v3-gguf-v3-4m`, `mirror-v3-onnx-4m`, `mirror-v4-desktop-pak-4m` — **7/7 `valid`**.
- [x] **Zero `src/`, `PublicAPI`, `ProfileId`/`ProfileFingerprint`, or `HashSuiteId` changes**: `git diff origin/main -- src/` is empty.

---

## 9. Exclusions & Limitations

- **Exclusions**: Zero scenarios or samples were discarded. All 23 runs completed in a single clean pass (`totalElapsedSec = 2,345.41 s` across staged sub-runs merged deterministically into `patch-corpus-001-verticals-20270101.json`).
- **Single-host Linux x64 JIT scope**: Timings and RSS measurements come from one 4-vCPU Linux x64 host (Intel Xeon @ 2.00 GHz, overlayfs). Do not extrapolate wall-clock latencies directly to Windows, ARM64, or NativeAOT without separate platform runs.
- **Host overlayfs `fsync` jitter**: `PendingFile.CommitAsync` flushes to disk before atomic rename; two 64 MiB GGUF applies saw 12.9–14.5 s overlayfs flush latency while other 64 MiB applies finished in 0.44–1.48 s.
- **Synthetic containers**: Although structurally validated against each format's binary specification (`GDPC` v2, `UnityFS` v7 + real `liblz4`/`lzma`, Unreal `.pak` v8, real SQLite 3.53.1 + FTS5, `GGUF` v3, `onnx.proto3`), real-world compression ratios on proprietary commercial games or real LLM checkpoints will vary with asset entropy and engine packing settings.
- **Create-time cost on negative controls**: Shipped `CspEncoderPolicy.Default` runs zstd level 19 with up to 8 dictionary candidates per missing chunk (`H2-W2` workers). When `UniqueMissingBytes` is large (e.g., 5% of 3 GiB = 178.7 MB missing -> `348.5 s`; 100%-changed 64 MiB GGUF/ONNX -> `107–112 s`; SQLite post-`VACUUM` -> `231.6 s`), server-side Create time is substantial; callers should inspect `ChunkPatch.PlanAsync` (~50–190 ms) to gate fallback on low-reuse negative cases.

---

## 10. Disposition & Consequences

```text
EVIDENCE_READY (applied corpus & guidance; zero src/ changes)
```

- **No `src/` / API / format changes required**: Shipped `ChunkShift` + `ChunkShift.Patching` (`origin/main` `4896021`, both `net10.0` and `net11.0`) handles all 4 verticals cleanly, including `> 2 GiB` (`3.0 GiB`) patching within D17/A2 apply memory bounds (`+51–53 MiB` over idle).
- **Published guidance**: Game-asset packaging recommendations are distilled in [GAME-ASSET-PACKAGING-GUIDE.md](GAME-ASSET-PACKAGING-GUIDE.md), and the reproducible standalone lab lives in `tools/verticals-benchmark-lab/` (outside `ChunkShift.slnx`).
- **Follow-up opportunities (informational only, no immediate RFC)**:
  - Host/CLI callers may use `ChunkPatch.PlanAsync` (~50–190 ms) to short-circuit delta creation on low-reuse negative cases (e.g., re-quantized models or solid archives).
  - If .NET 11 exposes zstd hash/chain log options in a future preview/release, revisiting `net11.0` Create workspace RSS (`+127.7 MiB` vs `net10.0`'s `+84.3 MiB`) could bring Create RSS down while retaining `net11.0`'s 1.15–1.40× speed advantage.

---

## 11. References

- #7 (`ChunkShift.Patching` CSP v1);
- [docs/architecture/ECOSYSTEM-EXPANSION-ROADMAP-20261208.md](../architecture/ECOSYSTEM-EXPANSION-ROADMAP-20261208.md) (§5, §12);
- [docs/research/results/PATCH-PREFREEZE-001-EVIDENCE-20260928-001.md](../research/results/PATCH-PREFREEZE-001-EVIDENCE-20260928-001.md);
- [docs/research/results/PATCH-APPLY-001-EVIDENCE-20260929-001.md](../research/results/PATCH-APPLY-001-EVIDENCE-20260929-001.md);
- [docs/research/results/PATCH-TREE-001-FIRST-RELEASE-CLOSEOUT-20261101-001.md](../research/results/PATCH-TREE-001-FIRST-RELEASE-CLOSEOUT-20261101-001.md);
- [docs/benchmarks/GAME-ASSET-PACKAGING-GUIDE.md](GAME-ASSET-PACKAGING-GUIDE.md);
- [benchmarks/experiments/patch-corpus-001-verticals-20270101.json](../../benchmarks/experiments/patch-corpus-001-verticals-20270101.json).
