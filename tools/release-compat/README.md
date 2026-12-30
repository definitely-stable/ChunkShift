# Packed consumer compatibility

Run from the repository root with the SDK selected by `global.json`, .NET 8
and .NET 10 runtimes and Python 3.14 with `compression.zstd`. Use a new output
directory for each run. These checks exercise JIT clients. Keep the existing
NativeAOT, package validation and new API checks separate.

The flat source passed to `--feed` holds the exact nuget.org archives listed
in `packages.PINNED` for the tested versions. Use the original **signed** package
bytes. A repack with identical implementation DLLs fails the archive check.
Also supply the lowercase .NET 8 reference pack nupkgs the SDK needs if those
packs are missing locally. The script stages an independent source and a fresh
NuGet cache for each pair and makes no service requests.

For a control run with only the published pair, use

```sh
python3.14 -B tools/release-compat/run.py --feed /path/to/nuget-mirror \
  --out artifacts/compat-control
```

For a matrix run, point `--candidate-feed` at the two new nupkgs produced at
the same package and assembly version. Specify the actual dependency floors.
For example, after a local paired build with `Version` and `PackageVersion`
set to `0.1.2-local.1`, run

```sh
python3.14 -B tools/release-compat/run.py --feed /path/to/nuget-mirror \
  --candidate-feed artifacts/packages --candidate-version 0.1.2-local.1 \
  --blake3 3.1.0 --zstd 0.8.8 --out artifacts/compat-matrix
```

Add `--runtime-pair` for the real servicing update. Supply
`microsoft.netcore.app.runtime.linux-x64.10.0.8.nupkg` and
`microsoft.netcore.app.runtime.linux-x64.10.0.16.nupkg` in the same mirror.
Only the pinned `System.Private.CoreLib.dll` bytes are extracted as data.
Keep these inputs and the generated patches in a private working directory.

Every producer and consumer runs in its own process. The two builds share
source, inputs and assertions. A third consumer runs the original 0.1.1
client binary with the candidate dependency manifest and runtime DLLs.
The script checks these areas.

- Each process reports loaded DLL paths, versions and hashes. The DLL bytes
  must match the runtime asset selected from each original archive.
- Core on both TFMs must emit byte-identical CSM files with matching
  settings. The scan, reader, strict verification and Python decoder must
  agree on all entries, identities, CRCs, totals and BIDX.
- On .NET 10, each pair produces and consumes both kinds of CSP. Reconstruction,
  declared lengths, reuse accounting, verification failures, in-place
  updates and cleanup are checked. The Python decoders check each distinct
  producer artifact. The registered-profile recut probe additionally expects
  the .NET public apply operation to report `ProfileContent`.
- The CSP byte hashes and physical sizes are retained separately. Different
  encodings are legal. A size change at the unchanged zstd version stops
  the run for investigation.

`results.json` is written only on success. Keep `execution.json`,
`commands.jsonl`, `sdk.log`, `inputs.json`, each pair's `packages.json`,
`app/packages.lock.json`, `app/obj/project.assets.json`, the producer and
consumer JSONL logs and the CSM/CSP summaries. The data are compatibility
observations only. This harness does not measure throughput.
