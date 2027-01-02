# ChunkShift samples

Two minimal applications that consume the **packed** `ChunkShift` package, the
way an application would:

| Sample | Shows |
|---|---|
| [`ChunkShift.Samples.Console`](ChunkShift.Samples.Console/Program.cs) | `ChunkScanner.ScanAsync` over a file; `ChunkManifest.CreateAsync` that reserves the target up front (fails at once if it exists) and publishes via a temporary file renamed over the reservation; `ChunkManifest.VerifyAsync` |
| [`ChunkShift.Samples.AspNetCore`](ChunkShift.Samples.AspNetCore/Program.cs) | `HttpRequest.Body` streamed straight into ChunkShift: per-chunk storage with backpressure, a CSM manifest response, `RequestAborted` cancellation and an explicit per-endpoint request-body limit |

They are not part of `ChunkShift.slnx`. CI (`package-smoke`) builds both
against the package it just produced and runs them end to end.

## Running locally

These samples can consume the published Core `0.1.1` package. Run these
commands from the repository root (replace `<file>` with a content path):

```text
dotnet run --project samples/ChunkShift.Samples.Console -c Release -p:ChunkShiftPackageVersion=0.1.1 -- scan <file>
dotnet run --project samples/ChunkShift.Samples.Console -c Release -p:ChunkShiftPackageVersion=0.1.1 -- create <file> <file>.csm
dotnet run --project samples/ChunkShift.Samples.Console -c Release -p:ChunkShiftPackageVersion=0.1.1 -- verify <file> <file>.csm
```

```text
dotnet run --project samples/ChunkShift.Samples.AspNetCore -c Release -p:ChunkShiftPackageVersion=0.1.1 -- --urls http://127.0.0.1:5080
```

To try unreleased Core changes, pack engineering `main` into a local feed
instead. Use a new version for each pack; NuGet caches packages by version.
Use an absolute `<repo>` path in `RestoreAdditionalProjectSources`.

```text
dotnet pack src/ChunkShift/ChunkShift.csproj -c Release -o artifacts/packages -p:PackageVersion=0.0.0-local.1

dotnet run --project samples/ChunkShift.Samples.Console -c Release -p:ChunkShiftPackageVersion=0.0.0-local.1 -p:RestoreAdditionalProjectSources=<repo>/artifacts/packages -- scan <file>
dotnet run --project samples/ChunkShift.Samples.Console -c Release -p:ChunkShiftPackageVersion=0.0.0-local.1 -p:RestoreAdditionalProjectSources=<repo>/artifacts/packages -- create <file> <file>.csm
dotnet run --project samples/ChunkShift.Samples.Console -c Release -p:ChunkShiftPackageVersion=0.0.0-local.1 -p:RestoreAdditionalProjectSources=<repo>/artifacts/packages -- verify <file> <file>.csm
```

```text
dotnet run --project samples/ChunkShift.Samples.AspNetCore -c Release -p:ChunkShiftPackageVersion=0.0.0-local.1 -p:RestoreAdditionalProjectSources=<repo>/artifacts/packages -- --urls http://127.0.0.1:5080

curl -X POST --data-binary @<file> http://127.0.0.1:5080/chunks
curl -X POST --data-binary @<file> http://127.0.0.1:5080/manifest -o <file>.csm
```

The ASP.NET Core sample raises the request-body limit only for its two
endpoints, to `ChunkShift:MaxRequestBodyBytes` (default 1 GiB); the host-wide
Kestrel limit is unchanged. Chunks go to `ChunkShift:ChunkStore` (default
`chunk-store/` under the content root).

## ASP.NET Core host validation

The sample intentionally stays small. The release-sensitive real-Kestrel proof,
including disconnect/cancellation, short reads, decompression limits, slow clients,
and immutable CSM Range/ETag handling, lives in
[`tests/ChunkShift.AspNetCoreHostValidation`](../tests/ChunkShift.AspNetCoreHostValidation/)
and is summarized in
[`ASPNET-CORE-HOST-VALIDATION-2026-09.md`](../docs/validation/ASPNET-CORE-HOST-VALIDATION-2026-09.md).

For an immutable CSM representation, the validation uses the physical
`ManifestInfo.FileDigest` as the strong HTTP ETag and exposes logical
`ManifestId` separately. Range processing is enabled only for a fresh seekable
artifact stream; logical identity is not substituted for physical representation
identity.

