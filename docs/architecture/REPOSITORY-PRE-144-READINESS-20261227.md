# Pre-#144 Pack v1 Freeze Readiness Summary

Date: `2026-12-27`  
Status: **READY_FOR_PACK_V1_FREEZE_DECISION (Pack v1 `#144` itself NOT frozen)**  
Refs: `#10`, `#133`, `#138`, `#144`, `#146`, `#151`, RFC-0001 §12, [REPOSITORY-EXECUTION-ROADMAP-20261125.md](REPOSITORY-EXECUTION-ROADMAP-20261125.md), [REPOSITORY-R1C-CLOSEOUT-SYNTHESIS-20261227.md](REPOSITORY-R1C-CLOSEOUT-SYNTHESIS-20261227.md)

This document records the completed pre-`#144` engineering, hardening, and research prerequisites in branch `research/pre-144-pack-readiness`, alongside the exact boundary separating completed prep work from `#144` Pack v1 freeze itself.

For subsequent Fixed24 implementation, independent replay and open
qualification work, see the [2027-01-01 review](REPOSITORY-PACK-QUALIFICATION-10.md).
This historical checklist predates that candidate.

## 1. Completed Pre-#144 Prerequisites (This Track)

| Area | Status | Evidence / Artifact |
| --- | --- | --- |
| `REPO-PACK-001` pack-size matrix (`16 / 32 / 64 / 128 MiB`) | **DONE** | [REPO-PACK-001-PREFREEZE-EVIDENCE-20261227-001.md](../research/results/REPO-PACK-001-PREFREEZE-EVIDENCE-20261227-001.md) — `0.061–0.062%` overhead, `<2%` frame ceiling / `<1%` index ceiling @ `128 MiB`, `0.11–0.42 ms` finalize, `1.75x–2.76x` verify speedup with `sse42-x64` CRC32C, exact sequence/content digest parity across both suites. |
| `REPO-PACK-001` FrameDirectory encoding comparison | **DONE** | Fixed `32 B` vs `PrefixSumCompact24` (`24 B`) vs `Compact16_Ckpt64` (`16.125 B`) vs `VarintDelta_Ckpt64/256` (`9.63/9.49 B`). All hostile-input checks pass. Recommends **`PrefixSumCompact24`** (or `Fixed32` if `>4 GiB` single-frame lengths are needed) over varint complexity. |
| `REPO-DELTA-001` A0 exact finite oracle (`#151`) | **DONE** | [REPO-DELTA-001-A0-EVIDENCE-20261227-001.md](../research/results/REPO-DELTA-001-A0-EVIDENCE-20261227-001.md) — `92.01%` net savings across synthetic multi-version families (40 B metadata charged, `0.181x` warm decode vs standalone zstd, `0%` on incompressible negative control). Recommends **deferring `#151` post-Pack-v1** while preserving `Encoding` + `RequiredFeatureBits` + separate `RawLength`/`StoredLength`. |
| `R1-B4c` bounded build/verify overlap | **DONE (disposition)** | Bounded depth-1 overlap (`max 2` in-flight packs) gave **`1.73x–2.26x` paired speedup** (`20/20` pairs, portable CRC32C verify = `43.8–47.9%` of serial wall time) with clean fault-abort. Disposition: **`ADOPT_AFTER_HOSTED_CONFIRMATION`** (confirm paired with hardware CRC32C; zero wire-format impact, does not block `#144`). |
| Independent Python P0 provisional pack verifier | **DONE** | `tools/repository-pack-lab/p0_pack_verifier.py` (stdlib-only, SHA-256 native + optional `blake3` or external manifest cross-check, `verify` / `rebuild` / `verify-export`). `8/8` unit tests PASS; `verify-export` PASS on 4 real C# packs (`11` locations, `269,977` bytes). Explicitly labeled provisional/pre-freeze. |
| `RawPackReader` mutational fuzz & hostile streams | **DONE** | `tests/ChunkShift.Repository.Tests/Pre144PackHardeningTests.cs` — `500` seeded mutations (confirming all non-`PackId` mutations fail without expected digest and `PackId`-only mutations fail with expected digest), non-seekable/bad-read-count/growing/short-read streams, non-zero start position. |
| Partial/unfinalized pack rejection | **DONE** | `8` partial-write cut points rejected by both `RawPackReader` and `RawPackRebuilder`. |
| `#133` concurrent duplicate convergence & conflict | **DONE** | `8` concurrent writers ingesting identical bytes converge to `1` winner + `7` verified duplicates (both suites); competing corrupt bytes under same claimed key fail without replacing valid winner; zero leaked stage files. |
| Multi-pack / multi-suite destructive rebuild | **DONE** | `6` packs across `BLAKE3` & `SHA-256` with duplicate logical keys (alternates) + unrelated orphan file: full recovery from pack files alone matches exact physical location multiset and verifies every frame readback byte-for-byte. |

## 2. Parallel Pre-#144 Tracks (Owned Outside This Branch)

- **R1-C bounded local durability qualification (`#616` / `#617`)**: `CLOSED` on `origin/main` (authority `NONE` / ACK `UNKNOWN` / production `DEFER`).
- **`#138` (`REPO-COMP-001` A2.4d + `REPO-COMP-002` dict holdout)**: separate branch `research/138-comp-a24d-and-dict-holdout`.
- **`#146` (`REPO-LOC-001` locality / multi-location placement)**: separate branch `research/146-locality-placement`.

## 3. Checklist Remaining Strictly Inside `#144` (Pack v1 Freeze)

When `#138`, `#146`, and this branch land on `main`, the `#144` Pack v1 freeze PR itself owns **only**:

1. **Final wire constants**: lock final Pack v1 header/footer/trailer magics, `FormatVersion = 1`, `RequiredFeatureBits`, `OptionalFeatureBits`, and byte alignment (removing provisional `CSRAW*0` magics).
2. **Integrate `#138` encoding decision**: finalize allowed `Encoding` values (raw + whatever zstd/group/dict rules `#138` adopts) and default hardware CRC32C physical checksum flag.
3. **Integrate `#146` placement contract**: verify Pack v1 wire format does not encode "exactly one physical location forever" as a logical invariant (already satisfied in P0 `RawPackRebuilder`).
4. **Select final FrameDirectory layout**: `PrefixSumCompact24` (`24 B/frame`, recommended) vs `Fixed32` (`32 B/frame`), preserving exact `RawLength` vs `StoredLength` separation for `#138` and future `#151` extensibility.
5. **Pack v1 `PublicAPI` / `Internals` boundary**: decide whether Pack v1 remains internal until `#145` or exposes a minimal public contract, and generate final Pack v1 independent conformance vectors + Python Pack v1 decoder.
6. **Non-goals / explicitly deferred post-`#144`**:
   - `#151` delta coding (reserved via `Encoding` + `RequiredFeatureBits`, off/absent in v1);
   - `#145` / `#139` GlobalIndex / Catalog / verification cache;
   - `#147` GC / generation retirement / copy-through repack;
   - `#148` / `#134` range planning & remote HTTP/S3/R2 distribution;
   - `R1-B4c` coordinator build/verify overlap (hosted confirmation with hardware CRC32C);
   - Production durability authority (`DEFER` pending dirty-fs/power-loss/independent-witness gates).

## 4. Compatibility Confirmation

- Zero changes to `src/ChunkShift/`, `src/ChunkShift.Patching/`, `PublicAPI.Shipped.txt`, `fastcdc.gear.chunkshift.v1.64k`, `HashSuiteId`, `ChunkId`, `ManifestId`, `FileDigest`, CSM v1, or CSP v1.
- Pack v1 (`#144`) is **NOT** frozen by this branch.
- Zero new runtime package dependencies added (`ZstdSharp.Port` is used solely inside the non-packable `tools/repository-pack-lab/` project).
