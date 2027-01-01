# REPO-PACK-001 · Fixed24 evidence files

Part of [the decision record](../../REPO-PACK-001-EVIDENCE-20261230-002.md).
Use the repository root as the working directory. The clean implementation
revision for these commands is `0693cb227d2c444aad64a989fc755f7a1696b183`.
Evidence files were added afterwards. No benchmark worker needs the external
examples.

## Recheck retained observations

From the checkout containing the evidence, use Python 3.14 to regenerate
the detailed, machine-readable summaries. The comparison, counting and
trace scripts are shared unchanged with the 001 record. The auditor checks fingerprints,
the full schedule, pairing, query identity, byte and work totals, key and
physical-map agreement, codec accounting and cache labels. Each reported
triple is [median, minimum, maximum]. Keep JIT and AOT separate.

```bash
data=docs/research/results/data/REPO-PACK-001-20261230-002
bench=tools/repository-pack-v1-bench
scripts=docs/research/results/data/REPO-PACK-001-20261230-001
out=$(mktemp -d)
for engine in jit aot
do
  python3.14 -B "$bench/audit.py" "$data/$engine" --output "$out/$engine.json"
done
python3.14 -B "$scripts/compare.py" "$data/jit" "$data/aot" >"$out/common.json"
cmp "$out/common.json" "$data/common.json"
python3.14 -B "$scripts/counts.py" --summaries "$out" "$data/jit" "$data/aot"
```

Compare the projection digest with `common.json`. This extra regression
check is specific to these two runs at the same revision, build and
corpus digests. It omits generated physical IDs and all timings. The
`counts.py` output is in engine order and includes the single-file size
checks. Use `pathRecords` for repeated-path probes only. The calibration
counts for Tail and Parse use the 408 timed candidate access samples.
`rawOverP0` and `firstSetMmapOverFile` are post-hoc per-round
comparisons over the existing samples. The latter includes opening the
files and setting up views. `pathMaxPeak` is the largest of the recorded
process peak snapshots. `pathLastPeak` only uses the last observation
in each process. No allocation delta is inferred from either.

`verification.json` contains the separate, unpooled correctness results,
including image corpus digests, exact normalized runtime evidence and the
per-cut process ledger. Its `head` identifies the same executable source.
A new test run can have different physical pack digests where IDs are
random. Those digests are computed and compared within the run. Byte
comparisons between runs or writers require fixed IDs and stored bytes.

## Correctness

Use `bash` with `set -euo pipefail`. Solution checks here used SDK 10.0.204,
.NET 8.0.34 and 10.0.8. The two labs require explicit builds.

```bash
git status --short --branch
git rev-parse HEAD
dotnet --info
dotnet restore ChunkShift.slnx
dotnet build ChunkShift.slnx -c Release --no-restore
dotnet test ChunkShift.slnx -c Release --no-build --no-restore
dotnet test tests/ChunkShift.Repository.Tests/ChunkShift.Repository.Tests.csproj -c Release --no-build --no-restore
DOTNET_EnableHWIntrinsic=0 dotnet test tests/ChunkShift.Repository.Tests -c Release --no-build --no-restore \
  --filter FullyQualifiedName~ChunkShift.Repository.Tests.Packs.
dotnet build tools/repository-pack-lab/ChunkShift.Repository.PackLab.csproj -c Release
dotnet build tools/repository-crash-lab/ChunkShift.Repository.CrashLab.csproj -c Release
python3.14 -B benchmarks/scripts/check_research_registry.py
python3.14 -B tools/csm-fixtures/blake3_reference.py
python3.14 -B -c "from compression import zstd; print(zstd.zstd_version_info)"
python3.14 -B tools/reference/fastcdc_reference.py --verify
python3.14 -B tools/csm-fixtures/generate.py --verify tests/ChunkShift.Tests/Fixtures/CsmV1
python3.14 -B tools/csp-fixtures/generate.py --verify tests/ChunkShift.Patching.Tests/Fixtures/CspV1
python3.14 -B tools/csp-fixtures/forward_apply.py --vectors tests/ChunkShift.Patching.Tests/Fixtures/CspV1
python3.14 -B -m unittest discover -s tools/csp-fixtures -p test_differential_evidence.py -v
git diff --check
git diff --check 4a7ffea..HEAD
actionlint .github/workflows/{ci,heavy-validation,repository-native-aot,repository-pack-v1}.yml
```

Python 3.14.10 used `compression.zstd` with libzstd 1.5.7. For the exact
quick corpus set `EXAMPLES` to the supplied `Pack-v1-Fixed24-examples.json`.
Verify its SHA-256 against `attachment.sha256`. Without it, remove the
`external.json` reproduction and its Python comparison, and remove only
`--examples "$EXAMPLES"`. That smaller CI corpus has a different count
and digest. Keep the final verifier arguments last.

```bash
lab=tools/repository-pack-lab
a=$(mktemp -d)
dotnet build "$lab" -c Release -m:1 --disable-build-servers --artifacts-path "$a"
dll="$a/bin/ChunkShift.Repository.PackLab/release/ChunkShift.Repository.PackLab.dll"
python3.14 -B "$lab/v1_vectors.py" --verify
python3.14 -B -m unittest discover -s "$lab" -p 'test_*.py' -v
python3.14 -B "$lab/v1_matrix.py" "$dll"
python3.14 -B "$lab/v1_process.py" "$dll"
python3.14 -B "$lab/v1_windows.py" "$dll"
dotnet "$dll" v1-emit "$a/emitted.json"
dotnet "$dll" v1-reproduce "$lab/v1-vectors/vectors.json" "$a/reproduced.json"
dotnet "$dll" v1-reproduce "$EXAMPLES" "$a/external.json"
PYTHONPATH="$lab" python3.14 -B - "$a/external.json" "$EXAMPLES" <<'PY'
from pathlib import Path
import sys
from v1_differential import check_reproduction, load_examples
check_reproduction(Path(sys.argv[1]), load_examples(Path(sys.argv[2])))
PY
python3.14 -B "$lab/v1_differential.py" --seed 144 --cases 500 --all-cuts \
  --examples "$EXAMPLES" --examples "$a/emitted.json" --reproduced "$a/reproduced.json" \
  --verifier dotnet "$dll" v1-verify-lines
python3.14 -B "$lab/v1_differential.py" --seed 144 --cases 65536 \
  --verifier dotnet "$dll" v1-verify-lines
```

The long corpus is self-contained. To replay a generated case add
`--start <zero-based-index>` and replace the case count by 1. Keep the
same libzstd and Python for a byte-identical corpus.

### Compatibility

Run the following sections separately, with the solution built as above.
The package smoke uses a disposable local feed and a fresh version.

```bash
(
  out=$(mktemp -d)
  export CHUNKSHIFT_FUZZ_ITERATIONS=5000 CHUNKSHIFT_FUZZ_SEEDS=2304,2305,2306,2307 CHUNKSHIFT_FUZZ_DUMP="$out/csm"
  dotnet test tests/ChunkShift.Tests -c Release --no-build --no-restore -f net10.0 --filter "FullyQualifiedName~ChunkShift.Tests.Fuzzing"
  python3.14 -B tools/csm-fixtures/decode.py --compare "$CHUNKSHIFT_FUZZ_DUMP"
  export CHUNKSHIFT_FUZZ_ITERATIONS=2000 CHUNKSHIFT_FRAME_FUZZ_ITERATIONS=10000 CHUNKSHIFT_FUZZ_SEEDS=2312,2313,2314,2315,22058 CHUNKSHIFT_FUZZ_DUMP="$out/csp"
  dotnet test tests/ChunkShift.Patching.Tests -c Release --no-build --no-restore --filter "FullyQualifiedName~ChunkShift.Patching.Tests.Fuzzing"
  python3.14 -B tools/csp-fixtures/decode.py --compare "$CHUNKSHIFT_FUZZ_DUMP"
  python3.14 -B tools/csp-fixtures/forward_apply.py --compare "$CHUNKSHIFT_FUZZ_DUMP"
  python3.14 -B tools/csp-fixtures/decode.py --compare-frames "$CHUNKSHIFT_FUZZ_DUMP"
)
where=$(mktemp -d)
ver=0.0.0-local.144.$(date -u +%s)
for module in ChunkShift ChunkShift.Patching
do
  dotnet pack "src/$module/$module.csproj" -c Release --no-build --no-restore -o "$where" "-p:PackageVersion=$ver"
  python3.14 -B tools/package/check_dependencies.py "$where/$module.$ver.nupkg"
  dotnet run --project "tests/$module.PackageSmoke/$module.PackageSmoke.csproj" -c Release \
    "-p:ChunkShiftPackageVersion=$ver" "-p:RestoreAdditionalProjectSources=$where" -- --evidence "$where/$module.txt"
done
dotnet run --project tests/ChunkShift.Patching.PackageSmoke/ChunkShift.Patching.PackageSmoke.csproj -c Release \
  "-p:ChunkShiftPackageVersion=$ver" -p:ChunkShiftCoreVersion=0.1.0 "-p:RestoreAdditionalProjectSources=$where" \
  -- --evidence "$where/released-core.txt"
diff -u "$where/ChunkShift.Patching.txt" "$where/released-core.txt"
```

### Native probe and measurements

Switch to the serviced 10.0.405 SDK (allowed by `global.json` latestFeature),
.NET 10.0.16, GCC and PowerShell 7.6.1 for this Linux x64 reproduction.

```bash
evidence=$(mktemp -d)
folder=tools/repository-native-aot-probe
project=$folder/ChunkShift.Repository.NativeAotProbe.csproj
dotnet run --project "$project" -c Release --artifacts-path "$evidence/build" -- jit "$evidence/jit.txt" 2>&1 | tee "$evidence/jit.log"
dotnet publish "$project" -c Release -r linux-x64 --self-contained true --artifacts-path "$evidence/build" \
  -p:PublishAot=true -p:PublishTrimmed=true -p:TreatWarningsAsErrors=true -p:ILLinkTreatWarningsAsErrors=true \
  -p:IlcTreatWarningsAsErrors=true -p:CppCompilerAndLinker=gcc -o "$evidence/out"
"$evidence/out/ChunkShift.Repository.NativeAotProbe" aot "$evidence/aot.txt" 2>&1 | tee "$evidence/aot.log"
pwsh -NoLogo -NoProfile -File "$folder/verify-evidence.ps1" -Evidence "$evidence" -Architecture X64
DOTNET_EnableHWIntrinsic=0 dotnet "$evidence/build/bin/ChunkShift.Repository.NativeAotProbe/release/ChunkShift.Repository.NativeAotProbe.dll" \
  jit "$evidence/fallback.txt" | tee "$evidence/fallback.log"
cmp "$evidence/jit.txt" "$evidence/fallback.txt"
grep '^v1-.*-optin; crc=portable' "$evidence/fallback.log"
```

Run the measurements one at a time, away from the test processes. The
serials below identify the two recorded runs. Allocate new serials for
additional evidence. Each manifest also records the exact argument vector,
SDK, platform and source fingerprints.

```bash
bench=tools/repository-pack-v1-bench
python3.14 -B -m unittest discover -s "$bench" -p test_audit.py -v
python3.14 -B "$bench/run.py" --mode full --engine jit --serial 005 --sections micro,matrix,stress,replay \
  --out /tmp/pack144/second/full-jit --storage 'Linux cloud overlay'
python3.14 -B "$bench/run.py" --mode full --engine aot --serial 006 --sections micro,matrix,stress,replay \
  --out /tmp/pack144/second/full-aot --storage 'Linux cloud overlay'
```

Runs 005 and 006 use the corrected decoder. Both start from the
beginning under the original protocol. See the 001 record for the
superseded runs and exclusions. To check the prior FSE disagreement
use the corrected case generator with the old .NET lab DLL. For Python
put the two previous verifier modules first on PYTHONPATH. The
historicalRegression labels refer to the same 36 cases.

### Follow-up on small reads

Run this separately from any timed work. The Linux diagnostic uses
`strace` on the JIT worker's own generated `0.pack` and `1.pack` files
only. No time spent under tracing contributes to the timing comparisons.
The diagnostic script is present at `0693cb2` in the earlier
evidence folder. In the clean implementation checkout use the SDK and
environment above.

```bash
bench=tools/repository-pack-v1-bench
TRACE=docs/research/results/data/REPO-PACK-001-20261230-001/trace_dense.py
dotnet build "$bench" -c Release -m:1 --disable-build-servers -p:TreatWarningsAsErrors=true \
  --artifacts-path "$PWD/$bench/obj/isolated"
traceout=$(mktemp -d)
python3.14 -B "$TRACE" "$traceout/dense.json" --serial 007
```

The recorded diagnostic used the exact JIT worker left by run 005 and
checked its binary and Repository DLL fingerprints. Use a new serial when
retaining a new run. The script reuses the benchmark's locked BLAKE3
dense stream. It checks worker success, input identity, rotation and
complete file coverage by the final verification and rebuild opens.
Each `extents` tuple records file offset, request length, returned length
and repeat count for adjacent reads of that size. The `stats` field
counts file status queries. The optional smoke mode uses a smaller file
to qualify the trace parser.

For the remaining hosts, `.github/workflows/repository-pack-v1.yml`
has a manual six-lane campaign with a required unused first serial.
GitHub requires the workflow on the default branch before it accepts a
manual dispatch. Select the intended candidate ref for each actual run.
`.github/workflows/repository-native-aot.yml` exercises the application
probe and independent checks. Workflow definitions cannot establish a
result until the corresponding job runs on the target architecture.
