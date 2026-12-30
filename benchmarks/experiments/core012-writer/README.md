# CORE011-CSM-004 · CSM writer experiment

This is an isolated experiment for the CSM v1 writer. The reader decision,
golden vectors and production code remain unchanged in this checkout. Only
apply a single experimental patch per disposable copy. The harness directly
uses the real internal CsmEncoderSession via the existing benchmark assembly
name. It has no additional package dependencies.

## Variants

- A uses the original three per-session arrays on engineering revision
  `4a7ffea36137d0c04a7ebb6372f7ecfded7e7b8c`.
- `B.patch` changes one file. It stages IDs and lengths in a single owned
  CBLK buffer, packs the active lengths in place for a partial block and
  clears just the header and prefix before writing. The occupied length
  determines the CRC and output slice. Its full capacity stays at 4096.
  The original output write still completes before reuse.
- `C.patch` applies directly to A. It allocates a 64-entry buffer on the
  first valid append. On entry 65 it copies the active IDs and lengths to
  their positions in a 4096-entry buffer that it keeps through subsequent
  blocks. Entries 64 and 65 do not trigger a write. CBLK boundaries and
  BIDX offsets follow the same rules as A and B. Use C only when short
  session frequency and GC observations justify a separate comparison.

The LF SHA-256 values of `src/ChunkShift/Manifest/CsmEncoderSession.cs` are

| Variant | SHA-256 |
| --- | --- |
| A | `3e6788ceb25996ada8f1a123bbdd7d677d97423ef668884b4527f0db5bff3c6b` |
| B | `93033c8ace71bec311c3c3fdaf8e2d5945bf1deca367c5f5f8acaa0aa2157880` |
| C | `fa681c173dcafd88987f4b3ecd84cb88920d833973c52c88433dbe94579cc8dd` |

## Build and check

Use a separate clean copy of the same source for each variant. If starting
from the base revision above, copy this directory into each at the same
relative path.
Use the same runtime and restore sources for each pair. The project is
deliberately outside the solution. In each copy run the following from the
repository root, setting `variant` to A, B or C, `tfm` to net8.0 or net10.0,
and `out` to a fresh absolute output directory per variant and TFM.
Use distinct run IDs for each invocation.

```bash
set -euo pipefail
d=benchmarks/experiments/core012-writer
if [[ "$variant" != A ]]; then
    git -c core.autocrlf=false -c core.eol=lf apply --check "$d/$variant.patch"
    git -c core.autocrlf=false -c core.eol=lf apply "$d/$variant.patch"
fi
sha256sum src/ChunkShift/Manifest/CsmEncoderSession.cs
cp "$d/WriterLab.csproj.in" "$d/WriterLab.csproj"
dotnet restore "$d"
dotnet build "$d" -c Release --no-restore
dll="$d/bin/Release/$tfm/ChunkShift.Benchmarks.dll"
mkdir -p "$out"
dotnet "$dll" inspect "$inspect_id" > "$out/inspect.jsonl"
dotnet "$dll" layout "$layout_id" > "$out/layout.jsonl"
dotnet "$dll" check "$out/check" "$check_id" > "$out/check.jsonl"
dotnet "$dll" million "$out/million" "$million_id" > "$out/million.jsonl"
```

Repeat the execution commands for the second runtime. Avoid reapplying a
patch to an already patched copy. Run the independent comparison once the
lanes have finished. Here `results` contains A, B and C directories
organized by TFM. For an A/B pilot omit C and skip the capacity check.
The checker accepts two or more directories with their adjacent JSONL
files. It compares all bytes before decoding one copy of each unique
representation using `tools/csm-fixtures/decode.py`, then checks every
pair in order, both identities, lengths, suite, profile, block count and
each C# writer report. A missing output, a mismatch or a bad verdict fails
the process. The independent pure Python BLAKE3 implementation can take
several minutes on the million-pair outputs.

```bash
python3 -B "$d/compare.py" "$results"/{A,B,C}/{net8.0,net10.0}/check
python3 -B "$d/compare.py" --million "$results"/{A,B,C}/{net8.0,net10.0}/million
python3 -B "$d/check-capacity.py" "$results"/{A,B,C}/net8.0
python3 -B "$d/check-capacity.py" "$results"/{A,B,C}/net10.0
```

## What the checks exercise

- `inspect` records element bytes of actual array fields held by a session
  at 0, 1, 64, 65, 4096, 4097, 8192 and 8193 entries. Cumulative bytes count
  distinct arrays seen. Reflection and the diagnostic references are
  confined to this process. These counts exclude array headers, other
  objects and transient allocations. The 85,000-byte column uses payload
  size only. It is an indicator of large arrays. `check-capacity.py`
  checks all 24 snapshots per TFM and equal CBLK layout digests. It expects
  294,956 active bytes on A and 147,500 on B. On C it expects zero at open,
  2,348 at 1–64 and 147,500 from entry 65, with 149,848 cumulative bytes
  after growth even across multiple full blocks.
- `layout` checks every occupancy 1 through 4096 both on a fresh session
  and after a full block. It verifies all entries, little-endian lengths,
  reserved bytes, offsets, CRC and exact CBLK size. Compare the resulting
  BlockBytesSha256 across lanes. The C# checker uses the library CRC. The
  separate Python check supplies a second implementation for full files.
- `check` emits 72 actual CSMs across 18 edge counts, two suites and BIDX
  on/off. It streams the files back through ManifestReader and checks
  entries and totals. Six suspended writes exercise success, failure and
  cancellation, both on Append and Complete. The growth checks add 15
  suspended writes at 64, 65, 4160, 4161 and 8192 entries. They check the
  exact write size, pending buffer lifetime and absence of early or extra
  writes. State checks include zero length at entry 1 and 65, double
  completion, disposal and caller-owned output.
- `million` emits four CSMs with one million pairs each and repeats the
  full read-back checks. Allow about 144 MB per lane on disk. Neither this
  command nor `check` creates a payload of the declared logical length.

All synthetic cases use the same prebuilt period of 8193 pairs. At index
`i` in that period, ID bytes 0–3 are `LE32(i + 1)` and bytes `j` from 4
through 31 are `(37i + 71j + 17) mod 256`. The length is
`0x01020304 + 7919i`, exercising multi-byte LE values and offsets beyond
4 GiB. The synthetic identities serve the encoder contract. No claim is
made that the pairs came from a valid CDC scan.

## Ready-pair cost

Run this mode separately after correctness checks, following the registered
paired protocol. The following example uses four warmup and four timed
sessions in one process. Its arguments are count, suite (`blake3` or
`sha256`), BIDX (0 or 1), timed sessions and RunId.

```bash
dotnet "$dll" measure 1000000 blake3 1 4 "$run_id"
```

The input ring and a fixed destination window are created before timing.
Each output write is consumed with one bounded copy. Warmup repeats
`min(8, sessions)` times, followed by forced collections. Every timed
session must match the warmup identities, lengths and write count. The
report records aggregate wall time, process CPU, process allocations and
memory snapshots before, after and following 1000 ms of idle time. Last
GC LOH size is a snapshot from the latest collection. Divide allocations
by timed sessions for B/op. These sessions share one process and constitute
one observation. Compare with full CreateAsync separately before making a
product decision.

## Matching the ready records with full Create

The `matched` command scans an actual memory input, creates a reference
manifest and re-encodes the same ordered records. It verifies both complete
byte streams, result fields, write counts and a read-back before either
timed path. It uses the same fixed window and input on both paths. The
input, scanned pairs and warm-up stay outside the measured interval.

Generate the two inputs in a new scratch directory. Keep them out of Git.

```bash
python3 - "$out" <<'PY'
import hashlib, pathlib, sys
root = pathlib.Path(sys.argv[1])
for size, expected in (
    (1, "da67605061a0dff7bfd2342c15e539e65a2cf27e73285e5153217e6438939a9f"),
    (384, "2a171e47c21e5a8c69a6b06e1079a2bf51579f81655123e1a2bf35a01857ad9e"),
):
    digest = hashlib.sha256()
    with (root / f"seq-{size}.bin").open("xb") as file:
        for i in range(size):
            block = hashlib.shake_256(f"ChunkShift-core012/{i}".encode()).digest(1 << 20)
            file.write(block)
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError(f"input mismatch at {size} MiB")
PY
dotnet "$dll" matched "$out/seq-1.bin" ready blake3 1 0 "$pilot_id"
dotnet "$dll" matched "$out/seq-384.bin" create sha256 0 0 "$large_pilot_id"
```

Zero sessions requests just the witness. Check A/B/C for each file, TFM,
suite and index setting before collecting costs. For 1 MiB use 8,192
sessions of `ready` or 512 of `create`. For 384 MiB use 512 or two
respectively. Run a fresh process for every cell. Compare costs per
session in ten blocks of ready A/B/C then Create A/B/C, reversing the
entire order on odd blocks. The two paths have separate timings. Their
difference does not measure a specific subroutine in Create.
