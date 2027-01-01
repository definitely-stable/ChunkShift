# Repository Pack Lab (PROVISIONAL / PRE-FREEZE)

For direct A at scale, see [catalog recovery, multilayer BatchLocate and the billion-key probe](V1-QUALIFICATION.md).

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

## Local repository generations

See [REPO-PUBLISH-001](V1-PUBLICATION.md) for the matched fresh and
repeated append protocol and the [short Linux x64 results](../../docs/research/results/REPO-PUBLISH-001-EVIDENCE-20270101-001.md).
[REPO-PUBLISH-002](V1-SERIES.md) measures the subsequent admission changes
and bounded L0 rotation, including the cost of a final compact. See its
[results](../../docs/research/results/REPO-PUBLISH-002-EVIDENCE-20270101-001.md)
for individual append latency as well as total elapsed time.
[REPO-PUBLISH-003](V1-SORT.md) records the
[deferred sort allocation change](../../docs/research/results/REPO-PUBLISH-003-EVIDENCE-20270101-001.md).
Rerun each trial at its recorded candidate revision. Replay the generation
pins and decisions from the repository root with

```sh
python3.14 -B tools/repository-pack-lab/v1_publication.py \
  docs/research/results/data/REPO-PUBLISH-001-20270101-001/results.json --audit
python3.14 -B tools/repository-pack-lab/v1_series.py \
  docs/research/results/data/REPO-PUBLISH-002-20270101-001/results.json --audit
python3.14 -B tools/repository-pack-lab/v1_series.py \
  docs/research/results/data/REPO-PUBLISH-003-20270101-001/results.json --audit
```

Add `--verify-source` when the measured commit is available locally.

The [#11 protocol](../../docs/architecture/REPOSITORY-GENERATIONS-CANDIDATE.md)
publishes a retained root and direct A projection with one conditional ref
replacement. Use disposable private directories. Run the independent Python
checks and the abrupt process exits on Linux x64 from the repository root.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
python3.14 -B -m unittest discover -s "$lab" -p test_v1_repository_process.py
python3.14 -B "$lab/v1_repository_process.py"
```

Add `--contend` to race six appends, a compaction, a rebuild and a
pinned reader in separate child processes. Each successful write must
remain in the lineage. The reader must still see the initial generation.

Optionally add the two small [scale profiles](V1-SCALE.md) to check the
complete physical map across four generations. Existing profile directories
can be reused when the original input hashes match.

```sh
inputs=$(mktemp -d)
for profile in mixed blake
do
    dotnet "$dll" v1-scale prepare "$profile" "$inputs/$profile"
done
python3.14 -B "$lab/v1_repository_process.py" --packs "$inputs"
```

For a manual run, capture accepted pins from the JSON output with `jq`.
The repository directory must exist. Import only explicit `.pack` and
`.csm` paths. Source packs are verified and sealed through Pack v1.
Normal in-process callers supply already installed pack descriptors.

```sh
store=$(mktemp -d)
first=$(dotnet "$dll" repo-publish "$store" main - 1 none "$inputs/mixed/0.pack" | jq -er .generation)
next=$(dotnet "$dll" repo-publish "$store" main "$first" 2 none "$inputs/blake/0.pack" | jq -er .generation)
merged=$(dotnet "$dll" repo-compact "$store" main "$next" 2 none | jq -er .generation)
dotnet "$dll" repo-rebuild "$store" main "$merged" 2 none
dotnet "$dll" repo-check "$store" main "$first"
dotnet "$dll" repo-check "$store" main -
dotnet "$dll" repo-reconcile "$store" main "$first"
```

A dash means expected absence for publish and current ref for check.
A pin passed to `repo-check` requests an explicit physical scrub and
can identify an orphan. Use `repo-reconcile` to check publication history.
Maintenance requires a parent pin. The attempt count includes the initial
attempt. Use 1 for a strict compare, or 2–64 to allow bounded rebase.

Mutations normally use `none` for the cut argument. The
[process probe](v1_repository_process.py) names the injected exit points
and checks both sides of replacement. Exit 95 terminates the child at
a selected boundary. The `fail-report` injection exercises a lost reply.
Exit 3 means conflict. Exit 4 requires reconciliation of the reported pin
before another write. Exit 1 reports an input, verification or I/O error.
No command authorizes object deletion or infers membership from a listing.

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

### Managed collection

Use the [collection contract](../../docs/architecture/REPOSITORY-COLLECTION-147.md)
and [REPO-GC-001 protocol and commands](../../docs/research/results/REPO-GC-001-EVIDENCE-20270101-001.md)
for external marks, the small overlapping-pack fixture and process cuts.
Use disposable paths only. Neither the mark worker nor the process fixture
is an operator command for an existing repository.
