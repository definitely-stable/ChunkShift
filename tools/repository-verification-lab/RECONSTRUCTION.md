# REPO-REMOTE-004 · Locality and coalescing screen

Issues #148, #146 and #13. Use the private
[reconstruction contract](../../docs/architecture/REPOSITORY-RECONSTRUCTION-148.md).
The question is whether pack cover, endpoint grouping or verified local
reuse changes actual GET count and transferred bytes on the same CSM
range. No throughput threshold or cloud pricing decision is made here.

## Fixed inputs

Use the stable 64 KiB FastCDC profile, SHA-256, BIDX, GlobalIndex A and
Fixed24. Derive a 12 MiB source from the concatenation of SHA-256 over
little-endian uint32 counters starting at zero. Zero every fourth 4 KiB
page, beginning with page 3. Take complete chunks 7 through
70 (zero-based). Number these pieces 0 through 63. Form a new file from
pieces 0 through 31 and then 13 through 20 again, in order. Pieces 13
and 32 start with the same byte. This preserves the byte inspected just
after the last included cut at the join. Verify the resulting 40 cuts
with the independent scalar implementation. The first proposed sequence
(reversing the last eight pieces) changes boundaries and must fail
publication. Skip the first 37 and last 73 bytes of that file. Require exactly
40 occurrences and 32 keys in one bounded window. Keep compressed frames
where level 3 saves at least 5%. Two roots use the same manifest.

* Strict placement has eight packs of four useful chunks interleaved
  with four unused chunks. Pack i holds chunks i, i+8, i+16 and i+24,
  each followed by the corresponding unused chunk 32 keys later.
* With locality the same packs are supplemented by a ninth pack holding
  all 32 useful chunks in order. Fix fixture PackIds, verify the first
  eligible location and compare the actual hit sequences for one point
  lookup per key and a single sorted BatchLocate. Run both methods on
  newly opened views with one repeated query and reverse method order.

## Comparisons

Use a fresh reader and endpoint per pair, then repeat against the same
verified metadata, admission state and pool. Exclude fixture creation,
catalog open and initial CSM admission from the per-restore interval.
Time the first verified frame from range execution and completion from
entry into manifest range resolution. Recheck expected bytes outside the
interval. Record per-phase admission traces, fetched entity and range
bytes, physical reads, packs, hits, candidates, verified decoded bytes,
reorder memory, CPU and wall time. CPU and allocation include the HTTP
origin in the same process. First access here describes reader state.
There is no filesystem cache eviction.

Compare local file reads, single GETs, coalescing at 256 KiB and
multipart on strict placement. Repeat the remote single and multipart
paths with four slots instead of two. On the supplemented placement
compare first-eligible and greedy cover, then repeat with seed, cache
and two local packs for greedy and local-first. The seed contains the
verified extents from strict pack 3 and the cache contains the four
keys from pack 6. Run a separate one-shot throttle case (429 before
the first request succeeds). Use a real local HTTP/1.1 TCP listener,
2 ms response delay, If-Match, reversed multipart replies, 4 MiB per
request and the existing per-window budgets. Run all configurations in
forward order and reverse order. Report both attempts even on failure.

Require exact bytes, all expected logical counters, independent SHA-256
replay, full equality of point and batch results, and no retry outside
the injected fault. Confirm fewer GETs for multipart and no additional
payload, including all MIME bytes separately. Compare read amplification
and pack fanout. Do not select defaults from loopback timing. This does
not measure local disk bandwidth, a real WAN, provider behavior or
cost. Use a separate provider qualification for those claims.
