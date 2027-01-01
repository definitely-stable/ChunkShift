# Game Asset Packaging Guide for ChunkShift Delta Updates

**How to pack Godot, Unity, and Unreal / `.pak` game archives so ChunkShift delivers 95–98% patch savings instead of 5–42%.**

- **Evidence source:** [`PATCH-CORPUS-001-VERTICALS-2027-01.md`](PATCH-CORPUS-001-VERTICALS-2027-01.md) (`RunId: PATCH-CORPUS-001/RUN-20270101-001-4896021-linux-x64`, `EvidenceId: PATCH-CORPUS-001-EVIDENCE-20270101-001`, commit `4896021`)
- **Machine-readable data:** [`benchmarks/experiments/patch-corpus-001-verticals-20270101.json`](../../benchmarks/experiments/patch-corpus-001-verticals-20270101.json)
- **ChunkShift configuration:** `fastcdc.gear.chunkshift.v1.64k` (`16 KiB / 64 KiB / 256 KiB`), `chunkshift.blake3-256.v1`, `CspEncoderPolicy.Default`, `.NET 11.0` (`linux-x64`, 4 vCPU Xeon @ 2.00 GHz)
- **Corpus provenance:** Deterministic, procedurally generated, spec-accurate binary containers (48 realistic mixed-entropy assets totaling 64.0 MiB in Vertical 1; 3,072 unique 1 MiB asset regions totaling 3.0 GiB in Vertical 2) — not commercial upstream game binaries. Every patch was applied via `ChunkPatch.ApplyAsync` and verified bit-for-bit by `SHA-256`, with independent conformance checks via [`tools/csp-fixtures/decode.py`](../../tools/csp-fixtures/decode.py).

---

## 1. Executive Summary: Same 4.08% Game Patch Across 8 Container Layouts

Every row below applies the **exact same logical 4.08% game update** (`3` scripts edited with `+4 KiB` growth in `scr_00`, `1` level mutated `+15%` with `+8 KiB` growth in `lvl_02`, `1` 2.0 MiB DDS texture replaced, and `1` new 512 KiB DLC texture added) to a shared **64.0 MiB (67,108,864 B)** mixed-asset set (DDS/BC7-like textures, vertex/index meshes, PCM WAV audio, pre-compressed OGG streams, JSON scene tables, scripts):

| Container Layout | Target Size | Target (zstd L3) | Unique Missing Bytes | Reuse % | CSP Patch Size | Savings vs Full | Savings vs zstd | Create | Apply | Verdict |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `v1-godot-pck-shifted` (PCK v2, align=32) | 67,648,800 B | 33,032,442 B | 3,370,725 B | **95.02%** | **945,992 B** (0.90 MiB) | **98.60%** | **97.14%** | 7.10 s | 0.66 s | **Recommended** |
| `v1-godot-pck-aligned` (PCK v2, align=64 KiB) | 67,829,760 B | 32,951,493 B | 3,655,085 B | **94.61%** | **946,684 B** (0.90 MiB) | **98.60%** | **97.13%** | 8.19 s | 1.48 s | **Good (no extra win)** |
| `v1-unityfs-uncompressed` (`flags=0x40`) | 67,647,594 B | 33,066,261 B | 3,369,519 B | **95.02%** | **946,367 B** (0.90 MiB) | **98.60%** | **97.14%** | 6.67 s | 0.71 s | **Recommended** |
| `v1-unityfs-lz4-shifted` (`flags=0x42`, unaligned CAB) | 41,564,988 B | 33,664,061 B | **16,007,429 B** | **57.29%** | 1,233,218 B (1.18 MiB) | 97.03% | 96.34% | **30.05 s** | 0.84 s | **Pitfall (8.8× missing, 8.5× slower Create)** |
| `v1-unityfs-lz4-aligned` (`flags=0x42`, 128 KiB aligned) | 41,559,028 B | 33,660,032 B | **1,814,221 B** | **95.63%** | **994,724 B** (0.95 MiB) | **97.61%** | **97.04%** | **3.54 s** | **0.44 s** | **Best Unity Compressed** |
| `v1-unityfs-lzma-solid` (`flags=0x41`, solid LZMA1) | 29,204,255 B | 29,202,093 B | **17,038,090 B** | **41.66%** | **16,781,514 B** (16.00 MiB) | **42.54%** | **42.53%** | 26.72 s | 3.86 s | **Avoid (17.7× larger CSP)** |
| `v1-unreal-pak-uncompressed` (PAK v8, 4 KiB align) | 67,849,955 B | 33,109,796 B | 3,751,058 B | **94.47%** | **948,178 B** (0.90 MiB) | **98.60%** | **97.14%** | 8.02 s | 0.63 s | **Recommended** |
| `v1-unreal-pak-zstd-per-asset` (PAK v8, 64 KiB zstd/asset) | 34,422,499 B | 32,843,498 B | **1,484,465 B** | **95.69%** | **959,203 B** (0.91 MiB) | **97.21%** | **97.08%** | **2.19 s** | 1.07 s | **Best Overall Compressed** |

> **Core takeaway:** How you compress and align your archive matters far more than which engine container you use. Uncompressed archives (`Godot .pck`, `UnityFS Uncompressed`, `Unreal .pak`) and **independently compressed** archives (`UnityFS LZ4` aligned to 128 KiB blocks, `Unreal .pak` per-asset zstd) all deliver **94.5–95.7% chunk reuse** and **~0.90–0.95 MiB patches (97.0–98.6% savings)**. Solid whole-archive compression (`UnityFS LZMA`) inflates the exact same logical patch **17.7×** to **16.00 MiB**.

---

## 2. Why Solid Compression & Pre-Encryption Destroy Deltas

### Solid compression (`UnityFS LZMA`, solid `.7z`, solid `.tar.zst`)
In `v1-unityfs-lzma-solid`, the entire 64.0 MiB CAB stream is fed into one continuous LZMA1 stream (`flags=0x41`). The moment a single byte changes (here `levels/lvl_02.scn`), the compressor's sliding-window dictionary and range-coder state diverge permanently.

- **Measured result:** Chunk reuse dropped to **41.66%**, `UniqueMissingBytes` jumped to **17,038,090 B**, and CSP patch size exploded to **16,781,514 B** (**17.7× larger** than `v1-godot-pck-shifted` and **16.9× larger** than `v1-unityfs-lz4-aligned`).
- **Why it was 41.66% and not 0%:** In alphabetical order, `audio/` and `levels/lvl_00..01` preceded the first modified asset (`levels/lvl_02.scn`), so the untouched prefix before the first edit remained identical while **100% of bytes after the first edit** were invalidated. In real builds where a tiny manifest, build-stamp, or version table sits near byte 0, solid compression collapses reuse to **~0–5%**.
- **Important rule:** CSP v1 already zstd-compresses every missing chunk (and uses nearby base chunks as raw zstd dictionaries). You do **not** need solid archive compression to get small downloads — notice that every recommended layout produced a **0.90–0.95 MiB** patch, **17× smaller** than the solid-LZMA patch even though the solid-LZMA bundle had the smallest full-download size (`29.20 MB`).

### Whole-archive encryption
Encrypting an archive with a per-build key, random IV/nonce, or chained block cipher mode (CBC/CTR/GCM over the whole file) produces high-entropy ciphertext with **~0% chunk reuse** across releases — identical in effect to solid compression or full re-quantization.

- **What to do instead:** Keep the archive unencrypted for patching, transport CSP patches over TLS/HTTPS, verify authenticity with a detached signature over `(base ManifestId, target ManifestId, FileDigest)` (per ChunkShift's trust boundary), or — if local at-rest obfuscation is required — encrypt only individual isolated assets with deterministic per-asset keys/nonces derived from the asset's content hash so untouched assets remain bit-identical.

---

## 3. Engine-by-Engine Packaging Recipes

### 3.1 Godot (`.pck`, PCK Format Version 2)

**Measured comparison (`64.0 MiB` logical assets, `4.08%` logical edit):**
- `v1-godot-pck-shifted` (`alignment=32`, alphabetical): **95.02% reuse**, **945,992 B** CSP (**98.60% vs full**, **97.14% vs zstd**), `7.10 s` Create, `0.66 s` Apply.
- `v1-godot-pck-aligned` (`alignment=65536`, stable-first + appended DLC): **94.61% reuse**, **946,684 B** CSP (**98.60% vs full**, **97.13% vs zstd**), `8.19 s` Create, `1.48 s` Apply.

**Practical recipe:**
1. **Keep Godot's default uncompressed `.pck` export** (disable whole-PCK encryption). Even when growing early scripts/levels shifts every downstream file offset inside the `.pck`, ChunkShift's FastCDC (`fastcdc.gear.chunkshift.v1.64k`) re-synchronizes within one chunk and retains **95.02% reuse** and **98.60% wire savings**.
2. **Do not add artificial 64 KiB zero-padding to uncompressed `.pck` files.** Our measurement shows that 64 KiB zero-padding in `v1-godot-pck-aligned` added `181 KB` of padding overhead and did **not** improve CSP size (`946,684 B` vs `945,992 B`) because FastCDC already absorbs arbitrary byte shifts cleanly.
3. **Avoid turning on Godot PCK whole-directory/file encryption** if you ship binary deltas; sign the release manifest externally instead.

---

### 3.2 Unity (`UnityFS` AssetBundles — Uncompressed vs LZ4 vs LZMA)

**Measured comparison (exact same 4.08% edit across all 4 UnityFS modes):**

| UnityFS Mode | Target Size | Unique Missing Bytes | Reuse % | CSP Size | Create Time | Apply Time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `v1-unityfs-uncompressed` (`None`) | 67.65 MB | 3.37 MB | **95.02%** | **946 KB** | 6.67 s | 0.71 s |
| `v1-unityfs-lz4-shifted` (`ChunkBasedCompression`, contiguous CAB) | 41.56 MB | **16.01 MB** | **57.29%** | 1,233 KB | **30.05 s** | 0.84 s |
| `v1-unityfs-lz4-aligned` (`ChunkBasedCompression`, 128 KiB aligned) | 41.56 MB | **1.81 MB** | **95.63%** | **995 KB** | **3.54 s** | **0.44 s** |
| `v1-unityfs-lzma-solid` (`LZMA` solid) | 29.20 MB | **17.04 MB** | **41.66%** | **16,782 KB** | 26.72 s | 3.86 s |

**Why `lz4-shifted` hurts (even with LZ4 chunk-based compression!):**
Unity's `BuildAssetBundleOptions.ChunkBasedCompression` splits the internal CAB serialized stream into fixed **128 KiB** LZ4 blocks. When an early asset inside a bundle grows by `+4 KiB` or `+8 KiB`, every downstream asset shifts across the 128 KiB block grid. Each shifted 128 KiB block receives different input bytes, so LZ4 emits completely different compressed bytes:
- Raw chunk reuse plunges from **95.63% → 57.29%**.
- `UniqueMissingBytes` balloons **8.8×** (`1.81 MB → 16.01 MB`) — catastrophic if you serve chunks directly from a content-addressed CDN/repository.
- Patch creation slows **8.5×** (`3.54 s → 30.05 s`) because CSP's zstd-dictionary encoder has to re-compress `16.01 MB` of shifted LZ4 chunks (which partially saves CSP wire size down to `1.23 MB`, still `+24%` larger than aligned).

**Practical Unity recipe (keep BOTH LZ4 on-disk savings AND 95.6% delta reuse):**
1. **Never ship `LZMA` AssetBundles** (`BuildAssetBundleOptions.None`) for delta-patched titles — always switch to `BuildAssetBundleOptions.ChunkBasedCompression` (LZ4) or `UncompressedAssetBundle`.
2. **Separate volatile assets from immutable assets into distinct AssetBundles / Addressables groups:**
   - Put scripts, prefabs, scenes, localization tables, and balance configs in small, frequently updated bundles.
   - Put heavy textures, meshes, and audio in stable bundles so editing a scene or script **never** shifts the 128 KiB LZ4 block grid of gigabytes of unchanged textures.
3. **Preserve deterministic asset ordering and 128 KiB block boundaries** inside large LZ4 bundles (or append new DLC into new bundles rather than inserting alphabetically into an existing bundle). Doing so recovers **95.63% chunk reuse**, cuts missing chunk bytes by **8.8×**, speeds up patch creation **8.5×** (`3.54 s`), and keeps Apply at **437 ms** while preserving the full **38.6% on-disk LZ4 footprint reduction** (`67.65 MB → 41.56 MB`).

---

### 3.3 Unreal / Custom `.pak` Archives

**Measured comparison (`64.0 MiB` logical assets, `4.08%` logical edit):**
- `v1-unreal-pak-uncompressed` (4 KiB sector align, shifted offsets): **94.47% reuse**, **948,178 B** CSP (**98.60% vs full**), `8.02 s` Create, `0.63 s` Apply.
- `v1-unreal-pak-zstd-per-asset` (independent per-asset 64 KiB zstd blocks): **95.69% reuse** (highest of all 8 modes!), **1,484,465 B** `UniqueMissingBytes` (lowest of all 8 modes!), **959,203 B** CSP (**97.21% vs full**), **`2.19 s` Create** (fastest of all 8 modes!), `1.07 s` Apply, and **49.3% smaller on disk** (`34.42 MB` vs `67.85 MB`).

**Practical `.pak` recipe:**
1. **Use independent per-asset / per-file block compression** (e.g., Unreal per-file Oodle/zstd/zlib compression with fixed block size per entry) rather than solid archive compression. Because each asset compresses independently, modifying 5 assets leaves the other 43 assets' compressed blocks **100% bit-identical** even when file offsets shift!
2. **Keep deterministic asset sort order and disable whole-`.pak` encryption** (or use per-entry content-keyed encryption only on sensitive assets, never whole-file encryption).
3. **Avoid re-tuning compression level/dictionary parameters between minor patches** — changing a `.pak` compressor's level from e.g. zstd L3 to L9 rewrites every compressed block across the archive, behaving like a full re-encode.

---

## 4. Multi-Gigabyte (`> 2 GiB`) Game Archives

Modern PC and console games regularly ship single `.pak` / `.pck` / `.bundle` archives exceeding **2 GiB (`2,147,483,648 B` / `int.MaxValue`)** — a known ceiling where some 32-bit-bounded zstd-delta pipelines fall back to full downloads (for example, Velopack's documented >2 GiB delta limitation, cited strictly as documented external context in [`PATCH-CORPUS-001-VERTICALS-2027-01.md`](PATCH-CORPUS-001-VERTICALS-2027-01.md)).

ChunkShift was measured in **isolated child processes** on a **3.0 GiB (`3,221,225,472 B`)** multi-region game-style binary blob with mutations explicitly spanning offsets **past `2.0 GiB`** plus a **`64 KiB` mid-file insertion at `1.5 GiB`** (shifting the entire upper `1.5 GiB` past `int.MaxValue`):

| Scenario & Runtime | Target Size (`> 2 GiB`) | CSP Size | Reuse % | Savings vs Full | Create Time / Peak RSS (`+idle`) / Extra Disk | Apply Time / Peak RSS (`+idle`) / Extra Disk (`PendingFile`) |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| `3.0 GiB`, 1% edits + 64 KiB shift (`net11.0`) | 3,221,291,008 B (3.000 GiB) | **21.90 MiB** | **98.85%** | **99.29%** | `72.4 s` / `149.5 MiB` (`+127.7`) / `24.5 MiB` | **`42.7 s`** / **`74.2 MiB` (`+52.4 MiB`)** / `3.023 GiB` (`1.008×`) |
| `3.0 GiB`, 1% edits + 64 KiB shift (`net10.0`) | 3,221,291,008 B (3.000 GiB) | **21.90 MiB** | **98.85%** | **99.29%** | `83.1 s` / `107.3 MiB` (`+84.3`) / `24.5 MiB` | **`59.8 s`** / **`74.3 MiB` (`+51.2 MiB`)** / `3.023 GiB` (`1.008×`) |
| `3.0 GiB`, 5% edits (`net11.0`) | 3,221,225,472 B (3.000 GiB) | **90.32 MiB** | **94.45%** | **97.06%** | `348.5 s` / `167.7 MiB` (`+145.8`) / `93.0 MiB` | **`38.0 s`** / **`74.7 MiB` (`+52.9 MiB`)** / `3.089 GiB` (`1.030×`) |

**What this means for game launchers and patchers:**
- **No 2 GiB wall:** ChunkShift handles 64-bit offsets and content-defined mid-file shifts cleanly past `int.MaxValue` (`140×` smaller download on 1% + 64 KiB shift; `34×` smaller on 5% edits).
- **Bounded client RAM (`< 75 MiB` total, `+51.2` to `+52.9 MiB` over idle):** Even while reconstructing a **3.0 GiB** archive, `ChunkPatch.ApplyAsync` stayed strictly below ChunkShift's `64 MiB`-over-idle apply budget on both `.NET 10` (`ZstdSharp.Port`) and `.NET 11` (inbox `System.IO.Compression.Zstandard`).
- **Predictable client disk headroom (`~1.01×–1.03×` target size):** `ApplyAsync` streams into a single atomic `PendingFile` next to the destination and renames on verification — clients need only **1× target file size + patch size** of free disk space, never 2×–3×.
- **Note on patch-create CPU time:** Default `CspEncoderPolicy.Default` runs zstd level 19 with dictionary search on missing chunks (ideal for CDN bandwidth savings on build servers). Plan CI build budgets accordingly for large 5%+ multi-GB diffs (`348.5 s` on 4 vCPU for 154 MiB changed across 3.0 GiB), while client apply remains fast (`38–43 s` on `.NET 11`, ~75–81 MiB/s).

---

## 5. Pre-Release Game CI Packaging Checklist

| Do (Achieves 94–99% Savings) | Don't (Collapses Savings to 0–42% or Slows CI 8×) |
| --- | --- |
| Use **uncompressed** containers (`Godot .pck`, `UnityFS Uncompressed`, `Unreal .pak`) or **independent per-asset compression** (`Unreal .pak` per-asset zstd/Oodle). | Never use **solid whole-archive compression** (`UnityFS LZMA`, solid `.7z`, solid `.tar.zst`) before generating binary deltas. |
| In Unity `ChunkBasedCompression` (LZ4), **separate volatile scripts/levels from immutable texture/audio bundles** and preserve 128 KiB block alignment (`95.6%` reuse, `3.5 s` Create). | Never pack frequently changing scripts/configs in front of gigabytes of textures inside one contiguous unaligned LZ4 bundle (`57.3%` reuse, `8.5×` slower Create). |
| Keep **compression codec settings constant** across minor patches so untouched assets emit identical compressed blocks. | Never change compression level, block size, or dictionary settings on untouched assets in a hotfix release. |
| Keep archives **unencrypted during patching**; protect transport with HTTPS and integrity/authenticity with detached manifest signatures. | Never apply **whole-archive encryption** with per-build keys/IVs before delta patching (`~0%` reuse). |
| Keep **deterministic asset ordering** and append new DLC/assets into new bundles or at the end of archives. | Never randomize asset table ordering or inject build timestamps at byte 0 of a compressed stream. |
| Plan client disk space for **`1×` largest patched archive + patch size** (atomic `PendingFile` staging). | Don't split archives artificially below 2 GiB just to work around 32-bit patcher ceilings — ChunkShift streams `> 2 GiB` files with `+52 MiB` Apply RSS. |
