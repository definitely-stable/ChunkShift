# Issue #138 — Pre-Pack-v1 Repository Compression & Physical-Encoding Decision Record

- **EvidenceId**: `REPO-COMP-138/DECISION-20261227-001`
- **Issue refs**: `#138` (completion), `#144` (Pack v1 freeze input), `#146` (locality/placement), `#147` (repack/GC), `#10`
- **Status**: **PRE-PACK-V1 DECISION RECORD** — specifies the physical-encoding requirements that `#144` Pack v1 must accommodate. **This document does NOT freeze Pack v1 (`#144`)**, does NOT add public APIs, and does NOT alter `ChunkId`, `ManifestId`, `FileDigest`, `HashSuiteId`, `fastcdc.gear.chunkshift.v1.64k`, CSM v1, or CSP v1.

## 1. Evidence Synthesis

This decision synthesizes the complete `#138` empirical program:
1. **Hosted A0–A2.4c (`PRs #534–#545`, Linux x64 / Linux ARM64 / Windows x64)**:
   - A0/A1b/A1c.1: Real `.NET` runtime corpora achieve `~52.7–53.7%` modeled/actual savings with per-chunk zstd (`C1`) and `0%` bloat on incompressible controls with raw fallback.
   - A1e.1b: Per-chunk `C1` achieves zero partial-group rewrite under real version-to-version GC churn, whereas `C2/C3` multi-chunk groups force partial-group decode+re-encode.
   - A2.4a/A2.4b: Bounded reusable scratch arrays eliminate `98.3%` of qualification allocations and `~59.4%` of random-read allocations; stage attribution showed portable CRC32C (`21.5–27.9%`) and zstd decode (`51.6–57.5%`) dominated reads.
   - A2.4c (`febd29f7`, run `46838866961`): Symmetric hardware CRC32C (`sse42-x64` / `arm64-crc`) accelerates both raw (`C0H/C0` p95 `0.36–0.74×`) and compressed (`B2/B1` p95 `0.77–0.81×`).
2. **A2.4d Decoder, Level, and Granularity Matrix** ([`REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md`](REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md)):
   - Per-chunk zstd (`Z1-L3`) vs `C0H`: saves `93.1%` (`code-text`), `50.6%` (`managed-binary`), `60.7%` (`real-dotnet-bins`), `22.2%` (`game-asset-mixed`), `0.0%` bloat (`incompressible-ctrl`), with `1.00×` decode amplification, `0.07–0.77×` fetch amplification, and **100% copy-through repack** (`0.52–0.74 GiB/s`, `6.2–16.6×` faster than decode+re-encode).
   - Level sweep (`L1 / L3 / L6 / L9`): `L6`/`L9` add only `+0.6–2.7 pp` savings at `3–3.5×` slower encode and no meaningful decode reduction; `L3` (default) and `L1` (fast-ingest policy option) dominate the Pareto frontier.
   - Bounded seekable groups (`4 / 16 chunks / 256 KiB / 1 MiB`): add only `+1.0–6.3 pp` extra savings on holdout binaries while inflating random decode amplification to `3.0–15.6×`, random p95 latency to `2.6–49× C0H`, and collapsing copy-through repack under `50–75%` GC liveness (`61–100%` groups forced to rewrite).
3. **REPO-COMP-002 Dictionary Aging & Version Holdout** ([`REPO-COMP-002-DICT-HOLDOUT-EVIDENCE-20261227-001.md`](REPO-COMP-002-DICT-HOLDOUT-EVIDENCE-20261227-001.md)):
   - Trained `v1..v3` (`112 KiB` dict, bounded `<= 4 MiB` sample budget) -> held-out `v4 / v5 / v8`: payload gain decays to `0.32–2.59%` (`code-text`), `0.75–1.83%` (`managed-binary`), `1.90–2.54%` (`game-asset-mixed`). Net physical savings including dictionary bytes are `-4.69% to +1.75%` even when amortized across `8` packs, and `-3.54% to -39.70%` unamortized.
   - `PackLocal` dictionaries are net negative (`-0.27% to -42.35%`) on every tested family/version except a `+0.07–0.08%` rounding blip, and break cross-pack copy-through (`5.5–7.1×` slower repack).

## 2. Explicit Dispositions (`ADOPT / DEFER / REJECT`)

| Mechanism | Disposition | Scope & Rationale |
| --- | --- | --- |
| **Raw frame (`Encoding = Raw`)** | **ADOPT** | Mandatory Pack v1 baseline encoding (`StoredLength == RawLength`). Zero codec cost, strongest random latency (`83–204 µs` BLAKE3 / `113–275 µs` SHA-256), mandatory fallback target for incompressible or small-gain chunks. |
| **Per-chunk zstd frame (`Encoding = ZstdSingleChunk`)** | **ADOPT** | Mandatory Pack v1 compressed encoding: one independent dictionary-free RFC 8878 zstd frame per logical chunk, with per-chunk raw-fallback guard (recommended runtime policy: zstd level 3 default / level 1 fast option; store compressed only when net savings `>= 5%` / `500 bps`, kept as runtime policy outside format identity). Preserves `1.00×` decode amp, `0.07–0.77×` fetch amp, corruption isolation, and `100%` copy-through repack. |
| **Hardware-accelerated CRC32C physical checksum** | **ADOPT** *(format: Castagnoli CRC32C over exact stored frame bytes; runtime: explicit opt-in / hardware backend)* | Same Castagnoli polynomial (`0x82F63B78` reflected) and wire bytes across portable and hardware (`sse42-x64` / `arm64-crc`) backends. Reduces `StoredCRC` read share from `~27.6%` to `0.6–2.9%` on BLAKE3 and accelerates `RawPackReader` verify `1.75–2.76×`. Physical CRC validates accidental corruption & copy-through mobility; it **never** replaces logical `ChunkId` verification. Production default promotion remains gated on hosted multi-platform CI confirmation. |
| **Copy-through repack (`encoded-frame mobility`)** | **ADOPT** | Live frames (`Raw` or `ZstdSingleChunk`) MUST be copyable byte-for-byte into replacement packs after verifying physical CRC32C / immutable pack trust, emitting updated frame/index metadata without `decode -> recompress`. Measured `6.2–16.6×` faster than decode+re-encode at every liveness ratio (`50–100%`). |
| **Bounded seekable chunk groups (`4/16 chunks`, `256 KiB / 1 MiB`)** | **DEFER** | Not included in Pack v1. `+1.0–6.3 pp` extra savings does not justify `3–15.6×` random decode amp, `2.6–49×` p95 latency regression, `1.5–2.7 MiB` reader scratch growth, or collapse of copy-through repack under partial GC liveness. Pack v1 `Encoding` enum and `RequiredFeatureBits` leave future room for a vNext grouped encoding only if a future archive-cold tier justifies it. |
| **Explicit immutable-ID trained dictionaries (`VersionWindow` / `ContentFamily`)** | **DEFER** | Not included in Pack v1. On `64 KiB` FastCDC chunks, held-out aging (`v4..v8`) yields `< 2%` amortized net gain (often negative) while adding training CPU, remote dict fetch/cache state, GC dictionary-reachability coupling, and repack rewrite penalties. Reopen only under a future small-chunk (`<= 8 KiB`) profile or `REPO-COMP-003` proving `>= 10%` net held-out savings after all costs. |
| **Implicit pack-local dictionaries** | **REJECT** | Permanently rejected: net negative physical bytes (`-0.27% to -42.35%`), breaks cross-pack copy-through (`5.5–7.1×` slower repack), and violates `#138` rule against dictionaries that cannot be unambiguously identified after moving a frame. |
| **Higher zstd levels (`L6 / L9`) as default** | **REJECT** *(as default; encoder-only policy allowed)* | `3.0–3.5×` slower ingest for `+0.6–2.7 pp` savings. Because zstd compression level is an encoder-only choice invisible to the Pack v1 decoder contract (within bounded `windowLogMax`), callers or cold-archival policies may still choose any valid level without changing Pack v1 wire format. |

## 3. Exact Physical-Encoding Requirements for `#144` Pack v1 (Pre-Freeze Checklist)

Without freezing Pack v1 byte offsets or magic numbers here, `#144` Pack v1 **MUST** accommodate the following physical-encoding invariants:

1. **Logical/Physical separation**:
   - `ChunkObjectKey = HashSuiteId + ChunkId` is computed strictly over the **uncompressed logical chunk bytes**. Physical encoding (`Raw` vs `ZstdSingleChunk`), compression level, `StoredLength`, and `PhysicalCrc32C` are never part of `ChunkObjectKey`, `ManifestId`, or `FileDigest`.
2. **Per-frame physical metadata**:
   - Every Pack v1 `FrameDirectory` entry MUST record independently:
     - `PhysicalOffset` (monotone byte offset in pack payload)
     - `StoredLength` (exact physical bytes on disk)
     - `RawLength` (exact uncompressed logical chunk bytes, bounded by profile/pack policy ceiling)
     - `Encoding` (extensible numeric enum: `0 = Raw`, `1 = ZstdSingleChunk`; unknown values MUST fail closed on read)
     - `PhysicalCrc32C` (Castagnoli CRC32C over the exact `StoredLength` bytes on disk)
   - Pack header/footer MUST include an extensible `RequiredFeatureBits` (or flags/version) field so future deferred encodings (e.g., grouped frames, immutable-ID dictionaries, or `#151` 1-hop deltas) can be introduced in a future version with fail-closed rejection by older readers, **without** burdening Pack v1 entries with unused dictionary-ID bytes today.
3. **Mandatory decode & verification order (fail-closed)**:
   ```text
   read exact StoredLength bytes
     -> verify PhysicalCrc32C(stored bytes)
     -> if Encoding == ZstdSingleChunk:
          validate RFC 8878 envelope (dictionary-free, windowLog <= bounded cap, contentSize == RawLength)
          decompress into bounded scratch/output (exact length == RawLength)
     -> verify ChunkId(decoded raw bytes, Pack.HashSuiteId) == expected ChunkId
     -> expose bytes
   ```
   Successful decompression alone NEVER authorizes trusting bytes.
4. **Bounded memory & decoder ceilings**:
   - Pack v1 readers MUST cap zstd `windowLogMax` (e.g., `<= 20` / `1 MiB` for standard `<= 256 KiB` chunks; explicitly bounded for dedicated oversized frames) and reuse bounded payload scratch buffers rather than allocating per frame during full verification.
5. **Copy-through repack contract (`#147`)**:
   - A `Raw` or `ZstdSingleChunk` frame is self-contained (zero external dictionary or cross-chunk dependency). Repack MAY copy the exact `StoredLength` bytes directly from a verified/CRC-checked source pack to a destination pack while preserving `RawLength`, `StoredLength`, `Encoding`, and `PhysicalCrc32C`, updating only `PhysicalOffset`, `PackIndex`, and the destination `PackDigest`.
6. **Raw-fallback policy stays outside persisted format**:
   - Whether a writer stores a chunk as `Raw` vs `ZstdSingleChunk` (compression level `1/3/...`, minimum net savings threshold such as `5%`) is runtime/repository policy, not a wire invariant. Readers MUST accept any valid `Raw` or `ZstdSingleChunk` frame regardless of ratio (subject to `StoredLength == RawLength` for `Raw` and declared length/CRC/ChunkId checks).

## 4. Interaction Notes for Downstream Issues

- **`#146` (Locality & Multi-Location Placement)**: Because Pack v1 frames are independently decodable (`decode_amp = 1.00×`, `fetch_bytes = StoredLength`, zero dictionary side-fetch), the reconstruction planner's pack scoring uses `StoredLength` directly without group-level decode-amplification penalties.
- **`#144` (Pack v1 Freeze)**: Only `Raw (0)` and `ZstdSingleChunk (1)` encodings need to be frozen in Pack v1, keeping `FrameDirectory` compact (no per-frame `GroupId` or `DictionaryId` overhead) while reserving `Encoding` values + `RequiredFeatureBits` for future evolution.
- **`#147` (GC & Repack)**: Copy-through repack requires zero dictionary-reachability tracking in Repository v1 and achieves `100%` copy-through mobility regardless of pack liveness fraction.

## 5. Remaining Open Gates Before Production Default Promotion

1. **Hosted multi-platform confirmation**: Re-run A2.4d / `Z1-L3` vs `C0H` with hardware CRC32C on GitHub-hosted Linux x64, Linux ARM64, and Windows x64 runners to confirm cross-architecture decode/read latency ratios (noting A2.4c's ARM64 `BLAKE3` vs `SHA-256` divergence).
2. **Pack v1 wire freeze (`#144`)**: Integrate these physical-encoding requirements with `#146` (`REPO-LOC-001`) and `REPO-PACK-001` before locking Pack v1 bytes and public APIs.
