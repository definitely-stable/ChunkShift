# AGENTS.md

This file is the short normative contract for coding agents working in ChunkShift.

## Authority order

When instructions conflict, use this order:

1. accepted RFCs in `docs/architecture/`;
2. `PLAN.md`;
3. `ROADMAP.md`;
4. the active GitHub issue acceptance criteria;
5. local implementation details.

Read the RFC/spec for the subsystem you change before editing it.

## Repository roles

- This repository is the engineering upstream: RFCs, the benchmark lab, evidence records, Core evolution and the next stages (Patching, Repository).
- The publication repository, [MrFr3di/ChunkShift](https://github.com/MrFr3di/ChunkShift), owns the `ChunkShift` NuGet package, versions, tags, GitHub Releases, the changelog and user-facing documentation. ChunkShift `0.1.0` was published from there.
- Do not publish packages, create release tags or cut releases from this repository. Local `dotnet pack`, package-consumer and NativeAOT runs are engineering validation only.
- `src/ChunkShift/PublicAPI.Shipped.txt`, `src/ChunkShift.Patching/PublicAPI.Shipped.txt` and `PackageValidationBaselineVersion` track the published `0.1.1` surface. Changing a shipped symbol is a breaking change under `docs/RELEASES.md` §8, even though nothing is released from here.
- Code flows one way: engineering → publication. Port a change by re-applying it in a separate PR opened inside the publication repository, written in that repository's own voice.
- Never open a pull request from this repository (or a fork/branch of it) into the publication repository, and never push this repository's branches or history there.
- Publication-repository content (files, commit messages, trailers, PR bodies, issues) must not reference this repository, its issues/PRs, its benchmark/validation records or its URL.

## Architecture boundaries

- `ChunkShift` Core must remain usable without ASP.NET Core, DI, Repository or transport-specific types.
- Do not introduce `IChunker`, `IChunkHasher`, `IRepository` or similar public strategy abstractions without a demonstrated substitution need and an accepted architecture decision.
- Persisted identities remain 256-bit unless an accepted RFC changes that contract.
- CSM/CSP/profile/hash semantics must not change as a side effect of optimization.
- A change to the BLAKE3 implementation or its package version (`Blake3` in `Directory.Packages.props`) is compatibility-sensitive, even as a dependency-only update: before merge it must reproduce every persisted BLAKE3/`ChunkId`/`ManifestId` conformance vector, and swapping the implementation never changes a `HashSuiteId`.
- A change to the zstd implementation or its package version (`ZstdSharp.Port` in `Directory.Packages.props`, or a replacement backend) is compatibility-sensitive in the same way: CSP v1 is frozen, so before merge it must reproduce every committed CSP vector (`tools/csp-fixtures/generate.py --verify` and the C# vector tests) and pass the zstd frame comparison against the independent decoder (`decode.py --compare-frames`). Encoder output may change (patch bytes are not a contract); decoding and every verdict may not.
- Repository truth is immutable content/metadata; rebuildable indexes are not authoritative data.
- Do not add unbounded buffering to a streaming path.

## Change discipline

- Work from a short-lived branch; do not commit directly to `main`.
- Keep a PR to one logical change.
- Do not refactor neighboring areas unless required for the issue.
- Public API, persisted-format, identity/profile/hash and security-boundary changes require explicit issue/RFC coverage.
- Performance claims require project benchmark evidence.
- Do not update golden vectors merely to make an optimized implementation pass; investigate the semantic change.
- Do not add dependencies or public abstractions for hypothetical future use.

## Validation

For normal code changes run, at minimum:

```text
dotnet restore ChunkShift.slnx
dotnet build ChunkShift.slnx -c Release --no-restore
dotnet test ChunkShift.slnx -c Release --no-build --no-restore
```

If the change affects packaging/public API, also run `dotnet pack` and the package-consumer smoke used by CI, heavy validation and release (`tests/ChunkShift.PackageSmoke`, outside `ChunkShift.slnx`):

```text
dotnet pack src/ChunkShift/ChunkShift.csproj -c Release -o artifacts/packages -p:PackageVersion=0.0.0-local.1
dotnet run --project tests/ChunkShift.PackageSmoke -c Release -p:ChunkShiftPackageVersion=0.0.0-local.1 -p:RestoreAdditionalProjectSources=<repo>/artifacts/packages
```

For `ChunkShift.Patching`, pack it with the same version and run its consumer (`tests/ChunkShift.Patching.PackageSmoke`); CI runs it a second time with `-p:ChunkShiftCoreVersion=0.1.1` to use the published Core:

```text
dotnet pack src/ChunkShift.Patching/ChunkShift.Patching.csproj -c Release -o artifacts/packages -p:PackageVersion=0.0.0-local.1
dotnet run --project tests/ChunkShift.Patching.PackageSmoke -c Release -p:ChunkShiftPackageVersion=0.0.0-local.1 -p:RestoreAdditionalProjectSources=<repo>/artifacts/packages
```

Use a new local version for each pack; NuGet caches packages by version.

If it affects NativeAOT, binary formats, deterministic chunking, security parsers or hot paths, run the corresponding milestone-specific validation instead of claiming completion from unit tests alone.

## PR/history rules

Follow `CONTRIBUTING.md` and `docs/RELEASES.md`. Porting to the publication repository follows `CONTRIBUTING.md` § "Porting to the publication repository".

The final PR title/squash commit uses Conventional Commits. Intermediate branch commits may be WIP/fixup commits because normal PRs are squash-merged.
