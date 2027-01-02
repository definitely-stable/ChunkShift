#!/usr/bin/env bash
# Use the private source fixture and the paired output directory from compare.py.
set -eu
umask 077
data="$(dirname "$(readlink -f "$0")")"
first="$(readlink -f "$1")"
paired="$(readlink -f "$2")"
root="$(dirname "$(readlink -f "$(command -v dotnet)")")"
out="$paired/warm"
mkdir "$out"
export DOTNET_PROCESSOR_COUNT=1
refs=()
for f in "$root"/shared/Microsoft.NETCore.App/10.0.16/*.dll
do
  refs+=("-r:$f")
done
taskset -c 4 prlimit --cpu=179:180 dotnet "$root"/sdk/11.0.101/Roslyn/bincore/csc.dll \
    -o -nologo -parallel- -target:exe -langversion:preview -nullable:enable \
    -out:"$out/PairedProbe.dll" "${refs[@]}" "$data/PairedProbe.cs"
mapfile -t pins < <(python3.14 -B - "$paired/comparison.json" <<'PY'
import json
import sys
with open(sys.argv[1]) as source:
    r = json.load(source)["model"]
for field in ("generation", "root", "catalog"):
    print(r[field])
PY
)
export DOTNET_TieredCompilation=0 DOTNET_GCHeapHardLimit=30000000 TMPDIR="$(mktemp -d /dev/shm/repo-publish-008-XXXXXXXX)"
export DOTNET_JitDisasm='*ValidateView*' DOTNET_JitStdOutFile="$out/validation.asm"
taskset -c 4 prlimit --cpu=179:180 dotnet exec \
    --runtimeconfig "$first/probe/ChunkShift.Repository.PackLab.runtimeconfig.json" \
    "$out/PairedProbe.dll" "$first/probe" "$paired/probe" "$first/fixture/physical" "${pins[@]}" \
    > "$out/rows.jsonl" 2> "$out/order.txt"
rmdir "$TMPDIR"
