# Repository Pack Lab (PROVISIONAL / PRE-FREEZE)

See [the separate Fixed24 candidate guide](PACK-V1.md) for Pack v1 (#144),
including the Python oracle, independent vectors, differential and process
tests. The two formats use distinct commands, magic values and parsers.

For #145, use the [immutable segment guide](V1-SEGMENTS.md) and
[wire specification](../../docs/architecture/GLOBAL-INDEX-V1-CANDIDATE.md).
The [recovery and scale record](../../docs/research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md),
[repeated-window study](../../docs/research/results/REPO-INDEX-006-EVIDENCE-20261231-002.md)
and [first-read study](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-001.md)
include offline audit commands. The [first-read protocol](V1-FIRST-READ.md)
also covers the optional stable segment target and paired allocation replay.
The [dense and E2 protocol](V1-SECTIONS.md) describes the private
intra-segment comparator and [its results](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-002.md).
The [range protocol](V1-RANGES.md) and [trace replay](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-003.md)
cover bounded adjacent E2 responses and modeled remote request costs.
The [loopback HTTP trial](V1-HTTP.md) exercises checked HTTP/1.1 ranges,
bounded concurrency, cancellation and conditional suffix retries.
See [HTTP results and offline audit](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-004.md)
for response validation, retry budgets and memory costs.
The [matched HTTP session trial](V1-HTTP-SESSION.md) separates connection
reuse from pinned-directory hits at a fixed payload memory budget.
The [session evidence](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-005.md)
includes both K=2 and K=4 and the full four-way comparison.
The [shared link trial](V1-BANDWIDTH.md) compares E2 2×8 and 4×4 MiB
with A on [dense and mixed inputs](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-006.md).
The [lifecycle protocol](V1-LIFECYCLE.md) measures [recovery, broad and localized compaction](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-007.md)
with independent pack and section checks. The [replication trial](V1-REPLICATION.md)
separates [create-only PUTs from complete GETs](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-008.md)
on the resulting snapshots.
Earlier work includes the [four-way BatchLocate comparison](V1-LAYOUTS.md),
[original 1M replay](V1-REPLAY.md) and
[results with offline audit commands](../../docs/research/results/REPO-INDEX-005-EVIDENCE-20261230-006.md).
These experiments use verified Fixed24 packs and preserve direct addressing as the baseline.

> **Historical P0 experiments**
>
> The components listed below target the provisional P0 raw pack format
> (`CSRAWPK0` / `CSRAWFT0` / `CSRAWTR0`, `RawPackWire` / `RawPackReader` in
> `src/ChunkShift.Repository/`). It does **not** freeze Pack v1 wire constants,
> does **not** add public Repository APIs, and must **not** be treated as a
> production format or durability specification.

## Components

- `p0_pack_verifier.py` — Independent stdlib-only Python verifier and decoder
  for the provisional P0 raw pack format (SHA-256 logical `ChunkId` verified
  natively; BLAKE3 verified via optional `blake3` module or explicit C#
  expected-digest manifest cross-check). Supports `verify`, `rebuild`, and
  `verify-export`.
- `test_p0_pack_verifier.py` — Unit tests covering CRC32C vector, section-wide
  corruption, truncation/trailing bytes, hostile counts/lengths before payload
  reads, unsorted/duplicate index entries, repaired-CRC logical digest failure,
  and rebuild negative guards.
- `ChunkShift.Repository.PackLab.csproj` — Non-packable .NET 10 lab runner:
  - `export-cross-lang <outDir>` — Produces real C# P0 packs (SHA-256 & BLAKE3)
    plus `manifest.json` for cross-language Python verification.
  - `pack-size-matrix <outJson> [--total-mib N] [--samples N]` — `REPO-PACK-001`
    pack target sensitivity matrix (`16 / 32 / 64 / 128 MiB`).
  - `directory-encoding <outJson>` — `REPO-PACK-001` fixed vs compact/delta
    monotone-offset FrameDirectory comparison and hostile-input checks.
  - `delta-a0-oracle <outJson>` — `REPO-DELTA-001` A0 bounded exact finite
    1-hop base oracle (`ZstdSharp.Port` raw-content dictionary delta vs raw and
    per-chunk zstd L3/L9, with 40 B dependency metadata charged).
  - `r1b4c-overlap <outJson> [--total-mib N] [--samples N]` — `R1-B4c` serial
    vs bounded 1-build + 1-verify overlap measurement and fault-abort check.

## Reproduction

```powershell
# Python independent verifier tests
python -m unittest discover -s tools/repository-pack-lab -p "test_*.py" -v

# C# lab build and runs
dotnet build tools/repository-pack-lab/ChunkShift.Repository.PackLab.csproj -c Release
dotnet run --project tools/repository-pack-lab/ChunkShift.Repository.PackLab.csproj -c Release --no-build -- export-cross-lang tools/repository-pack-lab/results/cross-lang
python tools/repository-pack-lab/p0_pack_verifier.py verify-export tools/repository-pack-lab/results/cross-lang
```
