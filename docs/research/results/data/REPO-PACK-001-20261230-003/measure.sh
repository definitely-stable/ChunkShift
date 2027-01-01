#!/usr/bin/env bash
# Run in the staging directory populated as described in the evidence record.
set -euo pipefail
export DOTNET_TieredCompilation=0
app=ChunkShift.Repository.PackV1Bench.dll
test ! -e results.tsv
sha256sum base/{ChunkShift*,Blake3,ZstdSharp}.dll new/ChunkShift.Repository.dll data/*/*.pack > inputs.sha256
for f in "$app" ChunkShift.dll Blake3.dll ZstdSharp.dll; do cmp "base/$f" "new/$f"; done
measure(){
    local mode=v1
    if [[ $3 == *-p0 ]]; then mode=p0; fi
    local stamp
    stamp=$(date -u +%FT%TZ)
    dotnet "$2/$app" "$mode" "data/$3" 3 |
        awk -v prefix="$1 $stamp $2 $3" '{print prefix,$0}' >>results.tsv
}
for name in dense-blake3 dense-sha256; do
    measure 1 base "$name-p0"
    measure 1 base "$name-raw"
    measure 1 new "$name-raw"
done
measure 1 base tiny-final-blake3-z3
measure 1 new tiny-final-blake3-z3
measure 2 new tiny-final-blake3-z3
measure 2 base tiny-final-blake3-z3
for name in dense-sha256 dense-blake3; do
    measure 2 new "$name-raw"
    measure 2 base "$name-raw"
    measure 2 base "$name-p0"
done
sha256sum --check --quiet inputs.sha256
path=$PWD/data/dense-blake3-raw
strace -f -qq -y -s 0 -o reads.log -e trace=openat,openat2,pread64,fstat,newfstatat,statx \
    -P "$path/0.pack" -P "$path/1.pack" dotnet "new/$app" v1 "$path" 1 >trace-witness.txt
wc -l results.tsv reads.log
