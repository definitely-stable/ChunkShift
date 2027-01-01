# Physical repository replay at bounded memory

This Python 3.14 standard-library tool checks a **completed** local
[repo-physical](../V1-PHYSICAL.md) fixture. It reads private, stable files on
a little-endian host. It accepts only the fixture's SHA-256, four-byte Raw,
Fixed24, no-manifest profile and its five generations. Other Repository
layouts and optional features need their own qualification.

The checker parses bytes directly from the three candidate specifications
for [packs](../../../docs/architecture/PACK-V1-CANDIDATE.md),
[direct A](../../../docs/architecture/GLOBAL-INDEX-V1-CANDIDATE.md) and
[generations](../../../docs/architecture/REPOSITORY-GENERATIONS-CANDIDATE.md).
It imports no worker code and calls no .NET or third-party decoder.

## Run

From the repository root, set `report` and `fixture` to absolute paths. Use
the saved JSON of a successful uninterrupted run or the terminal `queries`
response from split mode with `next=done`. Keep the final split receipt in
the original directory. For independent pinning, pass a trusted digest of
the **exact report bytes** with `--report-sha256 HEX`.

```sh
cd tools/repository-pack-lab
python3.14 -B -m physical_oracle verify "$report" "$fixture"
python3.14 -B -m physical_oracle plan 10000000 50000
python3.14 -B -m physical_oracle plan 100000000 50000
```

`plan` computes bounds without opening a fixture. `verify` writes a single
JSON record to stdout on success. Require exit status zero and complete
JSON. Keep stdout, stderr, runtime version, the worker and oracle revisions,
the producer report and its digest together. Never run against a live
writer. The checker rereads the final head, but cannot provide snapshot
isolation or detect coordinated rollback of all locally held evidence.

## What makes the comparison exact

1. Follow `ref-main.head` back through five authenticated generation
   records to genesis. Check sequence, parent, reserved bytes and namespace.
   G1 through G4 share the original namespace. G5 uses a new one. Check
   all root and catalog pins, including G2, which the uninterrupted worker
   only observes as an intermediate winner.
2. Independently derive PackId and block geometry from the two input sizes.
   Read each required pack under its exact expected length. Verify every
   little-endian integer in physical order, every Fixed24 field, payload,
   metadata and tail CRC32C, every sorted hash entry and the permutation of
   physical ordinals. Check the SHA-256 of every four-byte body and the
   SHA-256 of each complete serialized pack. Compare the full descriptors
   and exact sorted membership with each root. Hash the logical payload
   stream excluding the last, additional zero. Keep the root, physical
   pack digest, opaque PackId and logical digest separate.
3. G2 and G3 each prepend one authenticated single-pack L0 slot. Require
   exact equality of the inherited slot list and the correct GIC parent.
   Read those two deltas once and G1 once. Constrain each to its own
   disjoint set of packs. This also proves coverage at the intermediate
   heads. A losing writer's unreachable generation cannot select an image.
4. Read G4 and G5 independently. Check every slot range, stable order,
   SHA-256 footer and pin, sorted PackTable, descriptor use, primary key
   and sparse alternate. Derive each physical address as
   `block.start + FrameOrdinal`. Its body is the corresponding uint except
   for physical address N, which stores the second zero. Recompute the key
   from the four bytes. Compare PackOrdinal, FrameOrdinal, absolute offset,
   both lengths, CRC32C and encoding to the validated source geometry.
   The alternate must follow its primary in increasing PackId order.
5. For each of the three passes, reject a second visit to any physical
   coordinate and require N+1 occupied bits. Every admissible coordinate
   lies in [0,N]. Combined with the exact field and key checks, this proves
   both directions without relying on sampling or a multiset fingerprint.
   Additionally reconstruct the ordered 92-byte location witness for both
   G4 and G5 and check it against the worker's report.
6. Match phase pins, catalog counts, logical digest, aggregate query counts
   and reported projection. In split mode authenticate the terminal
   receipt, directory, five generation pins and ordered pack digests.
   Require a reported CRC backend compatible with the receipt. The
   accelerated option allows portable fallback on unsupported hardware.
   Earlier split process exits and superseded checkpoint files are outside
   this replay. The orchestrator must retain those responses and check
   the stage sequence. Aggregate query counts alone cannot prove which
   callbacks ran, how fast they ran or when bytes became durable.

Only the expected `.pack` inventory count is checked by listing. All
physical identities come from the deterministic source and authenticated
chain. Caller paths and the private parent must be trusted. Counts,
geometry, exact EOF, report size and input profile are checked before
unbounded wire fields can size a read. No production trust decision uses
this fixture.

## Resource model

The reader keeps one pack or one direct segment at a time, never an
array of Python objects per location. Pack validation uses at most
`ceil(capacity / 8)` bytes for its permutation. Each index pass uses
`ceil((N+1) / 8)` bytes, one bit per physical position. The three
coverage maps are used successively. Metadata includes at most 4,096
blocks, five catalogs, their bounded slot lists, one segment table and
the worker JSON. Report and split-receipt inputs each have a 512 KiB
limit. Budget the Python runtime, JSON decoding, allocator and metadata
separately from these array bounds.

The slot ceiling depends on the generation. G1 has `ceil(base / rows)`
slots. Each append contributes one delta. G4 retains unaffected stable
ranges, so the dense rebuild ceiling is insufficient for compaction.
The two deltas touch at most two merge windows. In each window the
added rows (at most 2,049 in total) and a possible one-row early cut
before the pair of zero locations fit in one additional slot of at least
4,096 rows. G4 is therefore bounded by G1 plus two slots. G5 uses
`ceil((N+1) / (rows−1))`. The read allowance charges the G3, G4 and G5
ceilings independently, including each repeated PackTable.

For capacity 50,000, the following are analytical bounds in bytes.
`plan` only evaluates the formulas. It does not show that either large
repository has been built or verified.

| Distinct | Packs | Coverage | Largest GIX | Pack reads | GIX reads, upper bound |
|---:|---:|---:|---:|---:|---:|
| 10,000,000 | 202 | 1,250,001 | 31,015,448 | 640,034,000 | 1,861,004,306 |
| 100,000,000 | 2,002 | 12,500,001 | 31,152,248 | 6,400,336,400 | 18,692,110,226 |

Metadata reads are additional. `verify` uses zero scratch file bytes. The
worker's retained files and sort runs need separate provisioning. Replay
does one linear pack pass and three linear location passes. It hashes
4 × (N+1) four-byte bodies across the Pack HashIndexes and GIX checks,
computes CRC32C in Python and hashes both full witnesses. To plan CPU,
scale a local smaller run's `cpuSeconds` by target locations divided by
the measured locations. Recheck under representative storage and load.
Wall time, CPU time and Linux peak RSS are observations of the verifier
process only.

## Tests

Use a fresh private output parent and an already built PackLab Release
DLL. A previously completed uninterrupted 4,096/1,024 fixture also works.

```sh
# From tools/repository-pack-lab
python3.14 -B -m unittest -v physical_oracle.test_oracle
out=$(mktemp -d)
dotnet bin/Release/net10.0/ChunkShift.Repository.PackLab.dll \
    repo-physical "$out/repo" 4096 1024 accelerated > "$out/run.json"
python3.14 -B -m physical_oracle.controls "$out/run.json" "$out/repo"
```

The controls copy only the small selected images into a private temporary
directory. They change bodies, metadata, ordinals, order, history and
receipt pins. Several cases recompute CRCs or propagate changed SHA-256
pins through the segment, catalog, generation, ref and worker report.
Each case must fail for the specified reason. The controls verify the
original chain again after restoring the selected head.

For the retained-tail regression, generate a fresh uninterrupted
`repo-physical` fixture with 5,461 keys and capacity 1,024. The last of
4,097 base keys is above both delta ranges. G4 must reuse its single-key
segment. Run `physical_oracle verify` and expect slot counts of 2, 3, 4,
3 and 2 across G1 through G5.
