# Short rebuild diagnostic

Use a fresh staging directory outside the repository. Copy
`RebuildProbe.cs`, `measure.sh`, `protocol.md`, `definition.sha256`
and `summarize.py` into it. These commands use Bash on Linux x64.
Build the Repository project in Release at each recorded revision with
SDK 10.0.204. Set `OLD` and `NEW` to those output directories containing
the two Repository DLLs. Set `LAB` to the Release output directory of
tools/repository-pack-v1-bench at 7914cc8 (same SDK). It supplies the
runtime configuration, dependency manifest and pinned dependencies.
Compile the probe under the existing benchmark assembly name in the
disposable directory only. This keeps both production builds unchanged.

## Prepare fixtures once

Use the original PackV1Bench worker from run 005 or build the same
sources with SDK 10.0.405. Set `WORKER` to its absolute DLL path.
Use .NET 10.0.16 for fixture generation. Full here selects the original
input size. The path command uses smoke verification and writes files
for reuse. Discard these setup timings.

```bash
set -euo pipefail
export DOTNET_TieredCompilation=0
mkdir data
dotnet "$WORKER" full prepare "$PWD/data" stress - > prepare.json
for c in dense:blake3:raw dense:sha256:raw dense:blake3:p0 dense:sha256:p0 tiny-final:blake3:z3; do
  IFS=: read -r name suite lane <<< "$c"
  path="$PWD/data/$name-$suite-$lane"
  mkdir "$path"
  dotnet "$WORKER" smoke path "$PWD/data" "$name" "$suite" 32 "$lane" forward "$path" > "$path.json"
done
```

## Run the probe

Switch back to .NET 10.0.8, SDK 10.0.204 with its `DOTNET_ROOT`.
The driver requires strace. Use Python 3.14 for the projection check.
The generated files use fresh physical IDs. Compare the rebuilt digests
within one comparison using exactly the same files for both versions.

```bash
set -euo pipefail
sha256sum --check definition.sha256
mkdir base new
cp -a "$LAB/." base/
cp "$OLD"/{ChunkShift,ChunkShift.Repository}.dll base/
app=ChunkShift.Repository.PackV1Bench
refs=()
for f in "$DOTNET_ROOT"/packs/Microsoft.NETCore.App.Ref/10.0.8/ref/net10.0/*.dll base/{ChunkShift,ChunkShift.Repository}.dll; do
  refs+=("-r:$f")
done
dotnet "$DOTNET_ROOT/sdk/10.0.204/Roslyn/bincore/csc.dll" -nologo -optimize+ -target:exe \
  -out:"base/$app.dll" "${refs[@]}" RebuildProbe.cs
cp -a base/. new/
cp "$NEW/ChunkShift.Repository.dll" new/
bash measure.sh
python3.14 -B summarize.py data
```

For the focused suite, from the checkout run
`dotnet test tests/ChunkShift.Repository.Tests -c Release --filter FullyQualifiedName~ChunkShift.Repository.Tests.Packs.`
The retained test rerun used the same compiled test assembly with
the measured Repository DLL and the equivalent vstest filter.
