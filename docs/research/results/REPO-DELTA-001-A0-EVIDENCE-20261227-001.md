# REPO-DELTA-001 — A0 Exact Finite Oracle Evidence (`#151`)

EvidenceId: `REPO-DELTA-001/A0-EVIDENCE-20261227-001`  
Status: **EXACT_FINITE_ORACLE_COMPLETE** (pre-`#144` signal)  
Owning issue: `#151` (informing `#144` Pack v1 freeze)  
Governing roadmap: [REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md](../REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md)  
Lab runner: `tools/repository-pack-lab/DeltaA0OracleRunner.cs`  
Raw JSON data: `tools/repository-pack-lab/results/delta-a0-oracle.json`

## Protocol & Preregistered Thresholds

- **Codec**: `ZstdSharp.Port 0.9.1` raw-content dictionary (`LoadDictionary(baseBytes)` + `TryWrap` / `Unwrap`), enforcing **independently decodable 1-hop base** semantics (every delta references a stored raw base chunk; no multi-hop chains).
- **Exact dedup first**: Identical chunks matching `v1` are removed by `ChunkId` **before** physical encoding evaluation (RFC-0001).
- **Full metadata charge**: Every accepted delta frame is charged **`40 B`** (`32 B BaseChunkId` + `8 B` flags/encoding header) before comparing against `min(raw, zstd-L3, zstd-L9)`.
- **Bounded finite candidate window**: Exhaustively evaluates every base chunk in the prior version (`<= 64` chunks per family).
- **Mandatory integrity**: Every accepted delta frame is decoded back to bytes and verified against exact `ChunkId` under **both** `chunkshift.blake3-256.v1` and `chunkshift.sha256.v1`.
- **Warm decode timing**: `2` warmups + `20` measured full-family decode loops with dictionary load included (avoids first-call JIT skew).
- **Preregistered A0 decision gate**:
  - Material savings: `>= 10.0%` net byte savings over best non-delta (`min(zstd-L3, zstd-L9)` with raw fallback).
  - Decode guard: `<= 2.0x` decode latency vs standalone zstd on families where zstd beats raw.
  - Negative control: `<= 0.5%` delta adoption on incompressible CSPRNG bytes.

## Results

| Family | Control? | Exact Dedup Removed | Eval Targets | Pairs | Raw (B) | Best Non-Delta (B) | Same-Pos Delta Net (B / sav%) | Oracle Net w/ 40 B Meta (B) | Net Savings vs Best Non-Delta | Picked (Raw/Z/D) | Extra Base Fetch Ratio | Warm Decode (Delta vs Zstd) | Verified (B3 / SHA) |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | :---: |
| `versioned-app-bundle` | No | 4 (262 KiB) | 20 | 480 | 1,310,720 | 1,204,887 (L9) | 6,760 (99.44%) | 6,760 | **99.439%** | 0 / 0 / 20 | 1.000x | 195.7 µs vs 1,081.8 µs (**0.181x**) | 20 / 20 |
| `versioned-game-asset` | No | 2 (131 KiB) | 22 | 528 | 1,441,792 | 1,441,792 (raw) | 380,280 (73.62%) | 143,919 | **90.018%** | 0 / 0 / 22 | 1.000x | 173.2 µs vs n/a (raw) | 22 / 22 |
| `versioned-db-vm-image` | No | 4 (262 KiB) | 20 | 480 | 1,310,720 | 1,310,720 (raw) | 165,699 (87.36%) | 165,699 | **87.358%** | 0 / 0 / 20 | 1.000x | 91.6 µs vs n/a (raw) | 20 / 20 |
| `incompressible-control` | Yes | 0 | 16 | 256 | 1,048,576 | 1,048,576 (raw) | 1,048,576 (0.00%) | 1,048,576 | **0.000%** | 16 / 0 / 0 | 0.000x | n/a (raw) | 16 / 16 |

Aggregate across the three real-style families:
- Best non-delta bytes: `3,957,399 B`
- Oracle net bytes (incl. 40 B/frame metadata): `316,378 B`
- **Aggregate net savings: `92.005%`**
- **Max warm decode ratio vs standalone zstd: `0.181x`** (delta decode is faster than standalone zstd on `versioned-app-bundle` because decoding a ~300 B diff against a loaded 64 KiB base dictionary does far less entropy/sequence work than decoding ~60 KiB of compressed stream).
- **Non-same-position gain**: on `versioned-game-asset` (where 4 chunks were permuted relative to v1), full-window search beat same-position on `4/22` chunks, improving net savings from **`73.62%` → `90.02%`**.
- **Negative control**: `0/16` deltas accepted on CSPRNG bytes; all 16 cleanly fell back to raw.

## Disposition & `#144` Pack v1 Guidance

- **A0 Gate Signal**: **`PROCEED_TO_A1_OR_RESERVE_SLOT` — `STOP` is NOT warranted.** Independently decodable 1-hop base deltas offer substantial net headroom over per-chunk zstd on modified multi-version chunks even after full 40 B dependency metadata is charged.
- **Note on prior negative evidence**: This does **not** reopen `PATCH-ENC-005` (REJECT on CSP single-contiguous-dictionary selection, which measured a different representation universe and cost constraint).
- **Explicit `#144` Pack v1 recommendation**:
  1. **Do NOT freeze or enable a delta codec/frame layout in Pack v1.** Every delta frame imposes **`1.0x` extra base-chunk fetch amplification** (potentially cross-pack / extra HTTP Range request) and **GC/repack reachability pinning** (`BaseChunkId` cannot be retired while dependent deltas are live).
  2. **Reserve clean extensibility in Pack v1**: keep `RawLength` separate from `StoredLength`, retain `Encoding` (per-frame codec tag) and `RequiredFeatureBits` (pack-level fail-closed reader gate) so a future accepted `#151` delta codec can be added as a new encoding ID + optional feature bit without breaking Pack v1 decoders.
  3. **Defer `#151` A1–A4** (feature extraction, similarity indexing, remote fetch & GC pinning cost model) to **post-Pack-v1**.

## Limitations & Methodology Notes

- Synthetic deterministic corpora (high within-chunk similarity: 4–10% mutated bytes or 2/16 modified 4 KiB pages). Real-world versioned corpora with heavier churn, binary re-linking, or compressed archives will show smaller headroom; A1 must evaluate real source-locked corpora before any adoption.
- Bounded finite candidate window (`<= 64` chunks), not an unrestricted global optimum.
- Uses `ZstdSharp.Port 0.9.1` raw-content dictionary delta only; specialized executable diff codecs (`bsdiff`/`xdelta`/`zucchini`) are not evaluated.
- Does not measure remote HTTP/S3/R2 latency for extra base-chunk fetches or GC/repack metadata cost; those remain mandatory A4 gates.
- Initial first run exposed an `OriginalIndex` shift bug (same-position comparison skipped deduped indices) and cold JIT skew on the first family; both were fixed (preserving `OriginalIndex`, adding JIT/dictionary warmup, and running `20` warm decode samples) prior to generating the retained `delta-a0-oracle.json` reported above.
