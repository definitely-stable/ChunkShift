# Repository research expansion — similarity, bounded execution, verification

Status: PLANNED (2026-12-05). Refs #10 #11 #133 #138 #139 #144 #145 #146 #147 #148 #151.
This is a research backlog, not an accepted format or product decision.
RFC-0001 §12 and the Repository execution roadmap remain authoritative.
R1-C recovery remains the immediate implementation gate. Independent labs
may proceed only within their existing ownership and resource limits.

## Dependency and compatibility boundary

No USearch dependency: no package, submodule, vendored code, native binding,
runtime component, required CI service or persisted SafeGraphs format.
Use its publicly documented design as prior art. A separately built external
offline comparator may be considered only by a separately frozen protocol;
it must not be required by ChunkShift builds/tests or product operation.
Prefer managed .NET 10 scalar and hardware-intrinsic implementations;
NumKong and StringZilla are reference/comparator candidates, not approved
dependencies. No CSM/CSP/profile/HashSuite/ChunkId change, public interface,
native package, GPU requirement or production default change.
Exact GlobalIndex remains authoritative for exact location lookup within a
generation; any similarity index is disposable, bounded and rebuildable.
An approximate result never proves identity, ownership, integrity, trust,
reachability or recovery authority.

## REPO-DELTA-001: gated one-hop storage experiment (#151)

Do not reopen PATCH-ENC-005 (REJECT): its H6-O CSP was 14.74% larger despite
faster Create; whole-base single contiguous dictionary oracle saved 174 B.
See [accepted negative evidence](results/PATCH-ENC-005-H6O-EVIDENCE-20261004-001.md).
Repository physical encoding is a different hypothesis and candidate universe.

| Slice | Question and admission gate |
|---|---|
| A0 | Exact finite oracle: is any locality-eligible independently decodable base worth its full delta/metadata/read cost versus best qualified raw/Zstd/dictionary encoding? Freeze source families, candidate windows, codec/options, cost vector and bounds before measurement. Enumerate every eligible base and actual encoded bytes; reconstruct and verify every accepted target. If oracle has no material headroom, STOP A1–A4. |
| A1 | Compare prior-version position, bounded recent window, Finesse-style super-features, Odess sampling, hierarchical Palantir-style filters, MinHash and binary sketches at 128/256/512 bits. Include low-similarity and repeated/random controls, matched candidate budgets, train/holdout separation. Sequence-shift voting and containment form a separate feature lane. |
| A2 | Own scalar/BitOperations.PopCount and SIMD kernels for packed-bit Hamming/Jaccard, slot-equality MinHash, batched top-k and rolling-window hashes. Compare scalar, AVX2, AVX-512 only when supported, ARM64 NEON; test ISA-disabled fallback, odd lengths, tails, ties, zero unions, overflow and deterministic rank. Inspect NumKong/StringZilla implementations and measure isolated external comparators only if reproducible. |
| A3 | Exact bounded scan versus super-feature buckets/LSH and optional own small proximity graph (only after A0/A1). USearch is prior art, not a dependency; optional external standalone comparison is neither a gate nor a runtime requirement. Compare at matched cost-oracle coverage and memory/build budget, not generic ANN QPS. |
| A4 | Locality/cost-aware selection among verified candidates. Require independently decodable full base, maximum one hop, explicit dependency and GC/repack closure. Compare primary-only, same-pack, co-fetched group and bounded extra fetch. Reject globally similar but physically expensive bases. |
| Later | DeepSketch/CARD/DCLC or other learned fingerprints only if cheap baselines leave independently quantified oracle headroom on unseen source families. Optional GPU batch scoring only after CPU attribution shows a bottleneck and hosted hardware is available; no local-PC requirement or default GPU dependency. |

A0 must preregister materiality threshold, worst-case guards, memory/CPU limits,
candidate count, corpus hashes and holdout before decision runs. Use versioned
game-like assets, application bundles, installers, VM/DB images and
incompressible negative controls. First small exhaustive cells, then bounded
larger screening; never claim an unrestricted global optimum. Compare best
non-delta physical encoding on identical inputs. Report net stored bytes
including fingerprints, dependencies, indexes and metadata, actual selected
delta bytes, oracle regret, candidate recall by useful delta savings, CPU
and elapsed ingest, peak RSS/allocations, p50/p95 random/sequential restore,
pack/range requests, fetched/logical bytes, GC/repack cost and correctness.
Freeze thresholds before holdout; no retuning after a negative result.
No new physical codec is admitted without independent bounded decode,
length and ChunkId verification, dependency reachability and fault tests.

### Sequence comparison lane

Use content-defined sampled rolling windows, exact window-hash matching
with byte verification, signed offset votes, deterministic tie rules and
bounded candidate bands. Score containment separately from set Jaccard;
MinHash slot agreement is not bitwise Hamming on the serialized hashes.
Do not use text case folding, reverse complement, alphabet classes or
biological costs on arbitrary bytes. Compare against same-position and
window-only baseline, including insert/delete, shift, repeated windows,
short tails and adversarial collisions. Query preparation once, reusable
bounded scratch per worker, batch scoring, early cutoff only with a
sound lower bound. Verify real output delta costs; no similarity as integrity.

## REPO-COMP-003: similarity-aware dictionary/group selection (#138/#146)

Separate physical compression question, after REPO-COMP-001/002 baselines
are qualified. Compare bounded locality-only grouping against content-aware
representative/hub grouping and mixed policy. Compare sequential,
cache-tiled many-to-many scoring, deterministic sample selection and bounded
arena/scratch reuse. Do not scatter target order merely to improve ratio.
Freeze training window and held-out versions; account for dictionary bytes,
fetch/cache lifetime, compression/decode cost, grouping metadata, read
amplification, copy-through repack and GC dependencies. No implicit
pack-local dictionary identity or automatic adoption. Reject if locality
or maintenance costs erase compression gains.

## REPO-INDEX-005: cache-aware batch lookup and I/O scheduling (#145/#148)

After exact segment layout and BatchLocate baseline: compare sorted merge,
prefix buckets, batched page grouping, bounded async prefetch/pipelined
RandomAccess, vectored/coalesced reads; reuse bounded buffers and scratch
across a batch. Read-only immutable segments, aligned SoA and compact
ordinals, independent shards, optional warmed/cold mmap vs explicit reads.
Coordinate REPO-INDEX-001..004 and REPO-REMOTE-001; do not duplicate
their decisions. Scale 1M/10M/100M with 1B projected or physical when
budget permits. Measure bytes/entry, peak RSS/page faults, warm/cold
p50/p95/p99, batch throughput, in-flight bounds, bytes read and open cost,
compaction/write amplification, fallback/cancellation. Exact equivalence
to independent sorted-key oracle including misses, duplicates, alternates
and corrupt metadata. No graph for exact ChunkId lookup; no weakening of
generation/ref CAS or reader pinning. io_uring/SPDK/GPU/NUMA remain
platform-specific later candidates only after managed baseline attribution.
The published index format is decided by #145, not SafeGraphs.

## REPO-VERIFY-001: concurrent publication model checking (#11/#139/#147)

After operation-specific recovery contract and before concurrent publication
promotion, explore bounded interleavings of two writers, pinned reader,
compactor/GC and ref CAS. Use Spin/Promela as an optional research tool,
or equivalent reproducible explicit-state checker, with separately written
oracle, canonical shortest counterexamples and exact model/version hashes.
Check atomic generation visibility, CAS loser rebasing, reader/writer
retention, no deletion of last reachable valid representation, lease epoch
and stale-token denial, cancellation/stop and idempotent recovery.
Include mutation controls that break each invariant and show a shortest
witness; document fairness, bounds, overflow and state-space reduction.
USearch's watermark/gate/shard-generation and arena lifetime models are
inspiration, not evidence for ChunkShift. GenMC's C++ memory-model checks
cannot directly qualify C#; actual .NET concurrent and native backend
tests remain independent mandatory gates. No model result proves power-loss
durability, authenticated checkpoints or crash-safe publication.

## Sources and version pins

- USearch design, exact inspected commit 8122c932bb012caff9fdbad0c2d289ddeffc8f12:
  [sequence metrics](https://github.com/unum-cloud/USearch/blob/8122c932bb012caff9fdbad0c2d289ddeffc8f12/include/usearch/sequence/ram_metric.hpp),
  [SafeGraphs mapping](https://github.com/unum-cloud/USearch/blob/8122c932bb012caff9fdbad0c2d289ddeffc8f12/docs/format.md),
  [verification](https://github.com/unum-cloud/USearch/blob/8122c932bb012caff9fdbad0c2d289ddeffc8f12/verification/README.md).
- [NumKong](https://github.com/ashvardanian/NumKong), [StringZilla](https://github.com/ashvardanian/StringZilla),
  [Spin](https://spinroot.com/), [GenMC](https://github.com/MPI-SWS/genmc).
  Freeze exact tool revisions before any execution.
- Finesse (FAST 2019): https://www.usenix.org/conference/fast19/presentation/zhang
- Odess (ICDE 2021): https://ieeexplore.ieee.org/document/9458911/
- DeepSketch (FAST 2022): https://arxiv.org/abs/2202.10584
- Palantir (ASPLOS 2024): https://doi.org/10.1145/3620665.3640353
- Low similarity threshold (HotStorage 2024): https://doi.org/10.1145/3655038.3665940
- CARD (2021 preprint; later journal study): https://arxiv.org/abs/2106.01273
- DCLC (2026): https://link.springer.com/article/10.1007/s44443-026-01042-5
- Sonic (2026): https://www.mdpi.com/2073-431X/15/9/607

These are research inputs, not measured gains in ChunkShift. Do not
transfer paper performance numbers as acceptance thresholds. All retained
runs require RunId, exact source/corpus/toolchain, original GitHub-hosted
evidence and independent audit under the research registry. Status remains
PLANNED until concrete execution; no ADOPT, no release, Production DEFER.
