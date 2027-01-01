# Packed consumer compatibility

Run from the repository root with the SDK selected by `global.json`,
the .NET 8, 10 and 11 runtimes, and Python 3.14 with `compression.zstd`.
Each run needs a fresh private output directory. This is a local JIT
compatibility check. NativeAOT, package validation, public API checks,
golden vectors and performance measurements remain separate gates.

## Inputs and selection

Use a flat local mirror (`--feed`) with the exact signed nuget.org archives
listed in `packages.PINNED`. Repacking identical implementation DLLs changes
the archive hash and fails validation. Supply lowercase .NET 8 and 10
reference pack nupkgs if the SDK needs them, including
`Microsoft.WindowsDesktop.App.Ref` on Windows. The run records the reference
pack hashes separately. Each package pair gets a fresh flat source, a private
NuGet cache, `NuGet.Isolated.config`, and separate serial target builds.
The harness checks the source, cache, absent fallback folders, lock,
dependency edges, compile assets and runtime assets. It uses no remote feed.

| Client | Published 0.1.1 | Local candidate |
| --- | --- | --- |
| net8.0 | Core net8.0 | Core net8.0 |
| net10.0 | Core and Patching net10.0, ZstdSharp.Port 0.8.8 | Core and Patching net10.0, ZstdSharp.Port 0.9.1 |
| net11.0 | Nearest Core and Patching net10.0, ZstdSharp.Port 0.8.8 | Core and Patching net11.0, inbox Zstandard |

All clients use `Blake3` 3.0.2 with 0.1.1 and 3.1.0 with the candidate.
Each process reports the actual runtime and loaded managed package paths,
versions and SHA-256 digests. The files must match the selected archive
members. The baseline uses its newest compatible asset on .NET 11.
Accidentally shipping the same fallback in the candidate fails this gate.

## Run

For the five published-pair combinations, run

```sh
python3.14 -B tools/release-compat/run.py --feed /path/to/nuget-mirror \
  --out /private/compat-control
```

For the 30-combination matrix, build local Core and Patching with a fresh
matching `Version` and `PackageVersion`, then supply those two nupkgs together.

```sh
python3.14 -B tools/release-compat/run.py --feed /path/to/nuget-mirror \
  --candidate-feed /private/packages --candidate-version 0.1.2-local.1 \
  --out /private/compat-matrix
```

`--framework net11.0` or another single TFM narrows a diagnostic run,
omitting the cross-TFM checks. Add `--runtime-pair` to include a real
servicing update. Place `microsoft.netcore.app.runtime.linux-x64.10.0.8.nupkg`
and `microsoft.netcore.app.runtime.linux-x64.10.0.16.nupkg` in the mirror.
The script verifies both archive and `System.Private.CoreLib.dll` hashes
and uses the DLLs only as test data. Keep inputs and generated patches private.

## Checks and evidence

Both builds use the same source, inputs and assertions. A third consumer runs
the unchanged executable assembly compiled against 0.1.1 with the candidate
dependency manifest and package DLLs. Each producer and consumer runs in its
own process.

- CSM files with identical options must match byte for byte across all
  packages and TFMs. The scanner, reader, strict verification and independent
  Python decoder must agree on every entry, identity, CRC, total and BIDX.
  Adding BIDX preserves `ManifestId` and changes `FileDigest`.
- A registered-profile CSM with two 100-byte chunks has valid structure and
  matching hashes. Every client's default `VerifyAsync` must report
  `Content` for these impossible cuts. The candidate must also distinguish
  the explicit `VerifyContentIntegrityAsync` slice check and report
  `ContentBoundariesVerified` consistently with the mode used.
- Patch clients consume self-contained and delta CSPs from both .NET 10 and
  .NET 11 producers. The checks cover output bytes, declared lengths, reuse
  accounting, failures, in-place updates, cancellation, I/O interruption and
  cleanup on both existing and absent destinations. The recut probe requires
  `ProfileContent`. Both Python decoders check each distinct CSP and agree
  on the reconstructed output. Different encoders may produce different
  physical sizes and hashes. The run records those values per producer.
- `results.json` is written only on success. Retain `execution.json`,
  `sdk.log`, `inputs.json`, `clients.json`, the process JSONL files, each
  pair's `packages.json`, `references.json`, `selected-assets.json`,
  `app/packages.lock.json`, `app/obj/project.assets.json`, all command and
  build logs, and per-TFM CSM/CSP summaries.

The benchmark workflow runs only the portable Python harness tests.

```sh
python3.14 -B -m unittest discover -s tools/release-compat -p 'test_*.py'
```

This is the package consumer subset of the
[original lab at d48b7cf](https://github.com/definitely-stable/ChunkShift/tree/d48b7cf7b74ad2933e8d1606b836bc0fb6ed5829/tools/release-compat).
The Linux P6 buffered-write reproducer in that archive depends on the
.NET 10.0.8 exception mapping and remains a separate investigation (#651).
