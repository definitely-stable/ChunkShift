# ChunkShift

This is the **engineering repository** of ChunkShift, a .NET project for **content-aware binary chunking, manifests and binary updates**. Architecture RFCs, the benchmark lab, evidence records and the development of the next stages happen here.

The product lives in the publication repository, **[MrFr3di/ChunkShift](https://github.com/MrFr3di/ChunkShift)**: the `ChunkShift` NuGet package, releases, tags, the changelog and user-facing documentation. Questions, bug reports and security reports about the published package belong there.

> **Project status:** [ChunkShift](https://www.nuget.org/packages/ChunkShift/0.1.1) (Core) and [ChunkShift.Patching](https://www.nuget.org/packages/ChunkShift.Patching/0.1.1) `0.1.1` were published from the publication repository on 2026-11-23. Core first shipped on 2026-09-27 with deterministic chunking, BLAKE3-256/SHA-256, the bounded raw scanner and CSM v1 create/read/verify. The shipped `0.1.1` API surface is the compatibility baseline here; this engineering `main` can also contain unreleased changes. CLI remains unpublished, and Repository is under development. See [ROADMAP.md](ROADMAP.md#current-state).

## Target usage layers

```text
ChunkShift                                   0.1.1 published from the publication repository
  standalone embedded/local SDK
  deterministic chunking + raw chunk stream
  CSM create/read/verify

ChunkShift.Patching                          0.1.1 published from the publication repository
  compare/diff + reuse analysis
  create/apply exact CSP binary updates

ChunkShift.Cli                               manifest/patch commands; engineering tool, not published
  engineering and end-user workflows

Future / preview:
  ChunkShift.Repository
  ChunkShift.Repository.S3
  ChunkShift.AspNetCore (only if integration evidence justifies a package)
```

The core package is intended to be useful by itself in desktop applications, launchers, build tools, services and ASP.NET Core hosts. It must not require Dependency Injection, ASP.NET Core, Patching or Repository.

## Quickstart (published Core 0.1.1)

Install the published package into your application project:

```text
dotnet add package ChunkShift --version 0.1.1
```

Scan a stream into content chunks. The handler runs once per chunk, in order; `content` is borrowed and valid only until the returned `ValueTask` completes:

```csharp
using ChunkShift;

await using FileStream source = File.OpenRead("build.bin");

await ChunkScanner.ScanAsync(source, (chunk, content, cancellationToken) =>
{
    Console.WriteLine($"{chunk.Offset} {chunk.Length} {chunk.Id}");
    return ValueTask.CompletedTask;
});
```

Create a binary CSM manifest and verify content against it later:

```csharp
// The manifest is written while the content is read, so write it to a
// temporary file and move it into place only after CreateAsync succeeds.
await using (FileStream content = File.OpenRead("build.bin"))
await using (FileStream manifest = new("build.csm.tmp", FileMode.CreateNew))
{
    ManifestInfo info = await ChunkManifest.CreateAsync(content, manifest);
    Console.WriteLine($"{info.ManifestId}: {info.ChunkCount} chunks");
}

File.Move("build.csm.tmp", "build.csm");

await using (FileStream content = File.OpenRead("build.bin"))
await using (FileStream manifest = File.OpenRead("build.csm"))
{
    ManifestVerificationResult result = await ChunkManifest.VerifyAsync(content, manifest);
    Console.WriteLine(result.IsValid ? "valid" : $"invalid: {result.Failures}");
}
```

Both paths read the source forward-only with bounded memory, so a network or request `Stream` works as well as a file. A failed `CreateAsync` leaves an incomplete manifest in its destination, which is why the snippet writes to a temporary file first. Complete console and ASP.NET Core request-streaming examples, including reserving the target name up front, are in [`samples/`](samples/README.md).

### Choosing a verification method (published 0.1.1)

| Method | What a successful result establishes |
| --- | --- |
| `VerifyManifestAsync(manifest)` | The manifest passes its own integrity checks. No content is read. |
| `VerifyAsync(content, manifest)` | Repeating the declared chunking profile on the content reproduces the manifest identity. |

Check `IsValid` for success. Neither method authenticates the manifest or
its source. Keep both input streams stable until the call completes. The
caller owns them; after a failure do not rely on their current positions.

## Trying unreleased Core changes from engineering main

To use methods that are not in the published 0.1.1 API, pack this repository's
`main` into a local feed (see [Building from source](#building-from-source))
and register that feed. Run the pack command in this repository and the
`add package` command in your consumer project:

```text
dotnet pack src/ChunkShift/ChunkShift.csproj -c Release -o <feed> -p:PackageVersion=0.0.0-local.1
dotnet nuget add source <feed> --name chunkshift-local
dotnet add package ChunkShift --version 0.0.0-local.1
```

Use a new local package version whenever you repack; NuGet caches packages by
version.

### Additional verification API (engineering main only)

`VerifyContentIntegrityAsync(content, manifest)` checks that the bytes match
recorded chunk lengths and IDs, with no trailing data. Unlike `VerifyAsync`,
a successful result does not by itself establish the declared chunking
boundaries. `ManifestVerificationResult.ContentBoundariesVerified` tells you
whether chunking ran, even if the result was a mismatch. Neither symbol is
available in the published 0.1.1 package.

A damaged manifest can trigger a second pass in `VerifyContentIntegrityAsync`
when the profile is usable and the content can be read from its starting
position again. For read-only files the integrity check can request up to
four 4 MiB working buffers per call, in addition to metadata. Bound
concurrent checks to fit your memory budget. As with the published methods,
check `IsValid` and authenticate the expected manifest through your own
trusted distribution policy.

## Architecture

The current architecture sources of truth are:

- [RFC-0001 — ChunkShift Target Architecture 2026](docs/architecture/RFC-0001-target-architecture-2026.md)
- [RFC-0002 — Embedded Chunk Stream API and ASP.NET Core Integration](docs/architecture/RFC-0002-embedded-sdk-aspnet-core.md)
- [RFC-0003 — Core-first Public Release](docs/architecture/RFC-0003-core-first-release.md)
- [RFC-0004 — Product concerns deliberately outside Core 0.1.0](docs/architecture/RFC-0004-core-0.1-deferred-product-concerns.md) (progress, compression, authenticity, anti-rollback)
- [RFC-0006 — Patching distribution trust and update-policy boundary](docs/architecture/RFC-0006-patching-distribution-trust-boundary.md) (external host-owned trust; NOT a bundled updater)
- [ROADMAP.md](ROADMAP.md) — program sequence, release gates and current critical path
- [PLAN.md](PLAN.md) — milestone deliverables, tests, benchmarks and exit criteria

The raw chunk-stream API shape is evidence-selected: issue [#20](https://github.com/definitely-stable/ChunkShift/issues/20) compared push/pull, contiguous/segmented payload and Task/ValueTask alternatives and froze the callback with borrowed `ReadOnlyMemory<byte>` ([phase-2 evidence](docs/benchmarks/SCANNER-API-PHASE2-EVIDENCE-2026-09-23.md)). Issue [#6](https://github.com/definitely-stable/ChunkShift/issues/6) froze the complete minimal Core public API and NativeAOT contract as the Core `0.1.0` candidate ([audit](docs/architecture/CORE-0.1-API-FREEZE.md)); that surface shipped unchanged in `0.1.0`. The shipped `0.1.1` packages are the current `PublicAPI.Shipped.txt` compatibility baseline in this repository. Compare/diff is not part of Core `0.1.0`; it belongs to `ChunkShift.Patching`.

## Product boundaries

Primary targets:

- standalone embedded/local chunking and content inspection;
- custom game launcher / large binary patching;
- desktop application update distribution;
- large artifact update pipelines;
- standard HTTP/CDN/ASP.NET-hosted distribution.

Not product pillars:

- backup application;
- generic sync client;
- RAG/semantic chunking;
- AI dataset hosting platform;
- proprietary resumable-upload protocol.

## Core principles

- deterministic stable chunking profiles;
- BLAKE3-256 default persistent HashSuite, SHA-256 compatibility;
- 256-bit persistent identities;
- streaming/bounded-memory processing;
- binary CSM manifest as the primary persisted representation;
- logical manifest chunks are only `ChunkId + Length`;
- no required per-chunk heap allocation;
- no public strategy-interface zoo;
- NativeAOT compatibility;
- future repository data is immutable/self-indexed and global indexes are rebuildable.

## Building from source

Prerequisites: a .NET 11 SDK at feature band `11.0.1xx` or later (`global.json` pins `11.0.101` with `rollForward: latestFeature`, so any newer .NET 11 SDK is accepted) plus the .NET 8 and .NET 10 runtimes to run the `net8.0` and `net10.0` multi-TFM test targets.

```text
dotnet restore ChunkShift.slnx
dotnet build ChunkShift.slnx -c Release --no-restore
dotnet test ChunkShift.slnx -c Release --no-build --no-restore
```

The benchmark lab is a separate solution: `benchmarks/ChunkShift.Benchmarks.slnx`.

## License

MIT

## Project governance

- [Roadmap](ROADMAP.md) — program sequence and evidence gates.
- [Implementation plan](PLAN.md) — milestone deliverables and acceptance criteria.
- [Contributing](CONTRIBUTING.md) — branch, pull-request and commit workflow.
- [Release policy](docs/RELEASES.md) — SemVer, the `0.1.Z` release train and compatibility rules; releases are cut in the [publication repository](https://github.com/MrFr3di/ChunkShift).
- [Changelog](https://github.com/MrFr3di/ChunkShift/blob/main/CHANGELOG.md) — human-facing notable changes by release, kept in the publication repository.
- [Validation matrix](docs/SUPPORT.md) — tested runtimes, operating systems, architectures and NativeAOT expectations.
- [Security policy](SECURITY.md) — private vulnerability reporting and security boundaries.
- [Agent contract](AGENTS.md) — short repository rules for coding agents.

