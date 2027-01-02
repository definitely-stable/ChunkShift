# Pack v1 candidate oracle

Refs #144. [PACK-V1-CANDIDATE](../../docs/architecture/PACK-V1-CANDIDATE.md)
defines the wire format. The existing P0 verifier and its tests still describe
the provisional raw layout. Neither reader recognizes the other namespace.

## Read and rebuild

Use Python 3.14 with the standard library `compression.zstd` module.
The independent Python decoder computes the logical hash of every frame
using `hashlib.sha256` or the project's
[pure Python BLAKE3 implementation](../csm-fixtures/blake3_reference.py).
There is no CRC-only fallback. Run from the repository root in Bash.

```bash
lab=tools/repository-pack-lab
python3.14 -B -c "from compression import zstd; print(zstd.zstd_version_info)"
python3.14 -B tools/csm-fixtures/blake3_reference.py
python3.14 -B "$lab/v1_pack_verifier.py" verify a.pack
python3.14 -B "$lab/v1_pack_verifier.py" export a.pack > a.raw
python3.14 -B "$lab/v1_pack_verifier.py" rebuild a.pack b.pack
```

- `verify` reports the observed PackId, PackDigest, suite, physical length
  and physical-order frame map as JSON. For comparison with an independently
  trusted descriptor, call `verify(stream, expected=Descriptor(...))` in Python.
  It checks the ID, exact SHA-256, suite, length and count. The returned
  object records this comparison in `matched_expected_descriptor`.
- `export` writes the concatenated logical bytes of the frames in physical
  order. Repeated occurrences from ingest are outside the pack. An empty
  object contributes no output bytes. Decoded bytes go to a private temporary
  file until every frame and the descriptor have passed. Redirect stdout only
  to a new disposable file and check the exit code. This tool provides no
  atomic publication contract for the output sink.
- `rebuild` processes only explicitly named stable files. Its JSON
  `candidates` array is sorted by PackId then each frame array is ordered by
  ordinal. Every physical alternative survives. Repeated PackIds, conflicting
  lengths under one (suite, ChunkId), invalid packs and over-budget sets fail
  the whole operation. Observing internally consistent candidates establishes
  neither provenance nor active membership.

Use exclusively controlled, immutable inputs throughout an operation.
The verifier opens the last 104 bytes, header and index, checks metadata and
derives geometry from actual length with arbitrary-precision integers. It
then verifies the payload once. The SHA-256 includes the exact metadata
bytes used in the checks. The short-read loop requests at most 64 KiB.

Default Python limits are operational. One pack may use 256 MiB physical,
65,536 frames, 8 MiB wire index, 16 MiB per stored frame, 16 MiB per raw
frame and 512 MiB total raw. Reusable payload scratch is the maximum stored
size plus maximum compressed frame output, capped at 32 MiB. A fresh decoder
per compressed frame enforces a 1 MiB window, optional checksum and exact
EOF with empty `unused_data`. Feeding individual blocks caps each decoded
block at the lesser of the window, 128 KiB and remaining output, with one
extra byte to detect excess. This catches a malformed compressed block even
when a whole-frame decode would return the advertised total size. Scratch
excludes Python object overhead, capped index and frame metadata, the
decoder's internal state, block output, file buffers and optional export
temporary disk space up to total raw. Rebuild keeps a bounded in-memory
snapshot and uses a separate cap of 256 packs, 4 GiB physical, 16 MiB index,
262,144 locations and 4 GiB total raw. The Python `Limits` and
`RebuildLimits` parameters allow smaller operating budgets.

`v1_zstd_window.py` checks every compressed block, including frames that
fit entirely in their window. It checks reserved sequence mode bits, FSE
table descriptions, repeat table availability and exact sequence bitstream
consumption. RFC 8878 §4.1.1 requires two or more symbols with nonzero
probability per transmitted FSE table. A rare weight of −1 counts as one.
RLE mode can transmit a single symbol. A table with two symbols is legal
even when the sequence actually uses only one of them.

The checker skips literal contents and length values. It retains up to 512,
256 and 512 states for literal lengths, offsets and match lengths respectively.
For FSE-coded Huffman weights it bounds the table within the declared tree
description, checks the alphabet (0–11), accuracy log (5–6) and space for
both initial states. The weight stream has its own termination rule under
RFC 8878 §4.2.1.2. `compression.zstd` handles that rule and all content decoding.

A successful decode can miss an out-of-window reference to an earlier
block. The checker compares explicit match distances with the window.
Repeat offsets start at 1, 4 and 8 and can only reuse or decrement an
earlier distance. These defaults fit every explicit window. For short
single-segment frames the dictionary-free decoder enforces the start of
the frame as the history boundary. The candidate accepts equality
at the window limit, following the [Zstandard format clarification](
https://github.com/facebook/zstd/commit/2758952e767889fe04600b7e9a3daf157f41cf7a)
and actual encoder output. RFC 8878 §3.1.1.4 uses stricter wording.

## Independent fixtures and differential checks

```bash
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_vectors.py" --verify
python3.14 -B -m unittest discover -s "$lab" -p 'test_*.py' -v
dotnet build "$lab/ChunkShift.Repository.PackLab.csproj" -c Release
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
python3.14 -B "$lab/v1_matrix.py" "$dll"
work=$(mktemp -d)
dotnet "$dll" v1-emit "$work/emitted.json"
dotnet "$dll" v1-reproduce "$lab/v1-vectors/vectors.json" "$work/reproduced.json"
python3.14 -B "$lab/v1_differential.py" --seed 144 --cases 500 --all-cuts \
  --examples "$work/emitted.json" --reproduced "$work/reproduced.json" \
  --verifier dotnet "$dll" v1-verify-lines
```

`v1_vectors.py --verify` byte-compares regenerated JSON without writing.
The encoder builds each section from original logical bytes and fixed
stored bytes, using a bitwise CRC separate from the decoder's table.
The raw `abc` checkpoint pins the external full-image digest.
`--write` replaces the fixtures and is only for a separately reviewed
contract change. Negative images can have valid physical CRCs and a
matching `sha256OfSuppliedImage`. Their expected result is still REJECT.

`v1_matrix.py` generates a separate transient matrix using libzstd, with
and without content checksums, requested window logs 10/11/14/18/20,
lengths from 0 to 1 MiB + 1 and transitions at the FCS and block boundaries.
The matrix includes maximum-size RLE runs interleaved with empty raw
blocks. It preserves actual compressed blocks while widening FCS or varying
the explicit window mantissa on selected frames. The matrix checks C#
acceptance and complete metadata against the Python oracle. It checks
byte-for-byte C# writer reproduction except for the reader-only optional
hints. In the reverse direction, all six `v1-emit` images must export the same
logical bytes. After deleting the temporary manifest, rebuild in reverse
order must recover the full map with Raw and zstd alternatives in both suites.

The separate `distances` result checks real compressed matches in later
blocks. Both readers must accept distances of 1024 and 1152 at those exact
window sizes and reject 1025 and 1153 respectively. The tests change only
the window descriptor when narrowing the window. Block lengths remain
legal, and the original content checksum and logical hash still match.

The separate `fse` result compares 36 transient packs with independently
specified verdicts and matching physical CRCs. Both readers must accept 18
and reject 18. The C# writer must reproduce all 18 positives byte for byte.
The cases include a single-segment frame with 13 bytes of output, the three sequence
alphabets at window sizes 1024 and 1152 for the same 1027-byte output,
missing or excess sequence bits, RLE and Repeat modes, and direct and
FSE-compressed Huffman trees. Two cases assign a
nonzero probability to an unused weight of 11 (valid) or 12 (invalid).
The matrix reports a separate corpus SHA-256 and leaves the checked-in
fixtures and the codec matrix unchanged.

For a longer check of both window modes, run the following command after the build.

```bash
python3.14 -B "$lab/v1_windows.py" "$dll"
```

The original 315 profiles combine five compression levels, nine explicit
window logs and seven seeded inputs. Their output exceeds the window.
A separate `singleSegment` result covers 455 frames with the same levels
and input variants at 13 lengths from 10 bytes to 1 MiB. The compressor
receives a window log of 20 for this group. The harness checks the actual
single-segment bit of every frame. Each group starts at seed 144 and has
its own pack corpus SHA-256. The harness compares each export with the
original bytes and both readers' complete maps in batches of seven. These
transient corpora leave the 44 checked-in fixtures unchanged.

Each trusted JSON fixture file contains a nonempty `cases` array. Each case
has a unique `name`, `packHex`, `sha256OfSuppliedImage` and `fullVerify`
(`ACCEPT` or `REJECT`). A supplied `physicalBytes` must match the input.
Positive cases are independently decoded and reassembled, preserving the
actual encoded payload. For fixed PackIds and stored bytes, `--reproduced`
requires the exact name set and complete byte equality of the writer cases.
The optional-hints vector is reader-only. For different zstd encoder
policies, compare each image to its own decoded data and expected map.
Supply `--examples path/to/Pack-v1-Fixed24-examples.json` before
`--verifier` to include external examples. This file is optional.

The generator cycles through valid packs and mutation categories with
a separate deterministic PRNG for each zero-based index. It repairs outer
CRCs to reach structural, codec and logical checks. `--all-cuts` adds every
proper prefix plus a trailing byte of each positive fixture up to 1 KiB.
The last argument group starts with `--verifier`. The trusted local command
receives one JSON line per image with `packHex` and returns one line with
`fullVerify` and, on acceptance, the full digest and physical map.
Batches contain up to 512 requests. A mismatch fails with the offending
image. `--oracle-only` skips the other language and reports zero cross-checks.
The corpus fingerprint hashes each UInt64LE image length followed by its
bytes in test order. Generated compressed bytes can depend on libzstd, so
retain the printed versions and seed.

For a longer run or a single-case replay, keep `--verifier` last.

```bash
python3.14 -B "$lab/v1_differential.py" --seed 144 --cases 65536 \
  --verifier dotnet "$dll" v1-verify-lines
python3.14 -B "$lab/v1_differential.py" --seed 144 --start 123 --cases 1 \
  --verifier dotnet "$dll" v1-verify-lines
```

The golden vectors run on every invocation. Finite seeded checks do not
establish exhaustive validity or a format freeze.

### Manual long campaign and receipt

Reserve **seven unused consecutive REPO-PACK-001 serials** before
dispatching [the manual workflow](../../.github/workflows/repository-pack-v1.yml).
Supply `first_serial` from 1 through 993. The six platform and engine lanes
keep offsets 0 through 5. The Linux x64 differential job uses offset 6.
Each RunId uses its own UTC start date and the measured commit.

For attempt `A` (`GITHUB_RUN_ATTEMPT`, starting at 1), a job uses
`first_serial + 7 × (A − 1) + offset`. Each attempt reserves a complete
block within 1–999, even if only one job runs. Selecting **Re-run jobs**
authorizes use of the next block. Check previous reservations and concurrent
dispatches first. Re-run only the affected jobs when all seven numbers are
fresh. Otherwise dispatch again with a fresh range. The workflow checks
bounds. It cannot reserve numbers across independent dispatches.

For example, `first_serial=986` uses 986–992 on attempt 1. On attempt 2
the six lanes use 993–998 and the differential job uses 999. A third
attempt would exceed the limit. Keep the original artifacts, including
failures. Artifact names end in `-attempt-A`. For partial retries, record
the actual attempt and RunId of each included lane.

The `pack-v1-differential-attempt-A` artifact keeps `start.json` with the
RunId, dispatch, attempt, clean head, runtime and hardware. Replay derives
the serial from the recorded inputs and matches the attempt and RunId
against the receipt. The definition SHA-256 covers
the recursive Git tree listing of the workflow, build inputs, lab, reference
and product sources selected in [the recorder](v1_differential_record.py).
Keep the exact [job commands](../../.github/workflows/repository-pack-v1.yml)
and `dotnet.txt` with the record. The final `receipt.json` binds all seven
input files by SHA-256. It lists the SDK and installed Microsoft.NETCore.App
10.0.x versions. The separate host version can be 11.x. The differential
summary must match the recorded Python and libzstd versions.

A passing receipt requires the successful job step,
unchanged source, 44 verified vectors, 315 explicit and 455 single-segment
window profiles, and all 65,580 Python/.NET comparisons (seed 144, 65,536
generated plus 44 vectors). The 11 accepted vectors and the fixed cases
of each 41-case mutation cycle imply at least 11,204 accepts. The 33
rejected vectors and forced negative cases imply at least 49,582 rejects.
Only three categories per full cycle can go either way. The recorder
checks both bounds and the exact sum. A failed receipt or interruption
before sealing cannot qualify a campaign.

Extract the artifact **outside** a clean checkout of the measured commit.
Keep the receipt digest from the trusted job log with the artifact receipt.
From that checkout's root, substitute the actual path and digest.

```bash
python3.14 -B tools/repository-pack-lab/v1_differential_record.py verify \
    /path/to/pack-v1-differential-attempt-2 "$RECEIPT_SHA256"
```

This checks provenance, recorded corpus digests and coverage. Regenerating
the images requires a new run. Retain the raw data and independent digest
according to the [research policy](../../docs/research/README.md#raw-evidence-retention)
before CI artifacts expire.

## Local installation and real process loss

After the Release build above, run on Linux x64, Linux ARM64 or Windows x64.

```bash
python3.14 -B "$lab/v1_process.py" "$dll"
```

The controller uses a new private local directory per attempt and a fixed
301-byte Raw + zstd fixture. Each checkpoint runs once with an exception and
once with abrupt process termination (SIGKILL or TerminateProcess). For cuts
inside a write, a test sink splits the real writer's buffer and drains the
managed file buffer to expose the precise prefix. The remaining checkpoints
are in the production create, disk flush, close and no-replace installation
path. Before promotion a stopped child may leave only its private prefix.
After promotion the visible file must match the independent control read.
A fresh Python decode and a new C# process compare maps, digest and contents.
Retry tests include destination identity, collision and orphan preservation.

This qualifies local visibility for the tested process and filesystem only.
There is no simulated power loss, directory commit, deletion of a foreign
temporary file, catalog membership decision or durable ACK. R1-C remains
Authority NONE, ACK UNKNOWN, Production DEFER.

## Rebuild scale

See the [short memory and fragmentation protocol](V1-SCALE.md) for
controlled multi-pack runs and independent map comparisons.

## Location experiment

The [E3 laboratory protocol](V1-LOCATIONS.md) reuses the scale fixtures
to compare exact direct and indirect answers for #145.

The [repeated batch study](V1-CACHE.md) adds byte-limited PackIndex
reuse with direct coordinates as the baseline.

The [sparse BatchLocate study](V1-BATCH.md) compares adaptive forward
search with the original merge for direct and indirect locations.
