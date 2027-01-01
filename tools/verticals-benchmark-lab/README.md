# Verticals Benchmark Lab (`PATCH-CORPUS-001`)

Standalone engineering benchmark harness exercising the shipped public `ChunkShift` and `ChunkShift.Patching` APIs (zero `src/` edits, zero binary fixtures committed to git) across four applied verticals:

1. **Vertical 1 — Game Containers** (shared 64.0 MiB logical asset set, 48 assets, canonical 4.08% `v1 -> v2` edit across 8 container layouts):
   - Godot PCK v2 (`GDPC` v2): shifted (`alignment=32`) vs 64 KiB aligned / stable-append.
   - Unity `UnityFS` v7: `Uncompressed` (`flags=0x40`), `LZ4` 128 KiB `ChunkBasedCompression` (`liblz4.so.1`, contiguous shifted pitfall vs 128 KiB aligned recovery), and `LZMA` solid single-stream (`flags=0x41`, negative boundary).
   - Unencrypted Unreal-style `.pak` v8 (`FPakInfo` magic `0x5A6F12E1`): uncompressed shifted vs independent per-asset 64 KiB zstd blocks.
2. **Vertical 2 — Multi-Gigabyte File (`> 2 GiB`, default `3.0 GiB = 3,221,225,472 B > int.MaxValue`)**:
   - Fast deterministic streaming C# generator (`< 4 MiB` RAM) producing 3,072 unique 1 MiB asset regions.
   - `1%` scattered edits (explicitly spanning offsets `> 2.0 GiB`) + `64 KiB` mid-file insertion at `1.5 GiB` (measured in isolated child processes on both `net11.0` and `net10.0`), plus `5%` scattered edits on `net11.0`.
   - Captures true `/proc/self/status` `VmHWM` over 3-run median idle baseline, 25 ms-polled peak extra disk space during Create and Apply, and streaming `SHA-256` target verification.
3. **Vertical 3 — AI Artifacts & Local Databases** (64 MiB uniform scale, 9 scenarios):
   - Real SQLite 3 + FTS5 catalog database (`4 KiB` pages, WAL checkpointed, `PRAGMA integrity_check` + FTS5 query verified): `1%` churn, `10%` churn, and `1%` followed by `VACUUM` (honest degradation boundary).
   - Real GGUF v3 model file (`GGUF` v3, KV metadata + `tokenizer.chat_template`, 32-byte aligned `Q4_K`-like tensors): metadata/template shift, `2%` LoRA weight edit, and full re-quantization (negative boundary).
   - Real ONNX protobuf wire-format `ModelProto` / `GraphProto` / `TensorProto` initializers: metadata + appended post-processing nodes shift, `2%` fine-tuned head, and full retraining (negative boundary).
4. **Vertical 4 — Desktop App Folder Control Benchmark** (`~163.5 MB`, `163` files, 3 transitions):
   - Real compiled `.NET` runtime DLLs + app assemblies/configs + UI themes/fonts/icons + ~60 MiB SQLite/FTS5 catalog DB + ~64 MiB uncompressed resource `.pak`.
   - Apples-to-apples wire comparison across `Full (raw & tar.zst)` vs `File-level SHA-256 diff (raw & tar.zst)` vs `Hybrid File-level SHA-256 + per-file CSP v1` on `code-only` (neutral control), `code+small-data`, and `code+heavy-data` transitions.

## Prerequisites

- .NET SDK 10.0 / 11.0 (`net10.0` and `net11.0` runtimes)
- Python 3.14+ (stdlib `sqlite3` with FTS5, `compression.zstd`, `lzma`)
- System `liblz4.so.1` (for UnityFS LZ4 block compression)
- ~10 GiB free temporary disk space under `/tmp` for the 3.0 GiB multi-GB vertical

## Usage

### 1. Build the C# runner (`Release`, 0 warnings)

```bash
dotnet build tools/verticals-benchmark-lab/ChunkShift.VerticalsLab.csproj -c Release
```

### 2. Run the format generator self-test

Validates every generated binary container spec & round-trip decoder (`GDPC`, `UnityFS`, `PAK`, `SQLite+FTS5`, `GGUF v3`, `ONNX`, Desktop folder):

```bash
python3 tools/verticals-benchmark-lab/generators.py --self-test
```

### 3. Run the full 4-vertical suite

Single-command full run (writes compact JSON evidence and cleans `/tmp/chunkshift-r1-work` automatically):

```bash
python3 tools/verticals-benchmark-lab/run_verticals.py \
  --verticals all \
  --output benchmarks/experiments/patch-corpus-001-verticals-20270101.json
```

### 4. Staged execution (for time-bounded shells / CI jobs)

`run_verticals.py` also supports splitting verticals into bounded stages and merging the resulting JSON parts deterministically:

- `--verticals <v1,v2,v3,v4|all|none>`: select verticals to run.
- `--v2-scenario <all|1pct-shift|5pct>`: select which 3.0 GiB Vertical 2 scenario(s) to execute.
- `--reuse-v2-base <path>`: persist/reuse the deterministic 3.0 GiB base file across staged V2 runs.
- `--v3-sub <all|sqlite|gguf|onnx>`: select which Vertical 3 sub-family to execute.
- `--decode-mode <all|structure|mirrors|none>`: control independent `tools/csp-fixtures/decode.py` checks (`structure` runs full-size CRC/TCSM/`FileDigest` checks on kept patches; `mirrors` runs 7 full `decode.py --base --base-manifest` 4 MiB conformance mirrors across all 4 verticals).
- `--merge-parts <part1.json part2.json ...> --output <merged.json>`: merge staged JSON outputs into a single canonical evidence file.
- `--scale-mib <4|8|16|32|64>` and `--v2-size-mib <int>`: scale down for fast smoke checks (defaults: `64` and `3072`).

Example staged workflow:

```bash
mkdir -p /tmp/r1-parts
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals v1 --decode-mode structure --output /tmp/r1-parts/v1.json
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals v2 --v2-scenario 1pct-shift --reuse-v2-base /tmp/r1-base.bin --decode-mode structure --output /tmp/r1-parts/v2a.json
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals v2 --v2-scenario 5pct --reuse-v2-base /tmp/r1-base.bin --decode-mode none --output /tmp/r1-parts/v2b.json
rm -f /tmp/r1-base.bin
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals v3 --v3-sub sqlite --decode-mode structure --output /tmp/r1-parts/v3a.json
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals v3 --v3-sub gguf --decode-mode structure --output /tmp/r1-parts/v3b.json
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals v3 --v3-sub onnx --decode-mode structure --output /tmp/r1-parts/v3c.json
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals v4 --decode-mode structure --output /tmp/r1-parts/v4.json
python3 tools/verticals-benchmark-lab/run_verticals.py --verticals none --decode-mode mirrors --output /tmp/r1-parts/mirrors.json
python3 tools/verticals-benchmark-lab/run_verticals.py --merge-parts /tmp/r1-parts/*.json --output benchmarks/experiments/patch-corpus-001-verticals-20270101.json
rm -rf /tmp/r1-parts
```

## Outputs & Related Docs

- **Machine-readable evidence:** `benchmarks/experiments/patch-corpus-001-verticals-20270101.json`
- **Full R1 benchmark report:** `docs/benchmarks/PATCH-CORPUS-001-VERTICALS-2027-01.md`
- **Game developer packaging guide:** `docs/benchmarks/GAME-ASSET-PACKAGING-GUIDE.md`

## Provenance & Design Notes

- All containers are **deterministic, procedurally generated, spec-accurate binary containers** seeded by fixed 64-bit constants in `generators.py` (no copyrighted or upstream proprietary game/model binaries are committed or downloaded).
- `ChunkShift.VerticalsLab` calls only the shipped public APIs (`ChunkManifest`, `ChunkPatch`) with default profile `fastcdc.gear.chunkshift.v1.64k`, `chunkshift.blake3-256.v1`, and `CspEncoderPolicy.Default`.
- Every reconstructed output is verified bit-for-bit by `SHA-256`, and representative patches across all four verticals are additionally checked by the independent pure-Python decoder `tools/csp-fixtures/decode.py`.
