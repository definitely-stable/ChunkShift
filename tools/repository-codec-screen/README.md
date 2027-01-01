# Fixed24 codec screen

[REPO-COMP-004 protocol](PROTOCOL.md) · [Pack v1 candidate](../../docs/architecture/PACK-V1-CANDIDATE.md)

This small lab uses the existing internal PackLab assembly identity in a
separate output directory. It calls the production PackIngest, PackReader,
PackVerification and PackWriter paths. Its inputs are explicit logical
objects. It does not publish repository state.

## Local and CI use

Use the repository SDK, .NET 10 runtime and Python 3.14 with
`compression.zstd`. Restore the project using the normal package cache
before the screen. The runner itself never downloads inputs. It uses
`NUGET_PACKAGES` or the user's standard `.nuget/packages` directory.
The same input digests, suites and short matrix apply on Linux and
Windows. No external Python package is required.

```sh
lab=tools/repository-codec-screen
dotnet build "$lab" -c Release -m:2 -p:UseSharedCompilation=false --disable-build-servers
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
python -B "$lab/screen.py" "$dll" "$out" --number 1
python -B "$lab/screen.py" --check "$out"
```

Set `out` to a new file in a private temporary directory, such as
`$RUNNER_TEMP/codec.json.gz`. Use a fresh three-digit ordinal (1–999)
for each retained run at a given date, revision and platform. Check that
`dirty` is false and the released source and assembly fingerprints
match the intended checkout before using evidence. The driver creates
its own temporary subdirectories. Keep only the compressed JSON report.
It contains hash pins, aggregate counters and timings. All source,
restored, and pack files are discarded. The runner never reads tracked
evidence to decide whether to accept a new run.

The second command with `--check` rechecks the internal consistency
of the retained report, including phase counts and negative controls.
Only a fresh capture decodes all actual files through the independent
[Python decoder](../repository-pack-lab/v1_pack_verifier.py). Run the
screen once per target. Comparing timings across hosts is outside this
protocol.

## Hosted checks

The [pull request workflow](../../.github/workflows/repository-codec-screen.yml)
runs the same short screen on Linux x64, Linux ARM64 and Windows x64.
The checkout and build use the SDK from `global.json` and target net10.0.
The Python decoder checks the actual private files in the capture step.
The workflow also reopens the report and checks the runner architecture,
checkout, SDK, runtime, protocol hash and run identity. A portable CRC32C
fallback is valid when hardware acceleration is unavailable. Check the
reported backend before interpreting results.

Each platform retains only `host.json`, `results.json.gz` and `SHA256SUMS`
for 14 days. The hosted RunId uses the attempt as its ordinal and appends
the workflow run ID from `GITHUB_RUN_ID` to the platform. Keep each
capture separate from earlier measurements. To check a downloaded pair
offline, first verify its checksum, then run in the artifact directory

```sh
python -B "$repo/tools/repository-codec-screen/screen.py" --check results.json.gz --host host.json
```

A successful offline check confirms the recorded data and host agree.
The independently decoded bytes exist only during the original capture.
Hosted timings remain diagnostics.
