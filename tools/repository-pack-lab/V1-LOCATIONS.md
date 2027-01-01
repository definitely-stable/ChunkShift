# REPO-INDEX-003 · First E3 comparison

Refs #145, #144. This lab study consumes the current Fixed24 candidate
as an input. It introduces no segment format, catalog, published API or
production index. One verified set is one suite-homogeneous partition.
There is no generation resolution or primary-copy policy.

## Hypothesis and decision rule

Storing only pack and frame ordinals should reduce resident column bytes.
Resolving complete locations may cost more when indexes are absent,
especially with many packs per batch. Count both the columns and the
metadata needed to serve the request. Report all four paired samples
and their ranges. Reject the run on any source projection, logical key,
physical copy, ordering, count or index-accounting mismatch. In particular,
a miss opens no pack, a two-copy hit opens both, and an empty cache
opens each touched pack exactly once.

At each valid point, compare bytes saved in columns with metadata array
bytes retained after a fill. A positive difference favors B on this narrow
memory measure. Report absolute times, with no speed or tail threshold.
Keep the architecture decision deferred regardless of the result. A
short single-host run cannot establish a production cache or latency policy.

## Paired controls

Each candidate uses the same managed arrays of sorted 32-byte ChunkIds,
a shared descriptor table, UInt32 PackOrdinal and UInt32 FrameOrdinal
per physical location. Each extra location uses one more UInt32 referencing
a primary key ordinal in a sparse, sorted list. Entries in a group follow
PackId byte order. No lookup result drops an alternative. The column byte
counts are actual element strides times counts. They exclude array headers,
referenced objects, scratch, source, output and allocator overhead.

- **A, direct.** Add a managed struct of offset, raw and stored lengths,
  CRC32C and encoding per physical location. Include FrameOrdinal for
  identical full results. Its size includes alignment. This is one
  complete direct representation, without a minimal-width claim.
- **B, indirect.** Access only the common columns. Load the indicated
  PackIndex and check both the pack and full key at the stored ordinal.
  A cold metadata cache uses a counting sort by PackOrdinal with scatter
  back to query order. Each PackIndex uses an actual read-only mapped
  view and the normal structural reader. Keep views leased through the
  warm run. The verified, immutable input was checked before timing.
- The E3 offset-only proposal assumes additional metadata at the payload
  offset. Fixed24 has no inline header and permits shared offsets after
  empty Raw frames. Defer a disambiguated alternative.

For P distinct touched packs with N total frames, the current reader's
three logical ranges (tail, header, index) represent 3P requests and
168P + 60N bytes before any coalescing or short reads. Its arrays also
keep a 4N inverse. Check 168P + 64N against actual PackIndex.MetadataBytes.
The request model excludes payload and segment reads. It estimates neither
network latency nor system calls. A and warm B require zero additional
PackIndex ranges. The segment columns are resident managed arrays.
Only pack views are mapped. The local filesystem has been primed.

## Reproduction and queries

From a clean checkout, on Linux x64 with .NET 10 and Python 3.14, allow
at least 1,024 pack views plus ordinary process descriptors. Use a fresh
private output directory. Reuse an existing [scale run](V1-SCALE.md) by
supplying its unmodified directory to `--scale`.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
root=$(mktemp -d)
python3.14 -B "$lab/v1_scale.py" "$root/scale"
python3.14 -B "$lab/v1_locations.py" "$root/locations" --scale "$root/scale"
python3.14 -B "$lab/v1_locations.py" "$root/locations" --audit
```

Run single, many, blake, mixed and ceiling serially. For each, the Python
oracle regenerates request keys from logical bytes and independently
verifies the files. A fresh JIT worker (tiering off) verifies the same
source in shuffled order against the saved scale digest, constructs the
columns once and checks a bijection of physical locations. Build time
and allocations cover shared construction with A's extra column. The
worker checks that the same ChunkId under the other suite misses.

- Point hit uses ordinal 1 of file 0. Flip the last bit for a near miss.
  With extra copies, also query ordinal 0 of file 0.
- Take the first 1,000 or 10,000 distinct keys in frame ordinal then
  numeric file order. Omit 10,000 for blake. Sort by all 32 bytes and
  flip the last bit of every fourth key (zero-based positions 3, 7, ...).
  Sort again. Require exactly 75% hits and no repeated queries.
- One query uses binary search. Longer batches merge sorted unique
  requests with sorted keys and sparse parents. Query preparation, result
  checks, output buffer allocation and cache disposal are untimed.
- For each workload discard one full warmup. Repeat four times. First
  time B filling an empty cache once, including grouping, mapping and
  validation. Then time A and cached B in alternating AB, BA, BA, AB order,
  each writing all results in query order. Each warm time is the mean
  of 4,096 repeats of one point or two repeats of the full sorted batch.
  The last result of each block must agree with the empty-cache result.
- Hash each ordered response as SHA-256 over each query's LE16 suite,
  32-byte ChunkId, LE32 copy count and then every copy's 32-byte PackId,
  ordinal, offset, raw and stored lengths, CRC and encoding as
  LE32/64/32/32/32/16. Compare with Python including all misses.
  A saved-run audit checks projections, dimensions, scenarios, block
  order and counters without opening the original files.
