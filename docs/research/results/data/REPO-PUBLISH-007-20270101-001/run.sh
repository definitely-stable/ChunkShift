#!/usr/bin/env bash
# From the repository root, with an absent path inside an isolated private parent.
set -eu
umask 077
data="$(dirname "$(readlink -f "$0")")"
mkdir -m 700 -- "$1"
out="$(readlink -f "$1")"
mkdir "$out/prep" "$out/fixture"
mktemp -d /dev/shm/repo-publish-007-XXXXXXXX > "$out/tmp"
export DOTNET_PROCESSOR_COUNT=1
lab=tools/repository-pack-lab
taskset -c 4 dotnet build "$lab" -c Release -m:1 --disable-build-servers
worker="$(readlink -f "$lab/bin/Release/net10.0")"
taskset -c 4 prlimit --cpu=179:180 bash "$data/compile.sh" "$worker" "$out/probe"
sha256sum "$worker"/Chunk*.dll "$out/probe"/Chunk*.dll > "$out/assemblies.sha256"
export DOTNET_TieredCompilation=0 DOTNET_GCHeapHardLimit=30000000 TMPDIR="$(cat "$out/tmp")"
pin=start
for i in 1 2 3 4 5 6
do
  step=prepare
  [ "$i" != 6 ] || step=publish
  taskset -c 4 prlimit --cpu=179:180 dotnet "$worker/ChunkShift.Repository.PackLab.dll" \
      repo-physical "$out/fixture/physical" 2099201 50000 accelerated "$step" "$pin" 360 \
      > "$out/prep/$i.json" 2> "$out/prep/$i.err"
  pin=$(python3.14 -B - "$out/prep/$i.json" "$pin" "$i" <<'PY'
import json
import sys

with open(sys.argv[1]) as source:
    r = json.load(source)
i = int(sys.argv[3]) - 1
if (r["prior"] != sys.argv[2] or r["next"] != (["prepare"] * 4 + ["publish", "append"])[i] or
        r["peakRss"] > 1 << 30 or r["prepared"] != [10, 20, 30, 40, 44, 44][i]):
    raise ValueError("Unexpected preparation receipt.")
print(r["checkpoint"])
PY
)
done

python3.14 -B "$data/measure.py" measure "$out" > "$out/measurement.log"
taskset -c 4 prlimit --cpu=179:180 --as=1073741824 python3.14 -B "$data/coverage.py" "$out" > "$out/model.json"
python3.14 -B "$data/measure.py" negative "$out" > "$out/negative.log"
PYTHONPATH="$data" python3.14 -B - "$out" > "$out/repeat.log" <<'PY'
import sys
from pathlib import Path
from measure import trial

for i, lane in enumerate(("default", "fit", "fit", "default"), 7):
    trial(Path(sys.argv[1]), "admit", lane, f"{i:02}-{lane}")
PY
python3.14 -B "$data/check.py" "$out"
rmdir "$TMPDIR"
