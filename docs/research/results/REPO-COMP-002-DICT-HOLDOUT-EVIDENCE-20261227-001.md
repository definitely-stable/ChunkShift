# REPO-COMP-002 (E2) — Dictionary Aging and Version Holdout Evidence

- **EvidenceId**: `REPO-COMP-002/DICT-HOLDOUT-EVIDENCE-20261227-001`
- **ExperimentId**: `REPO-COMP-002`
- **Issue refs**: `#138`, `#144`, `#147`
- **Status**: `EVIDENCE_READY` -> **DEFER** dictionary-backed encoding from Pack v1; **REJECT** implicit/unidentified pack-local dictionaries

## 1. Objective and ZstdSharp Capability

Per `#138` (E2), compressing the training version well is insufficient evidence for dictionary adoption in an immutable deduplicating Repository. This study evaluates dictionary aging across strictly held-out future versions (`vN+1`, `vN+2`, `vN+5`), including dictionary storage/amortization, training CPU/memory, reader open/decode latency, cross-family mismatch, copy-through repack mobility, and GC reachability dependencies.

### Exact `ZstdSharp.Port 0.9.1` Dictionary API Capability Verified

- `ZstdSharp.DictBuilder.TrainFromBuffer(IEnumerable<byte[]> samples, int dictCapacity)` (wraps `ZDICT_trainFromBuffer`)
- `ZstdSharp.DictBuilder.TrainFromBufferFastCover(IEnumerable<byte[]> samples, int level, int dictCapacity)` (wraps `ZDICT_trainFromBuffer_fastCover`)
- `ZstdSharp.Compressor.LoadDictionary(ReadOnlySpan<byte>)`
- `ZstdSharp.Decompressor.LoadDictionary(ReadOnlySpan<byte>)`
- Cross-language verification: Python `3.14` `compression.zstd.ZstdDict(dict_bytes, is_raw=False)` + `ZstdDecompressor(zstd_dict=...)` independently decoded every retained `ZstdSharp`-encoded dictionary frame.

## 2. Protocol and Temporal Holdout Separation

- **Host & Toolchain**: Windows x64 (`i3-12100F`), `.NET 10.0.16` Release, `ZstdSharp.Port 0.9.1`, hardware `sse42-x64` CRC32C, real Core `ChunkScanner` (`fastcdc.gear.chunkshift.v1.64k`).
- **Suites**: Both `BLAKE3` and `SHA-256` evaluated independently (`128` holdout matrix rows total).
- **Corpora**: Four deterministic multi-version families (`code-text`, `managed-binary`, `game-asset-mixed`, `incompressible-ctrl`), versions `v1..v8` (`4 MiB` per version) with localized churn + realistic vocabulary/RVA/schema drift across versions.
- **Training window**: Strictly `v1..v3` (`N = 3`). Explicit bounded sample budget: at most `256` samples and `<= 4 MiB` total sample bytes (`<= 16 KiB` per sample slice). Target dictionary size `112 KiB` (`114,688` B), plus capacity/algorithm sweep at `32 / 64 / 112 KiB` (`TrainFromBuffer` vs `TrainFromBufferFastCover`).
- **Evaluation versions** (post-dedup unique *new* chunks for each release pack, mimicking real Repository incremental ingest):
  - `v3` (**in-sample** reference — explicitly separated, never used as holdout evidence)
  - `v4` (`vN+1`, near-term drift)
  - `v5` (`vN+2`, medium drift)
  - `v8` (`vN+5`, long-term drift)
- **Strategies compared** (per-chunk zstd level 3 + raw fallback, explicit immutable 256-bit `DictionaryId = SHA-256(dictBytes)`):
  1. `NoDict` — per-chunk zstd level 3, no dictionary (baseline).
  2. `PackLocal` — deterministic dictionary trained on bounded sample of the target pack itself (`amortize = 1` pack).
  3. `VersionWindow` — per-family dictionary trained on `v1..v3`, frozen, applied to `v3 / v4 / v5 / v8` (`amortize = 8` packs).
  4. `ContentFamily` — pooled dictionary trained on `v1..v3` across compressible families (`code-text + managed-binary + game-asset-mixed`), frozen, applied across all families (`amortize = 16` packs).

## 3. Dictionary Training Cost (Bounded `<= 4 MiB` Sample Budget, 112 KiB Output)

| Dictionary (`blake3`) | Strategy | Output Bytes | Samples | Sample Bytes | Train Wall (ms) | Train CPU (ms) | Managed Alloc (B) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `vw-code-text` | `VersionWindow` | 114,688 | 126 | 2,064,384 | 452.1 | 468.8 | 4,418,696 |
| `vw-managed-binary` | `VersionWindow` | 114,688 | 124 | 2,031,616 | 412.7 | 390.6 | 4,408,800 |
| `vw-game-asset-mixed` | `VersionWindow` | 114,688 | 82 | 1,343,488 | 295.7 | 328.1 | 4,408,464 |
| `vw-incompressible-ctrl` | `VersionWindow` | 114,688 | 99 | 1,622,016 | 220.2 | 156.2 | 4,408,600 |
| `cf-pooled` | `ContentFamily` | 114,688 | 256 | 4,194,304 | 305.1 | 281.2 | 8,604,184 |

Training stayed strictly bounded (`~4.4–8.6 MiB` managed allocation, `220–452 ms` wall time per dictionary).

## 4. Version-Drift & Holdout Results (`PayGain%` vs Net Physical Gain Including Dictionary Bytes)

- `PayGain%`: payload-only reduction vs `NoDict` (ignores dictionary storage cost).
- `Net1P%`: net physical reduction when charging 100% of the 112 KiB dictionary to the single pack (`(PackPhysical + DictBytes)` vs `NoDict`).
- `NetAm%`: net physical reduction when amortizing dictionary bytes across `1` (`PackLocal`), `8` (`VersionWindow`), or `16` (`ContentFamily`) packs.
- Byte ratios are **identical** for `BLAKE3` and `SHA-256`; timings shown below are `BLAKE3` (5 counterbalanced blocks; `SHA-256` timings summarized in §4.2).

### 4.1 Full Holdout Aging Table (`BLAKE3`)

| Family | Version | Strategy | Raw (B) | PayGain% | Net1P% | NetAm% | Enc MiB/s | Open+Dict (ms) | Rand p95 (µs) | Seq MiB/s | RawFB |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `code-text` | `v3` *(in-sample)* | `NoDict` | 3,175,840 | 0.00 | 0.00 | 0.00 | 291.6 | 0.38 | 434.2 | 413.0 | 0 |
| `code-text` | `v3` *(in-sample)* | `PackLocal` | 3,175,840 | +9.48 | **-42.35** | -42.35 | 233.3 | 0.44 | 364.8 | 462.8 | 0 |
| `code-text` | `v3` *(in-sample)* | `VersionWindow` | 3,175,840 | +7.76 | -44.04 | +1.17 | 165.9 | 0.40 | 269.3 | 760.3 | 0 |
| `code-text` | `v3` *(in-sample)* | `ContentFamily` | 3,175,840 | +6.32 | -45.45 | +2.98 | 177.3 | 0.39 | 223.0 | 547.5 | 0 |
| `code-text` | `v4 (vN+1)` | `PackLocal` | 4,194,304 | +9.72 | **-29.33** | -29.33 | 120.0 | 0.40 | 158.9 | 948.4 | 0 |
| `code-text` | `v4 (vN+1)` | `VersionWindow` | 4,194,304 | **+2.59** | -36.31 | **-2.32** | 214.9 | 0.40 | 164.5 | 904.9 | 0 |
| `code-text` | `v4 (vN+1)` | `ContentFamily` | 4,194,304 | +2.55 | -36.35 | +0.07 | 220.5 | 0.42 | 164.4 | 779.2 | 0 |
| `code-text` | `v5 (vN+2)` | `VersionWindow` | 4,194,304 | **+2.26** | -36.81 | **-2.66** | 229.1 | 0.53 | 176.7 | 546.5 | 0 |
| `code-text` | `v5 (vN+2)` | `ContentFamily` | 4,194,304 | +2.65 | -36.43 | +0.16 | 233.7 | 0.41 | 189.8 | 937.5 | 0 |
| `code-text` | `v8 (vN+5)` | `VersionWindow` | 4,194,304 | **+0.32** | -39.70 | **-4.69** | 282.0 | 0.38 | 216.6 | 1,012.1 | 0 |
| `code-text` | `v8 (vN+5)` | `ContentFamily` | 4,194,304 | +1.37 | -38.66 | **-1.15** | 240.8 | 0.40 | 206.1 | 1,022.8 | 0 |
| `managed-binary` | `v3` *(in-sample)* | `NoDict` | 2,065,717 | 0.00 | 0.00 | 0.00 | 120.1 | 0.76 | 217.1 | 503.9 | 0 |
| `managed-binary` | `v3` *(in-sample)* | `PackLocal` | 2,065,717 | +7.07 | **-4.18** | -4.18 | 89.2 | 0.80 | 204.2 | 512.1 | 0 |
| `managed-binary` | `v3` *(in-sample)* | `VersionWindow` | 2,065,717 | +6.09 | -5.16 | +4.67 | 85.0 | 0.86 | 241.8 | 485.1 | 0 |
| `managed-binary` | `v4 (vN+1)` | `NoDict` | 4,194,304 | 0.00 | 0.00 | 0.00 | 116.8 | 1.45 | 423.0 | 498.7 | 0 |
| `managed-binary` | `v4 (vN+1)` | `PackLocal` | 4,194,304 | +5.37 | **-0.27** | -0.27 | 86.0 | 1.52 | 354.1 | 484.0 | 0 |
| `managed-binary` | `v4 (vN+1)` | `VersionWindow` | 4,194,304 | **+1.83** | -3.80 | +1.13 | 80.8 | 1.51 | 348.0 | 463.9 | 0 |
| `managed-binary` | `v4 (vN+1)` | `ContentFamily` | 4,194,304 | +0.63 | -5.00 | +0.28 | 74.6 | 1.68 | 354.3 | 399.2 | 0 |
| `managed-binary` | `v5 (vN+2)` | `VersionWindow` | 4,194,304 | **+1.53** | -4.01 | +0.83 | 98.8 | 1.46 | 240.4 | 530.4 | 0 |
| `managed-binary` | `v5 (vN+2)` | `ContentFamily` | 4,194,304 | +0.58 | -4.95 | +0.24 | 100.1 | 1.76 | 305.3 | 493.5 | 0 |
| `managed-binary` | `v8 (vN+5)` | `VersionWindow` | 4,177,443 | **+0.75** | -4.81 | **+0.05** | 103.2 | 1.52 | 372.7 | 519.1 | 0 |
| `managed-binary` | `v8 (vN+5)` | `ContentFamily` | 4,177,443 | +0.37 | -5.19 | **+0.02** | 94.8 | 1.53 | 399.9 | 590.1 | 0 |
| `game-asset-mixed` | `v3` *(in-sample)* | `VersionWindow` | 1,847,968 | +3.15 | -5.02 | +2.13 | 91.7 | 1.21 | 297.3 | 614.0 | 3 |
| `game-asset-mixed` | `v4 (vN+1)` | `VersionWindow` | 2,390,409 | +2.54 | -3.75 | +1.75 | 103.7 | 1.64 | 358.5 | 554.8 | 6 |
| `game-asset-mixed` | `v5 (vN+2)` | `VersionWindow` | 2,644,196 | +2.09 | -3.54 | +1.38 | 89.8 | 1.43 | 341.2 | 578.9 | 7 |
| `game-asset-mixed` | `v8 (vN+5)` | `VersionWindow` | 2,412,310 | +1.90 | -4.28 | +1.13 | 110.3 | 1.37 | 290.8 | 677.2 | 8 |
| `game-asset-mixed` | `v4..v8` | `ContentFamily` | 2.39–2.64 MiB | **-0.47 to -0.02** | -6.65 to -5.64 | **-0.86 to -0.37** | 93.5–115.2 | 1.33–1.50 | 256.8–320.2 | 599.6–813.0 | 10–11 |
| `incompressible-ctrl` | `v4 (vN+1)` | `NoDict` | 1,689,534 | 0.00 | 0.00 | 0.00 | 210.2 | 1.12 | 95.6 | 1,422.5 | 24 |
| `incompressible-ctrl` | `v4 (vN+1)` | `PackLocal` | 1,689,534 | +6.26* | **-0.53** | **-0.53** | 127.5 | 1.18 | 97.9 | 1,391.2 | 6 |
| `incompressible-ctrl` | `v4 (vN+1)` | `VersionWindow` | 1,689,534 | +1.25 | -5.53 | +0.40 | 183.6 | 1.18 | 89.5 | 1,435.5 | 17 |
| `incompressible-ctrl` | `v4..v8` | `ContentFamily` | 1.69–2.68 MiB | **0.00** | -6.78 to -4.27 | **-0.42 to -0.27** | 178.5–206.6 | 1.14–2.13 | 85.3–161.0 | 1,321.8–1,574.9 | 21–29 |

*\*Note on `incompressible-ctrl` `PackLocal`*: The apparent `+3.94% to +6.44%` payload-only reduction is pure self-memorization (the 112 KiB dictionary copies literal substrings from the pack's own random bytes). Including the dictionary bytes immediately exposes net physical bloat (`Net1P% = -0.34% to -0.60%`), validating `#138`'s requirement to always include dictionary bytes in net accounting.

### 4.2 `SHA-256` Suite Confirmation

Across `SHA-256`, every byte count and percentage (`PayGain%`, `Net1P%`, `NetAm%`) matched `BLAKE3` identically. On `managed-binary` `v4 (vN+1)`, `NoDict` encoded at `148.7 MiB/s` (`p95 = 356.5 µs`, `seq = 515.6 MiB/s`) vs `VersionWindow` at `93.4 MiB/s` (`-37%` encode throughput, `p95 = 358.4 µs`, `seq = 502.4 MiB/s`); `v8 (vN+5)` `VersionWindow` degraded to `+0.05%` amortized gain (`-4.81%` unamortized) while slowing encode from `144.6` to `82.5 MiB/s`.

## 5. Cross-Family Mismatch and Dictionary Capacity / Algorithm Sensitivity

### 5.1 Cross-Family Mismatch (`code-text` `v1..v3` Dict Applied to Other Families at `v4`)

| Target Family | Payload Gain vs `NoDict` | Raw Fallbacks |
| --- | ---: | ---: |
| `managed-binary` | **-0.02%** | 0 |
| `game-asset-mixed` | **-0.31%** | 11 |
| `incompressible-ctrl` | **0.00%** | 24 |

Applying a mismatched dictionary produces zero or negative compression gain while still incurring `LoadDictionary` setup, dictionary fetch/cache memory, and GC tracking overhead.

### 5.2 Dictionary Capacity & `TrainFromBuffer` vs `TrainFromBufferFastCover` (`blake3`, `v4`)

| Family | Algorithm | Capacity (B) | Train Wall (ms) | PayGain% | Net1P% |
| --- | --- | ---: | ---: | ---: | ---: |
| `code-text` | `TrainFromBuffer` | 32,768 | 94.9 | +6.75% | **-4.49%** |
| `code-text` | `TrainFromBufferFastCover` | 32,768 | 105.4 | +6.75% | **-4.49%** |
| `code-text` | `TrainFromBuffer` | 65,536 | 109.7 | +4.33% | **-17.96%** |
| `code-text` | `TrainFromBuffer` | 114,688 | 86.4 | +2.59% | **-36.31%** |
| `managed-binary` | `TrainFromBuffer` | 32,768 | 142.2 | +0.28% | **-1.33%** |
| `managed-binary` | `TrainFromBuffer` | 65,536 | 141.0 | +0.97% | **-2.25%** |
| `managed-binary` | `TrainFromBuffer` | 114,688 | 142.6 | +1.83% | **-3.80%** |

`TrainFromBuffer` and `TrainFromBufferFastCover` produced byte-identical dictionaries at every capacity (`ZstdSharp.DictBuilder.TrainFromBuffer` delegates to FastCover internally in libzstd 1.5.x). Even at `32 KiB`, single-pack net bytes remained negative on both families.

## 6. Copy-Through Repack Mobility & GC Reachability Proof

Measured on `code-text` `v4` (`60` chunks, `4.0 MiB` logical) with explicit immutable 256-bit `DictionaryId = SHA-256(dictBytes)`:

| Suite | Scenario | Groups Copied | Groups Rewritten | Wall (ms) | Logical GiB/s | GC / Identity Gate |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `blake3` | `same-dict-copy-through` | 60 | 0 | 3.10 | **1.259** | Missing dict: **REJECTED**; Wrong dict: **REJECTED** |
| `blake3` | `cross-dict-forced-rewrite` | 0 | 60 | 16.93 | **0.231** | `5.5×` slower (merging packs with distinct dicts) |
| `blake3` | `drop-dict-to-nodict-rewrite` | 0 | 60 | 10.66 | 0.367 | `3.4×` slower (retiring an aged dictionary) |
| `sha256` | `same-dict-copy-through` | 60 | 0 | 3.04 | **1.286** | Missing dict: **REJECTED**; Wrong dict: **REJECTED** |
| `sha256` | `cross-dict-forced-rewrite` | 0 | 60 | 21.44 | **0.182** | `7.1×` slower |
| `sha256` | `drop-dict-to-nodict-rewrite` | 0 | 60 | 13.75 | 0.284 | `4.5×` slower |

**Operational & GC consequences**:
1. **GC reachability coupling**: A dictionary object referenced by any live physical frame MUST remain reachable until every referencing frame is retired or rewritten; deleting or substituting the dictionary fails closed before any decoded bytes are exposed.
2. **Copy-through fragmentation**: Pack-local dictionaries break copy-through across packs (`0/60` copied, `5.5–7.1×` slower repack). Retiring an aged version-window dictionary likewise forces full decode+re-encode (`3.4–4.5×` slower).
3. **Dictionary fetch & cache**: Every reader opening a dictionary-backed pack must fetch and validate the `112 KiB` dictionary (`+0.04–0.23 ms` open + `112 KiB` extra remote fetch/RAM cache per active dictionary; cache hit ratio `98.3%` within a 60-chunk pack and `99.90%` across 16 packs sharing one dictionary).

## 7. Independent Python 3.14 Verification

`py -3.14 tools/repository-compression-lab/audit_a24d_comp002.py comp002 <out>` independently parsed, verified `DictionaryId = SHA-256(dictBytes)`, verified CRC32C, decompressed via Python 3.14 `compression.zstd.ZstdDict`, and confirmed exact logical SHA-256 on **8/8** retained `CSCLAB03` images (`code-text` + `managed-binary` `v4`, `NoDict` + `VersionWindow`, both `blake3` and `sha256`).

## 8. Root Cause and Verdict (`DEFER` / `REJECT`)

- **Why trained dictionaries underperform here**: ChunkShift's shipping FastCDC profile (`fastcdc.gear.chunkshift.v1.64k`) produces `~64–97 KiB` mean chunks. Zstd's own intra-chunk LZ77 window already captures most intra-file repetition at `64 KiB` scale, leaving only `0.32–2.59%` holdout payload headroom once versions drift (`v4..v8`) — far too small to justify dictionary storage, training CPU (`220–452 ms`), slower encode (`-20% to -45%`), remote dictionary fetch/cache complexity, GC reachability edges, and copy-through repack fragmentation.
- **Dispositions**:
  - **Implicit pack-local dictionaries**: **REJECT** (net negative physical bytes `-0.3% to -42%`, destroys cross-pack copy-through, cannot be identified after frame movement).
  - **Explicit immutable-ID trained dictionaries (`VersionWindow` / `ContentFamily`)**: **DEFER** from Pack v1. Only reopen if future workloads introduce small-chunk profiles (`<= 8 KiB` mean chunk size) or `REPO-COMP-003` demonstrates `>= 10%` net held-out physical savings after charging dictionary bytes, fetch/cache cost, and GC/repack rewrite cost.
