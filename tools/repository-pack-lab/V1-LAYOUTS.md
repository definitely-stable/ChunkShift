# REPO-INDEX-005 · Repartitioning a fixed key set

Refs #145, #148. Run 010 keeps direct A, Gap32 and Fixed24. Compare
the three [grouped work lists](V1-ORDINALS.md) in the same process,
at identical queries, before and after constraining the PackIndex cache.
All changes are private to the lab.

## Corpus and checks

Use five fresh Linux x64 Release JIT workers with tiering disabled, in
the order 256, 64, 1,024, 128 and 512 packs. Each has the **same**
131,072 Raw objects, the eight-byte little-endian integers 0 through
131,071, with SHA-256 keys. Split this sequence into P contiguous equal
parts. Use the existing [scale writer](V1-SCALE.md) with profile name
`layout{P}`. Verify each numbered file with the Python decoder before
measurement. Rebuild in shuffled input order, check every column and
compare the ordered projection of every descriptor and physical frame.

Visit object numbers `(origin + 405 * i) % 131072` for i starting at zero.
Take the first Q qualifying keys. Sort keys by unsigned bytes, flip the
last bit of positions 3, 7, 11, ... and sort again. Require distinct
queries with 75% hits, no alternate locations and every pack touched.

| Workload | Q | Origin | First-byte condition | Half-budget control |
|---|---:|---:|---|---:|
| spread32 | 32,000 | 137 | any | 512 |
| stripes32 | 32,000 | 137 | byte modulo 8 is 3 or 4 | 1,024 |
| spread48 | 48,000 | 701 | any | 64 |

Compare SHA-256 over all query keys and over (key, one-byte hit flag)
in query order against Python and across all P. Suite code 2 is fixed.
Check the full physical output (including misses, PackId, ordinal and
coordinates) against the decoded oracle **within each layout**. Require
distinct physical projections between layouts. Verify every B group
end against A, and the histogram of group sizes in PackId order against
Python. Each worker also checks 108 Gap32 dictionary cases, sparse
grouping for each layout and compact fallback at 65,537 physical outputs.

This design addresses the change of query sample in runs 005–009.
The new, smaller corpus allows real repartitioning in a short study.
It changes density and CPU locality relative to the 1M fixture. Varying
P changes the pack table, group geometry, per-pack overhead and frame
order together. A fresh worker for each P also leaves host noise in
cross-P comparisons. The three half-budget controls sample specific
workloads and cannot isolate a pack-count effect.

## Execution

Use four reusable probes with the same queries and independent output.

| Mode | Work list | Lookup |
|---|---|---|
| 0 · direct A | unused | Inline coordinates |
| 1 · fused B0 | Int32 position | Load ordinal by row during resolution |
| 2 · B1 | Int32 ordinal + Int32 position | Load during grouping |
| 3 · B2 | UInt16 ordinal + UInt16 position | Load during grouping, guarded fallback |

B performs a full key and PackId check at every frame lookup. Record
one warmup (0132), then eight blocks (0132, 1203, 2310, 3021, 1203,
2310, 3021, 0132). Each four-block cycle balances slot and immediate
predecessor within blocks. The shift in cycle two balances slot within
each parity. Retain all calls. Exclude warmup from decision statistics.

Each B owns a separate byte-limited [LRU](V1-CACHE.md), persistent
through warmup and the eight calls. For all 15 workloads prime and
hold every index. Release those caches before testing partial residency.

At the three indicated controls prime the lower half of the ordinal
table at exactly half the full budget. Run both policies with separate
caches. Interleave them by block, LRU first at warmup and blocks 0, 1,
4 and 5, resident first at 2, 3, 6 and 7. Both start block 0 with the
upper half after warmup. Ascending LRU then misses on each visit.
Resident-first consumes existing groups before admitting missing ones.
Its initial half alternates, upper at even blocks, lower at odd blocks.
Both policies must agree on every physical answer. Replay every step
independently in Python, including warmup, counters, evictions, peak
bytes, peak open sources and the complete LRU interval. Measure the
effect on full lookup time as well as the expected open count.

## Accounting and decision

Use integer Stopwatch ticks for search, grouping and resolution with
output, with all three stages included in total. Exclude construction,
reset, priming, projection and verification. Record actual array lengths,
constructor allocation, and the resident-first extra buffer of 4P bytes.
The general probe also reserves the unused list and groups for A.
Record thread allocations for synchronous calls, and process-wide
managed allocation deltas for every call, including asynchronous reads.
The latter include runtime activity. Neither measures RSS.

Each index charges 168 + 64 × frames bytes. Logical bytes opened are 168 + 60 × frames.
An already primed local filesystem, shared GC, open streams, other
probes, columns and query arrays lie outside the cache budget. Use a
descriptor limit above 3,072 plus normal runtime overhead. No network,
cold-device, remote backend or payload throughput is measured.

Pair complete calls by workload, policy and block. Divide B0 time by
B1 or B2 time, compare each B against A and also B1 against B2. For
scheduling divide ascending time by resident-first time within each B.
Report medians of paired ratios, ranges and win counts. A candidate
passes a cell at median speedup ≥1.10 with ≥7/8 wins. Apply the same
test in reverse for a loss. Other cases remain unresolved. Require a
majority of wins separately in each of the three warm families (five
widths each) and both partial families (three workloads each), with
no losses, before pursuing a replacement list. For resident-first,
require fewer opens and logical bytes in all nine comparisons, a
majority of time wins per B and no losses to prefer it for this trace.
This directional screen alone cannot establish a production policy.

## Reproduce

Use a clean checkout, .NET 10 and Python 3.14. A new measurement
requires a fresh directory. The offline audit only needs the checkout.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
dest=$(mktemp -d)
python3.14 -B "$lab/v1_layouts.py" "$dest/layouts"
python3.14 -B "$lab/v1_layouts.py" "$dest/layouts" --audit
```
