# REPO-INDEX-001 · PHastR, PtrHash and compressed values

**Planning review · 2026-12-30 · #145 E1 · PLANNED**

Include PHastR in the point lookup comparison alongside PtrHash.
Keep sorted keys, fanout and sorted BatchLocate as controls. Defer a
Consensus-CSF prototype until measured distributions offer meaningful
headroom over a packed column. The studies solve different problems.
Neither implementation was benchmarked in ChunkShift. The paper
numbers below describe the authors' programs. Only the fixture
histograms and our existing index measurements come from this project.

## What must remain exact

[RFC-0001 §12.4](../architecture/RFC-0001-target-architecture-2026.md#124-global-index)
requires bounded immutable sorted segments, a pack table, exact lookup,
efficient ordered batches and sparse alternative locations. Keep the
[direct A baseline](results/REPO-INDEX-003-EVIDENCE-20261230-001.md).
Store one accelerator entry per **distinct** logical key in its suite.
Validate all location rows separately. Preserve metadata-only compaction
and the ability to recreate the segment from verified immutable packs.

1. Pin a generation, determine relevant overlapping and partitioned
   segments, check the suite and handle an empty segment directly.
2. Within a verified segment, an MPHF yields a candidate slot. For a
   conventional unordered MPHF, map it to sorted rank and check bounds
   before indexing. A slot in range proves nothing about membership.
3. Require equality of all 32 bytes at that rank. An unrelated key can
   map to a valid slot. On a miss continue with other eligible segments.
   Return all live locations under the generation rules for a hit.
   An invalid accelerator or out-of-range mapping must cause rejection
   or fallback to the verified sorted path. It cannot certify absence.
4. Bind the optional structure to the exact segment, suite, key count,
   construction parameters and format version. Verify every member's
   mapping before admitting it. Discard and rebuild on validation or
   construction failure. Bound memory, attempts and temporary storage.
   A secondary 64-bit implementation hash never replaces the identity.
   Deduplicate by full key, preserving copies before construction.

A constant-time candidate within one resident segment says little about
routing across overlapping L0 segments, ordering results, retrieving
metadata, resolving multiple locations or fetching pages. PHastR can
also visit additional levels. A direct lookup still needs all physical
coordinates. B must resolve a FrameOrdinal through a pack index. A
compressed pair of pack number and encoding alone cannot supply either
complete answer.

## PHastR is a credible E1 candidate

Sebastiano Vigna, [PHastR, v4](https://arxiv.org/abs/2610.17833v4),
13 October, revised 17 November 2026. See [§§3, 5–7, Tables 3 and 6](https://arxiv.org/pdf/2610.17833v4).
Several layouts and bit-parallel rotations test multiple placements at
once. This reduces self-collisions *within a bucket during construction*.
Buckets without a placement move to another level. About 0.51% of keys
move off level one in the highlighted configuration. This percentage
measures extra work, with no membership or identity guarantee. The
internal remapping of later levels fills holes in slot space. It does
not supply lexicographic ranks.

Author measurements on **1 billion** distinct 64-bit integers.

| Configuration | bits/key | Build ns/key, 1 thread | 8 threads | Point ns |
|---|---:|---:|---:|---:|
| PHastR, S=8, L=1024, λ=4.25 | 1.942 | 42 | 6.2 | 15.4 |
| PHastR, S=8, L=1024, λ=4.5 | 1.902 | 38 | 5.9 | 16.9 |
| PtrHash default, λ=3 | 2.990 | 405 | 399.8 | 16.5 |
| PtrHash compact, λ=3.9 | 2.143 | 125 | 23.8 | 29.3 |

- The first row saves 6.7% in point time vs default and 47.4% vs
  compact. At λ=4.5 the smaller PHastR is slower than default.
  The abstract's 34% point-time saving uses PHast+ wrap δ=7.
  One billion keys save 131 MB or 25.125 MB respectively **between
  MPHF implementations**, before the exact data and sorted-rank map.
- Rust native code, AMD EPYC 9R45 and GxHash. The billion-key build
  was timed once per configuration. The default PtrHash run used a
  single part and effectively serial construction. Compact scales.
  Query medians cover nine rounds of two million consecutive members,
  one at a time. The paper explicitly leaves out PtrHash's streaming
  prefetch. Misses, 256-bit IDs, mapped segments, production grouping,
  sorted-batch performance and NativeAOT require separate evidence.
- At eight threads the author's in-memory PHastR build reached 10.6
  extra bytes/key RSS, excluding keys. Table 6 has no PtrHash RSS
  measurement. The §6 offline demonstration built **10¹²** integers
  with 48 threads in 9.3 h, 463 GB peak RSS and 16 TB temporary files.
  The loaded function took 48.5 ns/query. The paper demonstrates one
  trillion. Extrapolation beyond that remains unverified here.

## Consensus-CSF addresses the value column

Dominik Rosch and Jonatan Ziegler, [Consensus for Compressed Static
Functions, v1](https://arxiv.org/abs/2609.39557v1), 30 September 2026.
See [Definition 1, Theorem 2, §§5–6 and Table 2](https://arxiv.org/pdf/2609.39557v1).
A compressed static function retrieves a single value for a member.
It may return an arbitrary value for an absent key. Exact membership
must be established before acting on the decoded value. A dictionary
over distinct IDs also needs a deterministic primary row and a separate
path for copies.

The theorem concerns expected space close to the zero-order empirical
entropy of **values**. At fixed alphabet and information bounds,
nH₀(1+δ) space trades against expected construction time
n·exp(Õ(√(1/δ))). There are additional terms and restrictions on δ.
The model grants independent uniform seeded hashing in constant time
at zero storage cost. A growing alphabet of pack numbers or pairs
needs a fresh analysis. The Rust implementation changes the insertion
rules and omits the theoretical fallback. The authors explicitly flag
the theory/practice gap.

Author measurements on **10 million synthetic keys**, Intel Xeon Gold
6314U. Time per key. Configuration C has D=16.

| Distribution | H₀ | CSF | bits | Build µs | Query ns |
|---|---:|---|---:|---:|---:|
| Uniform, 23 values | 4.52 | Consensus C | 5.80 | 48.9 | 76.1 |
| Uniform, 23 values | 4.52 | BuRR | 4.63 | 1.2 | 102.9 |
| Bernoulli 0.1 | 0.47 | Consensus C | 0.54 | 13.0 | 50.3 |
| Bernoulli 0.1 | 0.47 | BuRR | 0.52 | 0.3 | 73.8 |

A rank-indexed 5-bit array already represents 23 values once exact rank
is known. The paper does not test 1,024 pack numbers. For encoding,
also compare a per-segment constant, a 1-bit column and sparse
exceptions. The table shows a real query/build tradeoff against BuRR.
The two papers use different CPUs and inputs. Their nanoseconds cannot
be combined into an end-to-end forecast.

## How much information is actually present?

Compute H₀ = Σ p(v)·log₂(1/p(v)) from the [scale fixture](../../tools/repository-pack-lab/V1-SCALE.md).
Each row reports bits per represented location. The zero-cost encoding
case assumes a segment-level constant flag. In mixed, first means
the row in canonical PackId order, with no placement preference.

| Fixture and population | Rows | zstd | H(pack) | H(encoding) | H(pair) |
|---|---:|---:|---:|---:|---:|
| ceiling, all | 1,000,000 | 0 | 9.999999814 | 0 | 9.999999814 |
| mixed, first | 57,600 | 3,100 | 6.991076 | 0.302405 | 7.185345 |
| mixed, additional | 6,400 | 3,300 | 6.000000 | 0.999295 | 6.000000 |
| mixed, all physical | 64,000 | 6,400 | 7.000000 | 0.468996 | 7.360964 |

Ceiling has 576 packs of 977 rows and 448 of 976. The gap between a
10-bit column and nH₀ for pack ordinals is less than **one bit over
the entire million**. The all-Raw column has constant encoding. In
mixed, 6,400 distinct keys each have two locations and encodings. The
all-physical histogram cannot define a single-valued function on IDs.
The primary pair's entropy leaves about 0.815 bits/primary relative to
a 7+1 bit array, before any construction or retrieval overhead. Even
this input gives little incentive to use a second key-indexed function
once sorted rank is known. Stronger skew in real segments could change
the conclusion.

The [calculator](../../tools/repository-pack-lab/v1_index_space.py)
derives these figures from the known geometry. The optional verification
also reproduced the mixed histograms from decoded packs and checked
the original map digest. The [threshold run](results/REPO-INDEX-005-EVIDENCE-20261230-002.md)
checked ceiling's full keys and geometry. Use Python 3.14 from the root.

```bash
python3.14 -B tools/repository-pack-lab/v1_index_space.py
# With the private scale directory from V1-SCALE.md
python3.14 -B tools/repository-pack-lab/v1_index_space.py --verify-mixed "$root/scale"
```

## Array-body projection, decimal GB

Use 100 or 1,000 independent segments of one million unique keys each,
with 1,024 pack numbers local to each. This models the ceiling geometry.
Real range partitioning can distribute packs across many segments and
change both the pack count and the histogram. No 100M or 1B run took
place in this study.

- A uses 32 bytes of exact ID, 4 each for PackOrdinal and FrameOrdinal,
  and 24 for coordinates. B uses the first 40 bytes. Neither stores
  a full PackId in every row. Encoding already lives outside B.
- Packed replaces the 4-byte PackOrdinal and, for A only, the 2-byte
  encoding with a 10-bit ordinal and constant encoding. Carry the
  remaining bytes unchanged. This assumes split columns. Merely deleting
  the encoding field from the current aligned structure would leave a
  24-byte stride. With that stride, A packed is 61.25 GB at 1B, or
  65.49275 GB with PHastR and the 32-bit map.
- Add 1.942/8 bytes per key **as a sensitivity assumption**. This rate
  comes from a single billion-key MPHF. A million-key segment can have
  a different cost. A direct slot-to-rank array needs 20 packed bits per
  key for this segment size, or 32 bits for the simple UInt32 control.
  Both are layout choices. Reordering keys into arbitrary slot order
  would give up sorted merge, or require another ordered access path.

| Keys | Mode | Current | Packed | Packed + PHastR + 20-bit rank | Packed + PHastR + UInt32 rank |
|---:|---|---:|---:|---:|---:|
| 100M | A | 6.400 | 5.925 | 6.199275 | 6.349275 |
| 100M | B | 4.000 | 3.725 | 3.999275 | 4.149275 |
| 1B | A | 64.000 | 59.250 | 61.992750 | 63.492750 |
| 1B | B | 40.000 | 37.250 | 39.992750 | 41.492750 |

At 1B the exact key column alone occupies 32 GB. The 20-bit mapping
leaves B only 7,250 bytes of headroom per segment versus current B.
B breaks even at an accelerator cost of 2 bits/key under these
assumptions. The UInt32 version grows B. The table excludes pack
tables, headers, alignment outside these rows, builder scratch, caches,
filters, additional locations, page rounding and replicas. It predicts
neither resident memory nor page faults. A smaller mapped file can still
require more random page reads for seeds, rank, key and value. For
example, the [E3 cache measurements](results/REPO-INDEX-003-EVIDENCE-20261230-002.md)
show why B's pack indexes must be budgeted separately.

## Proposed order of work for #145

1. Measure sorted binary, 8/12/16-bit fanout, sampled fences and
   interpolation on identical verified rows. Retain sorted merge, sparse
   gallop and the bounded scan comparator for BatchLocate. Measure all-hit,
   mixed and absent keys and different locality patterns.
2. Compare PtrHash default and compact, PHastR and practical PHOBIC/PTHash
   controls. Use the same key adapter, account separately for hashing,
   streaming prefetch, remapping, validation and amplification from
   alternative locations. Include construction time, peak RSS, temporary
   bytes, retries and import validation. Require reproducible rebuilds,
   exact positive and negative answers and a tested sorted fallback.
3. Separately compare fixed-width and packed columns by rank. Measure
   per-segment joint histograms and count both primary and extra rows.
   Consider Consensus-CSF alongside BuRR only for distributions with
   demonstrable savings over the simpler representations. Run an
   accelerator-only, packing-only and combined comparison to attribute
   costs. A CSF does not require PHastR as a prerequisite.
4. Require 1k/10k/1M BatchLocate, point lookups, cold and warm mmap,
   logical reads, actual faults, cache charge and NativeAOT evidence
   before adoption. Test a bounded managed query path with a validated
   import or builder, including non-native fallbacks. Start with 1M
   segments, then qualify larger real sets separately. Do not select
   from isolated point latency or projected file bytes.

The review changes the candidate list only. No package dependency,
index format, Pack v1 decision, persistence contract or shipping default
changes here.
