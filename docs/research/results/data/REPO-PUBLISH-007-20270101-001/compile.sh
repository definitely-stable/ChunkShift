#!/usr/bin/env bash
# Build the isolated probe as the existing pack lab friend assembly.
set -eu
data="$(dirname "$(readlink -f "$0")")"
worker="$(readlink -f "$1")"
out="$2"
root="$(dirname "$(readlink -f "$(command -v dotnet)")")"
mkdir -p "$out"
cp "$worker"/{Blake3.dll,ChunkShift.Repository.PackLab.deps.json,ChunkShift.Repository.PackLab.runtimeconfig.json,ChunkShift.Repository.dll,ChunkShift.dll,ZstdSharp.dll} "$out/"
cd "$out"
refs=()
for f in "$root"/shared/Microsoft.NETCore.App/10.0.16/*.dll ChunkShift.dll ChunkShift.Repository.dll Blake3.dll ZstdSharp.dll
do
  refs+=("-r:$f")
done
dotnet "$root"/sdk/11.0.101/Roslyn/bincore/csc.dll -o -nologo -parallel- -target:exe -langversion:preview -nullable:enable -out:ChunkShift.Repository.PackLab.dll "${refs[@]}" "$data/AdmissionProbe.cs"
