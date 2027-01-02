# Patch Create R2 Evidence (`PATCH-CREATE-001`): Builder I/O & LOH, `CDict` Gate, and `#220` / `#225` Multi-Base Fan-Out

- **ExperimentId:** `PATCH-CREATE-001`
- **Date:** 2027-01-01
- **Baseline commit:** `b963f62` (`main`)
- **Branch:** `perf/patching-create-io-and-meta-220`
- **Harness:** `tools/create-meta-lab/` (`ChunkShift.CreateMetaLab.csproj`, `run_lab.py`)
- **Machine ledger:** `benchmarks/experiments/patch-create-r2-20270101.json`
- **Runtimes:** .NET `10.0.204` (`ZstdSharp.Port 0.9.1`, `AllowUnsafeBlocks=true`) and .NET `11.0.101` (inbox `System.IO.Compression` Zstandard, zero `unsafe`) on Linux x64, Python `3.14.10` (`tools/csp-fixtures/decode.py`)

## Summary of Verdicts

| Track / Investigation | Disposition | Governing Evidence |
|---|---|---|
| **Part 1 — `CspPatchBuilder` / `CspWriter` / `CspPayloadEncoder` / `CliApp` I/O, Single-Pass Manifest & LOH Pool** | **`ADOPT`** | **-62.9% to -86.8%** steady-state managed allocations, **3.29×–4.00×** fewer base seeks/reads (plus lock-free `RandomAccess.ReadAsync` for read-only `FileStream`s), **2×** fewer `targetManifest` seeks/parses, **-12.6 to -14.0 MiB** isolated `VmHWM` on `net10.0` small/`pak16m` deltas, **100% byte-identical** CSP SHA-256 + `decode.py = valid`, **0 PublicAPI / wire-format changes**. |
| **Part 2 — Batched Loop-Inverted `CDict` Reuse (`CspPayloadEncoder`)** | **`DEFER`** | Passes CSP v1 envelope + `decode.py` and size ratio (`1.00000×–1.00042× <= 1.005×`), but yields only **1.28×–1.48×** wall speedup while pushing `net10.0` `VmHWM` to **94.63 MiB** (+16.4 MiB, leaving 1.37 MiB below D17 `96 MiB`) and spiking `net11.0` `VmHWM` by **+29.2 MiB** (`117.38 -> 146.55 MiB`, no H20C20 cap in inbox `ZstandardDictionary`). Not merged into `src/ChunkShift.Patching`. |
| **Part 3 — `#220` (`PATCH-META-001`) / `#225` (`PATCH-EXEC-001`) 5-Base CI Fan-Out (`v1..v5 -> v6`)** | **`#220`: keep `DEFER`; `#225`: `EVIDENCE_READY`** | Arm 1 (plain-frame reuse): `-6.6%` to `-9.6%` wall (below `>= 30%`). Arm 2 (keyed, BLAKE3-verified trial-frame memoization): **-29.6% to -31.1% wall / -30.7% to -31.3% CPU** on `sqlite16m` and **-44.0% to -44.7% wall / -44.2% to -45.1% CPU** on `pak16m`, **5/5 byte-identical CSP SHA-256 + `decode.py = valid` + 4/4 corrupt/stale/policy negative controls passing**. However, cached trial frames total `13.3%–14.2%` of inputs (exceeding `#220`'s `<= 2%` persisted sidecar bound), confirming this belongs in an ephemeral opt-in CI execution cache (`#225`), not persisted base-side metadata (`#220`). |

---

## Part 1 — Paired Before/After `CspPatchBuilder` / `CspWriter` / `CliApp` Optimizations (`ADOPT`)

### Changes Evaluated
1. **Coalesced contiguous base reads + lock-free `RandomAccess.ReadAsync` (`src/ChunkShift.Patching/Creation/CspPatchBuilder.BaseChunks.cs`, `CspPatchBuilder.Pipeline.cs`)**: Coalesces consecutive contiguous `BaseRecord`s within a candidate into 1 contiguous read instead of up to 4 locked seeks/reads, and uses lock-free `RandomAccess.ReadAsync` when `baseContent` is a seekable read-only `FileStream` (`GetType() == typeof(FileStream) && CanSeek && !CanWrite` + valid `SafeFileHandle`), falling back cleanly to gated `StreamBaseChunkSource` for all other streams.
2. **Single-pass `targetManifest` parse (`src/ChunkShift.Patching/Creation/CspPatchBuilder.cs`)**: Collects target `ChunkInfo` records during Pass 1 (`ReadManifestAsync`) up to a bounded cap (`65,536` records, `<= ~3.6 MiB` under D17), eliminating the redundant Pass 3 `ManifestReader` parse (CRC-32C + `ManifestId` + `FileDigest`) while preserving streaming fallback above the cap.
3. **Lazy & pooled LOH buffers (`src/ChunkShift.Patching/Format/CspWriter.cs`, `CspPatchBuilder.cs`, `CspPayloadEncoder.cs`)**: Lazily grows `CspWriter._blockBuffer` from 0 B (0-entry patches) -> 64 KiB -> up to 1 MiB via `ArrayPool<byte>.Shared` and allocates exact size above 1 MiB up to `4 MiB + 36 B` (avoiding `ArrayPool`'s 8 MiB power-of-two rounding under D17); pools TCSM copy & PIDX batch buffers; makes `EntryBuffers` lazy and `ArrayPool`-backed (`IDisposable`); pools `CspPayloadEncoder` frame/prefix buffers.
4. **CLI random-access hint (`src/ChunkShift.Cli/CliApp.cs`)**: Opens `baseContent` with `FileOptions.RandomAccess` instead of `FileOptions.SequentialScan` in `patch create` and `patch apply`.

### Paired Results (`main` `b963f62` vs Optimized Branch, 3-run median + wrapped-stream I/O audit)

#### `.NET 10.0` (`ZstdSharp.Port 0.9.1`)

| Workload | Wall ms (`main` -> opt) | Steady Alloc MiB (`main` -> opt) | Alloc Δ | Base Seeks (`main` -> opt) | `targetManifest` Seeks | Isolated `VmHWM` MiB (`main` -> opt) | Byte-Identical + `decode.py` |
|---|---:|---:|---:|---:|---:|---:|:---:|
| `zero4m` (4 MiB, 0 entries) | `41.0 -> 9.1` (`4.53×`) | `5.27 -> 1.04` | **-80.3%** | `0 -> 0` | `2 -> 1` | `46.4 -> 45.9` | PASS |
| `small512k` (512 KiB delta) | `444.4 -> 395.4` (`1.12×`) | `9.96 -> 1.32` | **-86.8%** | `46 -> 14` (`3.29×`) | `2 -> 1` | `94.4 -> 80.5` (**-14.0**) | PASS |
| `sqlite16m` (`v5 -> v6`) | `12,124.7 -> 12,540.4` (`0.97×`) | `13.07 -> 4.85` | **-62.9%** | `880 -> 223` (`3.95×`) | `2 -> 1` | `94.5 -> 93.5` (-0.9) | PASS |
| `pak16m` (`v5 -> v6`) | `8,518.9 -> 8,895.6` (`0.96×`) | `11.97 -> 3.18` | **-73.4%** | `768 -> 192` (`4.00×`) | `2 -> 1` | `102.8 -> 90.2` (**-12.6**) | PASS |

#### `.NET 11.0` (inbox `System.IO.Compression` Zstandard)

| Workload | Wall ms (`main` -> opt) | Steady Alloc MiB (`main` -> opt) | Alloc Δ | Base Seeks (`main` -> opt) | `targetManifest` Seeks | Isolated `VmHWM` MiB (`main` -> opt) | Byte-Identical + `decode.py` |
|---|---:|---:|---:|---:|---:|---:|:---:|
| `zero4m` (4 MiB, 0 entries) | `12.6 -> 40.6`* | `5.27 -> 1.03` | **-80.4%** | `0 -> 0` | `2 -> 1` | `46.8 -> 45.5` | PASS |
| `small512k` (512 KiB delta) | `320.3 -> 281.7` (`1.14×`) | `9.97 -> 1.57` | **-84.3%** | `46 -> 14` (`3.29×`) | `2 -> 1` | `127.0 -> 119.2` (-7.8) | PASS |
| `sqlite16m` (`v5 -> v6`) | `12,416.0 -> 12,085.2` (`1.03×`) | `13.08 -> 4.76` | **-63.6%** | `880 -> 223` (`3.95×`) | `2 -> 1` | `132.9 -> 133.7` | PASS |
| `pak16m` (`v5 -> v6`) | `7,326.1 -> 6,908.9` (`1.06×`) | `12.03 -> 3.81` | **-68.3%** | `768 -> 192` (`4.00×`) | `2 -> 1` | `129.9 -> 131.5` | PASS |

*\*Note: `zero4m` runs in ~9–12 ms (pure startup/JIT jitter at 3 repeats; in an earlier uncontended run `net11.0 zero4m` measured `20.3 -> 9.5 ms`). On L19-dominated 16 MiB deltas, wall time stays within ±4% noise because ~90% of CPU is zstd L19 `btultra2`, while managed allocations drop 63%–87%, base seeks drop 3.3×–4.0×, and `net10.0` `pak16m` peak RSS drops below the 96 MiB D17 ceiling (`102.8 -> 90.2 MiB`).*

---

## Part 2 — Empirical `CDict` Loop-Inversion Gate (`DEFER`)

Isolated A/B prototype comparing shipped `RefPrefix`/`SetPrefix` (H2-W2) against batched loop-inverted `CDict` reuse (`batchSize = 16`, unique candidate base runs indexed once per batch via `ZSTD_initStaticCDict`/`ZSTD_CCtx_refCDict` with `H20C20` on `net10.0` and `ZstandardDictionary.Create` on `net11.0`).

| TFM | Workload | Mode | Wall ms | Speedup | CPU ms | Patch Bytes | Size Ratio (`<=1.005×`) | Isolated `VmHWM` MiB | Δ vs Idle MiB | `decode.py` |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|:---:|
| `net10.0` | `sqlite16m` | `shipped` | `15,111.3` | `1.00×` | `30,554.7` | `531,349` | `1.00000×` | `78.20` | `+52.41` | valid |
| `net10.0` | `sqlite16m` | `cdict-default` (W2) | `11,828.2` | `1.28×` | `22,749.3` | `531,570` | `1.00042×` | **`94.63`** | `+68.84` | valid |
| `net10.0` | `sqlite16m` | `cdict-attach` (W2) | `13,004.4` | `1.16×` | `25,195.0` | `531,354` | `1.00001×` | `85.87` | `+60.07` | valid |
| `net10.0` | `sqlite16m` | `cdict-copy` (W2) | `12,526.9` | `1.21×` | `23,431.7` | `531,570` | `1.00042×` | `94.63` | `+68.84` | valid |
| `net10.0` | `sqlite16m` | `cdict-default-w1` | `21,756.6` | `0.69×` | `22,239.5` | `531,570` | `1.00042×` | `74.50` | `+48.70` | valid |
| `net10.0` | `pak16m` | `shipped` | `8,042.8` | `1.00×` | `16,494.5` | `32,924` | `1.00000×` | `75.24` | `+49.44` | valid |
| `net10.0` | `pak16m` | `cdict-default` (W2) | `5,444.2` | `1.48×` | `10,179.6` | `32,924` | `1.00000×` | **`92.86`** | `+67.06` | valid |
| `net10.0` | `pak16m` | `cdict-attach` (W2) | `6,484.0` | `1.24×` | `11,400.1` | `32,924` | `1.00000×` | `83.55` | `+57.76` | valid |
| `net11.0` | `sqlite16m` | `shipped` | `13,936.2` | `1.00×` | `27,496.6` | `531,341` | `1.00000×` | `117.38` | `+92.71` | valid |
| `net11.0` | `sqlite16m` | `cdict-default` (W2) | `10,148.2` | `1.37×` | `19,078.1` | `531,349` | `1.00002×` | **`146.55`** | `+121.89` | valid |
| `net11.0` | `sqlite16m` | `cdict-default-w1` | `18,886.6` | `0.74×` | `19,031.9` | `531,349` | `1.00002×` | `107.43` | `+82.77` | valid |
| `net11.0` | `pak16m` | `shipped` | `7,005.6` | `1.00×` | `14,113.2` | `32,924` | `1.00000×` | `116.58` | `+91.92` | valid |
| `net11.0` | `pak16m` | `cdict-default` (W2) | `4,858.4` | `1.44×` | `8,098.7` | `32,924` | `1.00000×` | `100.31` | `+75.65` | valid |
| `net11.0` | `pak16m` | `cdict-default-w1` | `7,369.0` | `0.95×` | `7,534.4` | `32,924` | `1.00000×` | `75.89` | `+51.22` | valid |

**Decision (`DEFER`):** Prefix indexing is only ~25–35% of L19 `btultra2` CPU (the remaining ~65–75% is optimal parsing of the target chunk itself), capping loop-inverted `CDict` speedup at **1.28×–1.48×**. Meanwhile, holding 2 concurrent `CDict` workspaces alongside 2 `CCtx` workspaces pushes `net10.0` `VmHWM` to **94.63 MiB** (+16.4 MiB, only 1.37 MiB under the 96 MiB D17 ceiling) and spikes `net11.0` `VmHWM` to **146.55 MiB** (+29.2 MiB, because `ZstandardDictionary.Create` does not expose `hashLog`/`chainLog` caps). `CspPayloadEncoder`'s prefix-based (`CDict`-free) encoding path is therefore left unchanged.

---

## Part 3 — `#220` (`PATCH-META-001`) / `#225` (`PATCH-EXEC-001`) 5-Base CI Fan-Out (`v1..v5 -> v6`)

Deterministic 6-version evolution across two independent families:
- **`sqlite16m`**: Real SQLite 3 + FTS5 catalog database (`~19 MiB` per version, `v1..v6`, localized catalog updates + appends + FTS5 index updates).
- **`pak16m`**: 16 MiB structured binary/game-pak archive (`256 × 64 KiB` asset entries, `v1..v6`, hot + per-release asset edits and metadata shifts).

### Fan-Out Comparison (`v1..v5 -> v6`, 5 Patches per Arm)

| TFM | Family | Arm | Total Wall ms | Wall Δ vs Arm 0 | Total CPU ms | CPU Δ vs Arm 0 | Hit Rate (Plain / Dict) | Cache Meta / Total Bytes | `VmHWM` MiB | 5/5 SHA = Arm 0 & `decode.py` |
|---|---|---|---:|---:|---:|---:|---|---:|---:|:---:|
| `net10.0` | `sqlite16m` | `arm0` (5× `CreateAsync`) | `92,897.5` | baseline | `184,964.6` | baseline | — | — | `175.5` | 5/5 valid |
| `net10.0` | `sqlite16m` | `arm1` (plain reuse) | `83,948.8` | `-9.6%` | `166,875.1` | `-9.8%` | `211/288` (`73.3%`) / — | `5.1 KiB` / `1.48 MiB` | `167.6` | 5/5 IDENTICAL |
| `net10.0` | `sqlite16m` | `arm2` (keyed trial memo) | `65,396.3` | **`-29.6%`** | `128,134.6` | **`-30.7%`** | `211/288` / `418/1559` (`26.8%`) | `80.9 KiB` (`2.94%` patches) / `14.63 MiB` (`13.25%` inputs) | `301.9` | 5/5 IDENTICAL |
| `net10.0` | `pak16m` | `arm0` (5× `CreateAsync`) | `79,268.6` | baseline | `156,720.6` | baseline | — | — | `144.7` | 5/5 valid |
| `net10.0` | `pak16m` | `arm1` (plain reuse) | `71,650.2` | `-9.6%` | `141,013.9` | `-10.0%` | `204/283` (`72.1%`) / — | `5.2 KiB` / `2.10 MiB` | `178.3` | 5/5 IDENTICAL |
| `net10.0` | `pak16m` | `arm2` (keyed trial memo) | `44,355.0` | **`-44.0%`** | `87,485.3` | **`-44.2%`** | `204/283` / `769/1827` (`42.1%`) | `75.5 KiB` (`36.11%` patches) / `13.60 MiB` (`14.17%` inputs) | `307.9` | 5/5 IDENTICAL |
| `net11.0` | `sqlite16m` | `arm0` (5× `CreateAsync`) | `86,926.8` | baseline | `171,316.5` | baseline | — | — | `147.5` | 5/5 valid |
| `net11.0` | `sqlite16m` | `arm1` (plain reuse) | `81,232.5` | `-6.6%` | `159,379.2` | `-7.0%` | `211/288` (`73.3%`) / — | `5.1 KiB` / `1.48 MiB` | `176.5` | 5/5 IDENTICAL |
| `net11.0` | `sqlite16m` | `arm2` (keyed trial memo) | `59,910.2` | **`-31.1%`** | `117,675.2` | **`-31.3%`** | `211/288` / `418/1559` (`26.8%`) | `80.9 KiB` (`2.94%` patches) / `14.63 MiB` (`13.25%` inputs) | `296.6` | 5/5 IDENTICAL |
| `net11.0` | `pak16m` | `arm0` (5× `CreateAsync`) | `75,464.0` | baseline | `149,268.6` | baseline | — | — | `139.7` | 5/5 valid |
| `net11.0` | `pak16m` | `arm1` (plain reuse) | `68,550.9` | `-9.2%` | `135,112.9` | `-9.5%` | `204/283` (`72.1%`) / — | `5.2 KiB` / `2.10 MiB` | `165.9` | 5/5 IDENTICAL |
| `net11.0` | `pak16m` | `arm2` (keyed trial memo) | `41,729.3` | **`-44.7%`** | `82,007.3` | **`-45.1%`** | `204/283` / `769/1827` (`42.1%`) | `75.5 KiB` (`36.11%` patches) / `13.60 MiB` (`14.17%` inputs) | `307.1` | 5/5 IDENTICAL |

### Negative Controls (Verified on Both Families × Both TFMs = 16/16 Pass)
Every negative control mutates the populated Arm 2 cache and re-runs `v5 -> v6`, verifying:
1. **`corruptFrame`** (1-bit flip in every cached zstd frame): `0` accepted hits, `262` (`sqlite16m`) / `223` (`pak16m`) digest-rejection fallbacks, byte-identical CSP SHA-256 to Arm 0, `decode.py = valid`.
2. **`corruptDigest`** (tampered entry BLAKE3 digest): `0` accepted hits, `262` / `223` fallbacks, byte-identical CSP SHA-256, `decode.py = valid`.
3. **`staleKey`** (mutated `BaseDictChunkIds` keys): `0` dict hits, `223` / `192` dict misses -> clean recompute, byte-identical CSP SHA-256, `decode.py = valid`.
4. **`policyBackendMismatch`** (altered `PolicyFingerprint` + `BackendVersion`): `0` hits across plain + dict, `262` / `223` misses -> clean recompute, byte-identical CSP SHA-256, `decode.py = valid`.

### Evaluation Against `#220` Reopen Gates
- **`>= 30%` wall/CPU reduction:** **PASS** for Arm 2 on CPU across all 4 cells (`-30.7%` to `-45.1%`) and on wall across 3/4 cells (`-29.6%` to `-44.7%`). Arm 1 (plain-only) fails (`-6.6%` to `-10.0%`).
- **`<= 2%` persisted metadata/cache overhead:** **FAIL** for persisted sidecar framing (`#220`): storing trial zstd frames across all 8 candidates totals `13.6–14.6 MiB` (`13.3%–14.2%` of total inputs, and `5×–67×` the emitted patch bytes), and even key+digest metadata alone is `2.94%–36.11%` of compact patch bytes (though only `0.07%–0.08%` of input bytes).
- **Architectural conclusion:** Keep `#220` (`PATCH-META-001`) archived as **`DEFER`** — no persisted base-side metadata format is warranted. Record `#225` (`PATCH-EXEC-001`) multi-base CI fan-out memoization as **`EVIDENCE_READY`** for a future opt-in, bounded ephemeral CI execution cache (never touching CSP/CSM wire format or skipping base-chunk verification).
