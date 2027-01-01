# REPO-INDEX-002/EVIDENCE-20261231-005 · HTTP connections and pinned directories

Refs #145, [PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).

**Keep direct A as the default. DEFER format and concurrency selection.**
The fixed 16 MiB response budget allowed four 4 MiB ranges together or
two 8 MiB ranges. With both reuse switches enabled, joined 4 MiB cut the
dense median by 53.9% at K=2 and 37.5% at K=4 versus A at the same K.
Both met the [precommitted screen](../../../tools/repository-pack-lab/V1-HTTP-SESSION.md).
Raising K can add concurrency only when both the byte limit and the query
shape allow more simultaneous requests.

## What was measured

[Run 007](data/REPO-INDEX-002-20261231-007/results.json) ·
`REPO-INDEX-002/RUN-20261231-007-91e71fc-linux-x64` ·
`91e71fcb46fcce179d8fe9ecedf9cf2621069abe` ·
SHA-256 `08c76a00dd548285cc32cf3a7571e555c8c30c0b949cac0523ae8cf5a1c4dc69`.

- Linux x64, AMD EPYC 9V74, CPUs 1–4 shared with the Python origin,
  four-CPU quota and 32 GiB cgroup. Release JIT .NET 10.0.8, SDK
  10.0.204, tiering disabled, Python 3.14.10. The entire short run took
  148.48 s including setup, warmups, process starts and controls.
- Same 1,000,000 positions from 1,024 Fixed24 packs, 1 MiB target,
  verified split objects, E2 envelope and independent answer witnesses
  as [006](REPO-INDEX-002-EVIDENCE-20261231-004.md). Each dense batch
  read and checked all 64 GIX images, 66,986,880 bytes, for 750 hits.
  The two eight-key shapes both checked 8,388,240 GIX bytes with six
  hits and two interior misses. No image survived into the next query.
- Each worker allocated and touched 16 MiB before warmup. The active
  image limit was 1 MiB. Every worker used a single origin and at most
  one pinned directory. No change to Repository, A, E2 bytes or Fixed24.
- Actual HTTP/1.1 over IPv4 loopback, 8 ms added before each response.
  A new TCP connection also starts a thread in the Python origin.
  The pooled client uses one persistent connection per occupied lane.
  No external provider, TLS, bandwidth shaping or device cache eviction.

## Connection reuse and directory hits

Each of 24 configurations has one worker per connection policy. After a
warmup each worker alternated forced opens and verified hits, three each.
That gives 48 warmups and 288 measured calls. All matched the full answer,
GIX validation and trace oracles with zero retries.

- Both socket policies issued 2,908 GETs including warmups. The fresh
  policy used **2,908 physical connections**. The pool used **60**,
  all opened during warmup. Across the 2,475 timed GETs per policy the
  respective connect counts were 2,475 and zero. Client connection
  counters and accepted socket IDs agree for every phase and lane.
- For either policy the 72 forced opens used 1,299 GETs. The 72 matched
  directory hits used 1,176. A hit removed one GET and 7,264 bytes on A,
  two GETs and 7,328 bytes on E2. Each side still fetched and verified
  exactly 1,966,282,380 GIX bytes. All 144 requested directory hits were
  served from the checked snapshot. No lookups used stale image bytes.
- With a pinned directory, the pool lowered the median in 19 of 24
  configurations. With the pool, a directory hit lowered it in 21 of 24.
  These are counts of short comparisons. The point case isolated the
  directory work especially well. Point lookup on E2 went from
  34.30 ms with both switches off to 13.19 ms with both enabled.
  Holding sockets pooled, its forced-open median was 34.16 ms.
- The dense single-section E2 control at K=2 went the other way, from
  524.71 ms to 696.17 ms on directory hits. Individual pooled hit times
  were 534.52, 696.17 and 958.15 ms. Two fewer GETs do not guarantee
  a faster measured batch.

## All elapsed medians in milliseconds

A is the direct split baseline. E2 fetches single sections. Joined 4 and
8 use adjacent E2 ranges capped at 4 and 8 MiB. GETs show open / hit.
Peak is observed simultaneous GETs. Open includes reading and verifying
the directory. Hit starts with that directory pinned. Both time the same
body checks and ordered emission. RSS and setup are discussed separately.

| Workload | K | Reader | GETs | Peak | Fresh open | Fresh hit | Pool open | Pool hit |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| Dense | 2 | A | 65 / 64 | 2 | 808.57 | 788.82 | 764.27 | 640.21 |
| Dense | 2 | E2 | 66 / 64 | 2 | 829.46 | 943.97 | 524.71 | 696.17 |
| Dense | 2 | Joined 4 | 18 / 16 | 2 | 393.61 | 371.59 | 356.48 | 294.95 |
| Dense | 2 | Joined 8 | 10 / 8 | 2 | 263.77 | 301.98 | 252.37 | 231.08 |
| Dense | 4 | A | 65 / 64 | 4 | 469.68 | 629.77 | 480.43 | 423.24 |
| Dense | 4 | E2 | 66 / 64 | 4 | 628.97 | 658.14 | 420.43 | 452.08 |
| Dense | 4 | Joined 4 | 18 / 16 | 4 | 367.52 | 335.36 | 340.64 | 264.58 |
| Dense | 4 | Joined 8 | 10 / 8 | 2 | 274.77 | 303.12 | 353.04 | 272.73 |
| Adjacent | 2 | A | 9 / 8 | 2 | 97.56 | 83.92 | 103.52 | 87.47 |
| Adjacent | 2 | E2 | 10 / 8 | 2 | 123.61 | 105.61 | 132.60 | 135.39 |
| Adjacent | 2 | Joined 4 | 4 / 2 | 2 | 88.32 | 91.60 | 83.98 | 66.61 |
| Adjacent | 2 | Joined 8 | 3 / 1 | 1 | 110.63 | 83.03 | 103.88 | 88.68 |
| Adjacent | 4 | A | 9 / 8 | 4 | 55.92 | 94.99 | 48.00 | 37.37 |
| Adjacent | 4 | E2 | 10 / 8 | 4 | 68.49 | 50.67 | 59.94 | 40.68 |
| Adjacent | 4 | Joined 4 | 4 / 2 | 2 | 93.25 | 91.76 | 47.75 | 31.20 |
| Adjacent | 4 | Joined 8 | 3 / 1 | 1 | 75.03 | 51.91 | 63.23 | 44.55 |
| Scattered | 2 | A | 9 / 8 | 2 | 97.21 | 83.02 | 84.12 | 75.31 |
| Scattered | 2 | E2 | 10 / 8 | 2 | 123.69 | 115.10 | 97.62 | 78.03 |
| Scattered | 2 | Joined 4 | 10 / 8 | 2 | 109.61 | 73.34 | 97.00 | 85.50 |
| Scattered | 4 | A | 9 / 8 | 4 | 114.61 | 85.94 | 95.71 | 87.38 |
| Scattered | 4 | E2 | 10 / 8 | 4 | 104.89 | 80.39 | 84.33 | 65.47 |
| Scattered | 4 | Joined 4 | 10 / 8 | 4 | 89.42 | 82.17 | 74.97 | 59.07 |
| Point | 2 | A | 2 / 1 | 1 | 28.54 | 16.55 | 22.35 | 14.94 |
| Point | 2 | Joined 4 | 3 / 1 | 1 | 34.30 | 14.99 | 34.16 | 13.19 |

**Parallelism.** On dense pooled hits, K=2 to K=4 reduced the A median
from 640.21 to 423.24 ms (33.9%) and joined 4 from 294.95 to 264.58 ms
(10.3%). Joining four sections reduced body GETs from 64 to 16. At K=4
the number of body waves fell from 16 to four. The joined 4 samples at
K=2 spanned 275.39–316.48 ms and at K=4 spanned 255.89–287.17 ms.

**Byte pressure.** Joined 8 gave the lowest observed dense pooled hit
median at K=2, 231.08 ms. K=4 gave 272.73 ms. In both cases the traces
show eight GETs in four waves of **two**, occupying 16,746,720 bytes.
Increasing K could not create a third request within the budget. The
difference between these times cannot be attributed to higher actual
parallelism.

**Sparse controls.** Eight adjacent keys offered just two requests with
joined 4, or one with joined 8, at either K. For scattered keys the two
E2 modes generated identical spans. At K=4 their pooled hit medians
were 65.47 and 59.07 ms. The latter is not evidence of a benefit from
coalescing because no sections could be joined. Treat the observed
variation, including the 34.46–200.21 ms range for adjacent joined 4
at K=2, as a reason to avoid a universal timing recommendation.

## Dense resource use

Staging is the maximum portion of the common 16 MiB arena used in one
wave. The active image occupied 1,048,530 bytes. CPU time and managed
allocations are per-call medians on pooled hits. RSS is the **worker**
peak in MiB, including warmup, all six timed calls and `wait4`. It cannot
separate open and hit. The Python server runs in a separate process.

| K | Reader | Waves | Staging bytes | CPU ms | Allocated MiB | Fresh RSS | Pool RSS |
|---:|---|---:|---:|---:|---:|---:|---:|
| 2 | A | 32 | 2,097,060 | 326.31 | 5.41 | 98.11 | 93.22 |
| 2 | E2 | 32 | 2,097,060 | 388.27 | 5.43 | 99.16 | 93.54 |
| 2 | Joined 4 | 8 | 8,388,240 | 227.28 | 2.13 | 74.67 | 73.23 |
| 2 | Joined 8 | 4 | 16,746,720 | 191.80 | 1.60 | 70.40 | 69.66 |
| 4 | A | 16 | 4,194,120 | 259.16 | 3.37 | 86.09 | 81.08 |
| 4 | E2 | 16 | 4,194,120 | 283.72 | 3.38 | 86.04 | 81.42 |
| 4 | Joined 4 | 4 | 16,746,720 | 220.74 | 1.62 | 71.45 | 70.12 |
| 4 | Joined 8 | 4 | 16,746,720 | 264.42 | 1.59 | 70.61 | 69.84 |

Worker peaks stayed below 100 MiB against a 1 GiB screen. The arena
and image limits exclude metadata, scratch, HTTP buffers, the runtime
and diagnostic traces. Timed calls had no major faults. Minor faults
totaled 40,436 / 39,430 on fresh open / hit and 37,049 / 36,424 on pool
open / hit. These are warm OS pages. The preallocated arena differs from
the per-query dynamic allocation of 006, so compare timings within 007.

## Failure and recovery

All 15 additional sessions warmed, injected a fault or changed a pin,
then queried the original generation again. Each third call returned
the exact witness. The independent replay matched 141 GETs on 36 physical
connections and all nine retries across the controls.

- Three interruptions recovered in the original call. A four-way transfer
  replaced only its failed connection. Its three healthy peers kept their
  original IDs. Both partial and pre-header disconnects respected the
  attempt budget, including the first use of an already pooled socket.
- Twelve calls returned no answer. Two exhausted the retry budget, two
  were cancelled during a body or backoff, four rejected response headers
  or status and four rejected untrusted content or identities. Each
  subsequent call reacquired its directory. No failed attempt left an
  untracked connection available for reuse, including 412 with keep-alive.
- A corrupted suffix was rejected after six valid children. The wrong
  catalog or envelope pin could not reuse the previous directory even
  when the server returned the original bytes under the wrong object
  name. A strong ETag binds the transfer. Catalog and child pins remain
  mandatory for integrity.

## Decision and replay

Keep the bounded one-directory reuse path as a lab comparator. Preserve the
connection and fault checks. The next discriminating experiment is a short
randomized paired replay of four 4 MiB and two 8 MiB dense requests
with the same aggregate bandwidth cap. Include mixed neighboring and
scattered queries. The present single-worker cells cannot establish tail
latency, provider costs, a cache eviction policy or a default for #145.

```sh
lab=tools/repository-pack-lab
run=docs/research/results/data/REPO-INDEX-002-20261231-007
python3.14 -B "$lab/v1_http_session.py" "$run" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_http*.py'
```
