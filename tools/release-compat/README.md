# Packed consumer compatibility

Run from the repository root with the SDK selected by `global.json`, .NET 8
and .NET 10 runtimes and Python 3.14 with `compression.zstd`. Use a new output
directory for each run. These checks exercise JIT clients. Keep the existing
NativeAOT, package validation and new API checks separate.

The flat source passed to `--feed` holds the exact nuget.org archives listed
in `packages.PINNED` for the tested versions. Use the original **signed** package
bytes. A repack with identical implementation DLLs fails the archive check.
Also supply the lowercase .NET 8 reference pack nupkgs the SDK needs if those
packs are missing locally. Include `Microsoft.WindowsDesktop.App.Ref` for
Windows. These are build inputs only. Restore uses `NuGet.Isolated.config`
and explicit sources. The client must have one cache, no machine fallback
folders and only this configuration in its assets. In particular Visual
Studio may supply a second package root by default on hosted Windows.

The script stages an independent source and a fresh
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

## Linux P6 buffered write failure

Use a fresh private output directory per invocation. A failing run keeps
the partial temporary files. Run the reproducer on the exact published
pair, then check the candidate without the reproduction flag.

```sh
python3.14 -B tools/release-compat/p6.py --feed /path/to/nuget-mirror \
  --expect-leak --out artifacts/p6-before
python3.14 -B tools/release-compat/p6.py --feed /path/to/nuget-mirror \
  --candidate-feed artifacts/packages --candidate-version 0.1.2-local.1 \
  --blake3 3.1.0 --zstd 0.8.8 --out artifacts/p6-after
```

The packaged .NET 10 client first runs 14 controls on absent and existing
destinations. It checks ordinary success, rejection of a repeated record
with a different declared length, and D13 rejection of impossible cuts.
The same process then repeats those cases under a file size limit set by
the parent with Linux `prlimit`. Each limit (64 or 191 bytes) gets its own
process. Both limits allow the pre-existing destination sentinel. Even
the shortest output buffers 200 bytes before the final write.

On .NET 10.0.8, a write beyond the limit raises
`ArgumentOutOfRangeException` in `RandomAccess.WriteAtOffset`. The probe
requires that exception from `PendingFile.DisposeAsync`, the original
destination state, open caller-owned streams, and an independent directory
check after the child exits. A different runtime mapping, inability to set
the limit or incomplete coverage fails the probe.

The default mode requires zero temporary files in all 56 cases.
`--expect-leak` requires exactly one temporary file of the limited size
in **every** case. Use it only to reproduce the original defect. Inspect
`results.json`, `apply-*.jsonl`, `packages.json`, `launch.json` and the
per-limit case directories together.
