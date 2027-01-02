# Hosted A2.4d read comparison

The [protocol](PROTOCOL.md) fixes the pair, corpus, sample order and pass
criteria. Run from a clean checkout with Git object
`73dae5419327e337089e3d747ecf3c2faa52cad5` available. In a shallow checkout
pass a second local clone containing that commit instead of `.` to `stage.py`.
Use the SDK in `global.json`, .NET 10 runtime and Python 3.14. Allow room for
the temporary historical build and 16 temporary pack images.

```sh
lab=tools/repository-a24d-pair
tmp=$(mktemp -d)
export DOTNET_PROCESSOR_COUNT=1
python3.14 -I -S -B "$lab/stage.py" . "$tmp/build"
dotnet build "$tmp/build/tools/repository-compression-lab" -c Release -f net10.0 -m:1 -p:UseSharedCompilation=false --disable-build-servers
python3.14 -I -S -B "$lab/capture.py" "$tmp/build" "$tmp/data" 1
python3.14 -I -S -B "$lab/check.py" "$tmp/data/results.json.gz"
```

The last capture argument is the unused daily RunId serial, 1–999.
The [workflow](../../.github/workflows/repository-a24d-pair.yml) reserves
100 plus the attempt number per merge commit and platform. The operator must
keep distinct IDs for repeated runs of the same revision. A watchdog gives the
.NET worker and Python image audit a shared 115 seconds within the trial step.
Temporary images disappear after verification. Retain the output directory
including the host record on failure. Never upload the historical build.

`stage.py` verifies input files by sorted UTF-8 POSIX paths and exact bytes,
then checks the generated driver and staged source set. Release measurements
take place inside the original methods. Setup now copies both images per case
to temporary storage before reading. This can affect cache state. Observations
and build records are appended after their respective timers. Removing other
lanes and calibration measurements changes JIT and GC history. Compare ratios
within a runner. Keep the 2026 Windows workstation results separate.

`check.py` also accepts the three hosted `results.json.gz` paths in one
invocation. It checks matching revisions and definitions, identical ordered
key and payload digests, random and sequential output digests, encoded sizes,
fallback and CSCLAB03 image hashes. The compressed records preserve per-frame
lengths, measurements and audit results. Replaying summaries does not re-run
the image decoders. Those need the temporary inputs from a new capture.
