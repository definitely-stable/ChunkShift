# REPO-INDEX-002/EVIDENCE-20261231-004 · E2 over HTTP Range

Refs #145, [PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).

**Keep direct A as the default. DEFER E2 format and transport selection.**
At four concurrent GETs with 8 ms added per reply, joining adjacent E2 sections
cut the dense 1 MiB median by 48.1% versus A. It used 10 GETs instead of 65 but
nearly doubled peak client RSS. Neither eight-key workload beat the A median.
The larger 4 MiB target exposed the staging limit and lost to A in a single trial.

## Scope and reproducibility

[Run 006](data/REPO-INDEX-002-20261231-006/results.json) ·
`REPO-INDEX-002/RUN-20261231-006-c5c6f37-linux-x64` ·
`c5c6f37dae68545f9720bcc705b3c1153d165923` ·
SHA-256 `1ddea4143ed22aee834a9b11112bd58fa59e26e081b6171d92b20a8c35b0b947`.

- [Protocol and decision screen](../../../tools/repository-pack-lab/V1-HTTP.md)
  committed before measurement. Linux x64, AMD EPYC 9V74, CPUs 1–4 shared with
  the origin, four-CPU quota and 32 GiB cgroup. Release JIT .NET 10.0.8, SDK
  10.0.204, tiering off, Python 3.14.10. The full short run took 98.20 s
  including worker starts, warmups, input checks and fault controls.
- Same 1,000,000 locations in 1,024 real Fixed24 packs, admitted A and E2
  images and [005 workloads](REPO-INDEX-002-EVIDENCE-20261231-003.md).
  The runner compared the split objects with the envelope in bounded chunks.
  No repository head, pack payload or new wire representation was needed.
- The independent Python HTTP/1.1 origin accepted 2,069 GETs over TCP
  loopback. Of these, 958 warmed the code and OS cache, 958 served timed
  lookups and 153 served controls. Every measured lookup used a fresh
  client, directory, arena and image window. A connection ticket limited
  each GET attempt to one fresh TCP connection, including disconnects before
  headers. No TLS, proxy, redirects, provider, bandwidth cap or WAN measurement.
- Times include directory I/O, planning, transfers, full per-image checks
  and ordered emission. The final witness includes the key, hit or miss
  and all physical location fields. All successes matched independently
  regenerated answers. Each query in these fixtures has at most one hit.
  This lab does not replace full admission, recovery or multi-copy testing.

## Elapsed milliseconds

Each triple is in order **direct A / separate E2 / joined E2**. The first
three rows use medians of three cyclic orders. Each subsequent row is one
observation per reader. GET counts include the directory. K is the configured
ceiling. The delay is added by the origin before each response.

| Target MiB | Workload | Delay ms | K | GETs | Elapsed ms |
|---:|---|---:|---:|---:|---:|
| 1 | Dense 1,000 | 8 | 4 | 65 / 66 / 10 | 589.19 / 489.40 / 305.65 |
| 1 | Adjacent 8 | 8 | 4 | 9 / 10 / 3 | 73.68 / 112.25 / 79.22 |
| 1 | Scattered 8 | 8 | 4 | 9 / 10 / 10 | 80.22 / 116.69 / 82.86 |
| 1 | Dense 1,000 | 8 | 1 | 65 / 66 / 10 | 1,168.66 / 1,061.55 / 452.18 |
| 1 | Adjacent 8 | 8 | 1 | 9 / 10 / 3 | 173.92 / 170.70 / 86.05 |
| 1 | Scattered 8 | 8 | 1 | 9 / 10 / 10 | 145.94 / 213.34 / 231.21 |
| 1 | Point | 8 | 4 | 2 / 3 / 3 | 46.92 / 50.37 / 48.42 |
| 1 | Dense 1,000 | 0 | 4 | 65 / 66 / 10 | 645.12 / 463.28 / 343.23 |
| 4 | Dense 1,000 | 8 | 4 | 17 / 18 / 6 | 410.14 / 452.57 / 478.11 |

Dense at 1 MiB, K=4 and 8 ms met the 50% GET and 10% elapsed screens.
A ranged from 483.05 to 711.22 ms, separate E2 from 438.42 to 509.13 and
joined E2 from 270.65 to 330.99. The two E2 modes each fetched 66,994,208
payload bytes. A fetched 66,994,144. All three verified 64 complete images,
66,986,880 bytes, and returned 750 hits. Joining cut body waves from 16 to
two. Each E2 open required a header round trip before the directory GET.

The two eight-key cases selected 8,388,240 GIX bytes each, with six hits
and two interior misses. With adjacent keys, K=4 gave A two body waves
after one directory request. Joining used one after two directory requests.
Both paths therefore had three serial dependencies. Scattered keys had no
eligible joins. The separate and joined E2 timings still varied despite
identical request shapes in that case. Small differences and the single
zero-delay sample are noisy. Do not infer a provider latency curve.

## Space and concurrency

Primary dense worker at 1 MiB, K=4, 8 ms. CPU and allocations are medians,
RSS the highest worker peak including warmup and process exit. CPU excludes
the Python origin. Staging is the actual reusable arena, excluding the
verified window, order scratch, metadata, network stack and runtime.

| Reader | Body waves | Peak GETs | Staging bytes | Verified window bytes | CPU ms | Allocated MiB | Peak RSS MiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 16 | 4 | 4,194,120 | 1,048,530 | 480.90 | 8.12 | 54.86 |
| E2 | 16 | 4 | 4,194,120 | 1,048,530 | 330.43 | 8.17 | 54.99 |
| Joined E2 | 2 | 4 | 33,493,440 | 1,048,530 | 342.19 | 33.42 | 108.23 |

A single 32 MiB wave limit covers all outstanding payload buffers, including
retry prefixes. At the 4 MiB target only **two** joined requests fit together
(31,623,360 bytes). The client and origin both observed two concurrent GETs
despite K=4. A and separate E2 reached four. This is a material constraint
when choosing how aggressively to merge. The separate image ceiling was
32 MiB. All process peaks were below 109 MiB against a 1 GiB screen.

## Disconnects, cancellation and integrity

All 42 controls matched the expected outcome. Seven recovered with the exact
witness, 23 rejected a response, six failed content or geometry checks, three
exhausted a retry budget and three were cancelled. All 35 failing calls
returned a null result. Client and origin ended with zero active transfers.

- A half drop on an 8,388,240-byte joined GET yielded two reads of
  4,194,120 bytes, starting at 7,328 and 4,201,448. The second kept the
  original end and If-Match. Both reads together delivered exactly the
  original payload. A whole-object A retry redownloaded 524,265 bytes.
  Header and directory interruptions also recovered via exact suffixes.
- A stalled response timed out after 32 bytes and recovered with one
  suffix GET. A changed ETag on resume failed before reading the new
  body. A flipped byte in the resumed body failed after six previously
  verified children. A corrupted first header stopped after one GET.
- Persistent loss before headers and repeated partial delivery each
  stopped at three attempts. Four recoveries on scattered ranges consumed
  the batch retry budget. The fifth interrupted range got no retry and
  the four earlier verified images yielded no committed answer.
- Cancellation before I/O sent zero GETs. Body and backoff cancellation
  sent no retry. In the two-way peer control a wrong range cancelled a
  stalled sibling after its 32-byte prefix. The next wave never started.
- Unexpected status including 200 for a range, redirects, 403 and 412,
  incorrect or ambiguous lengths, units and extents, missing, duplicate,
  weak or changed validators, oversized headers, content coding, chunked
  transfer and multipart were terminal. A strong ETag alone never admits
  an image. The header pin, catalog identity and normal GIX checks remain
  mandatory.
- The final offline audit preserves attempt order for each object and
  exclusive end while allowing independent requests in a wave to interleave.
  It checked all 17 retries in the original trace. Negative tests reverse
  suffixes and alter peer concurrency. These replay checks were strengthened
  after measurement without changing the worker, inputs or raw observations.

## Decision and next experiment

Keep the bounded transport as a regression fixture. In a separate short study,
reuse a pinned directory and persistent connections. Hold staging at a common
budget, vary the maximum joined size and compare K=2 and K=4. Keep adjacent,
scattered and dense batches separate and retain suffix and cancellation checks.
Current evidence does not settle shared cache policy, HTTP/2, real service
latency, throttling or provider cost. No format freeze or closure of #145.

```sh
lab=tools/repository-pack-lab
run=docs/research/results/data/REPO-INDEX-002-20261231-006
python3.14 -B "$lab/v1_http.py" "$run" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_http*.py'
```
