# REPO-INDEX-002 · Matched HTTP sessions

Refs #145. Follow [run 006](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-004.md)
using the same admitted 1 MiB target and [HTTP checks](V1-HTTP.md).
Direct addressing A stays the baseline. This trial changes only PackLab.

## Questions and screen

At a fixed payload memory budget, how much do connection reuse and keeping a
verified directory each save? Does K=4 deliver more useful parallelism than
K=2? Cross the two independent switches for each reader and K.

1. `fresh` opens one TCP connection per GET. `pool` keeps a connection for
   each occupied HTTP/1.1 lane across waves and batches.
2. `open` reads and verifies the directory again. `pinned` uses the
   already verified GIC, starts and, for E2, the strong ETag and total.
   The same optimization applies to A. No image cache.

Report each combination. Require identical logical answers and verified GIX
bytes, no extra GETs, no unexpected connects, full trace replay and all
recovery controls. For each K, compare **joined 4 MiB** with A on the dense
pooled, pinned path. Screen for at least 50% fewer GETs, 10% lower median
elapsed and equal payload bytes. This cap allows four simultaneous transfers.
Treat the 8 MiB variant as a separate pressure control. No single result
selects a new format, provider policy or default.

## Budgets and correctness

* Each worker allocates and touches **one 16 MiB arena** before the warmup,
  even for A and point lookups. The client reuses this storage across waves
  and calls. Every consumed byte is written by the current transfer. Sum
  all in-flight response bytes, including held prefixes, against the same
  capacity. At most K disjoint slices per wave. Record actual maximum use
  separately from allocated capacity.
* One 1 MiB view limit for every reader, one homogeneous L1, one verified
  directory at a time. Drop the previous directory before a forced open.
  A new GlobalIndex cursor for every batch must still verify every required
  GIX image. The arena and view budgets exclude metadata, scratch, HTTP
  buffers, traces and runtime. Record client process RSS including warmup
  and `wait4` and keep the 1 GiB process ceiling. Equal budgets do not
  imply equal RSS.
* The reader is bound to an immutable origin and layout. Reuse requires
  equality of both the catalog and envelope pins. Each E2 range after the
  header includes If-Match, including the first body on a directory hit.
  Every batch failure invalidates the directory. All response, digest,
  ordering, extent, deadline and cancellation checks from 006 remain.
* One HTTP/1.1 client per lane, at most one connection per client. Metadata
  uses lane zero. Occupied lanes are numbered from zero in each wave.
  A pooled socket consumes its attempt's connection ticket. A pre-header
  disconnect must pass through the explicit retry budget. Retire a failed
  transfer's client even on a zero-length error with keep-alive. Preserve
  healthy peers. Clear attempts and retry counters between calls.
* The independent Python server numbers accepted sockets, even those
  without a GET. `X-CS-Phase` tags trial requests only. Reconcile accept
  IDs, client connects, actual GETs and byte offsets. Check each wave up
  to within-wave permutations, preserving chronological retry order.
  A healthy pooled lane must retain its actual connection number. A new
  connection must never reuse a retired number.

## Short matrix

Use one million positions from 1,024 Fixed24 packs. Compare all split
objects to the 004 envelope before timing. Use the same query bytes, pins
and full physical answer witnesses as 005 and 006. Single-range E2 and A
read one image per body. Joined E2 stops at the first gap, eight sections,
or the specified byte cap. No skipped slots inside a request.

| Workload | K | Readers |
|---|---|---|
| Dense 1,000 | 2 and 4 | A, separate E2, joined 4 and 8 MiB |
| Adjacent eight | 2 and 4 | Same four |
| Scattered eight | 2 and 4 | A, separate E2, joined 4 MiB |
| Point | 2 | A and joined 4 MiB |

48 measured workers. For each row and reader, pair the two socket policies
in alternating order. Each worker warms the query once in phase zero, collects
and then runs three pairs of timed calls. Directory order alternates within
a worker. `first` uses open/hit, hit/open, open/hit. `reverse` swaps those
orders. Alternate starting order across socket pairs. Three observations per
combination are within one process. Keep all timings, including losses.

Linux x64 Release JIT with tiering disabled, four CPUs shared with the
Python origin, 8 ms added per reply, real TCP on IPv4 loopback, warm file
pages. The same timer boundaries as 006 apply except that the full arena is
already allocated and touched. Include planning, queueing, transfer and
checked emission. Exclude client creation, setup, answer storage, final
witness and serialization. Report medians and worker peaks. Do not compare
absolute time or allocations to run 006 as if capacities were identical.
Fresh sockets also pay for thread creation on this Python server.
No TLS, WAN, provider throttling or HTTP/2.

15 additional three-call sessions warm, inject one fault scenario and run
the original query again. Cover dropped responses before and after headers,
a four-lane suffix repair, exhausted retries, changed ETag or total, 412
without a close, corruption after a retry, caller cancellation during read
or backoff and changes to either external pin. Supply real bytes under a
wrong object name for pin controls. Recovery after a failed batch must
reopen the directory and return the exact witness.

## Replay

The JSON contains one object-name and validator dictionary per worker.
Each event or attempt row uses the recorded column order. Event `name` and
`ifMatch` are indices into `strings`, including the null validator. Each
sample addresses a deduplicated pair of range and wave lists by `plan`.
Phase zero and fault sessions are excluded from all timed comparisons.

Use a clean Release build of the measured commit with original 001 and 004
directories for live measurements. Set four permitted CPU numbers and a
fresh directory outside Git. Offline audit needs only the lab and retained
records. Tiny live checks synthesize all images from the Python fixtures.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_http_session_smoke.py"
python3.14 -B "$lab/v1_http_session.py" "$new" --images "$run001" --sections "$run004" --cpus 1 2 3 4 --sequence 007
python3.14 -B "$lab/v1_http_session.py" "$new" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_http*.py'
```
