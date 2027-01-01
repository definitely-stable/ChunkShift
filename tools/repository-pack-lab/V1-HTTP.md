# REPO-INDEX-002 · Loopback HTTP Range

Refs #145. This short transport trial follows the [adjacent-range projections](V1-RANGES.md)
and [run 005](../../docs/research/results/data/REPO-INDEX-002-20261231-005/results.json).
Direct A stays the baseline. E2 is an experimental envelope around precisely the same GIC
and GIX bytes. All transport code lives in PackLab. There is no repository remote API,
new persisted format, trust root or change to Fixed24.

## Question and decision screen

Do adjacent requests help once real HTTP, bounded concurrency, byte validation and
ordered lookup are included? For the primary dense batch at the 1 MiB target, K=4
and 8 ms added per GET, require at least 50% fewer GETs and 10% lower median elapsed
time versus A before recommending another transport study. Require exactly 64 extra
response payload bytes over A and byte equality with separate E2 requests. Keep
all other observations, including losses, outside that screen. Require every control
and offline trace check to pass. Timings on loopback alone cannot select a default
or validate WAN costs.

## Boundaries and verification

* A uses a whole-object GET for its GIC and each requested GIX. E2 requests the
  fixed header, then the pinned GIC, then selected GIX ranges. `e2` takes one
  section per request. `joined` combines only consecutive needed sections up to
  eight sections and 16 MiB. No gap filling. No retained images between batches.
* A fresh client connects only to a literal IPv4 loopback origin. HTTP/1.1 uses one
  connection per GET in every mode. A connection ticket prevents silent GET replays
  on EOF before headers. No proxy, redirects, cookies or automatic decompression.
  The Python origin serves an explicit allowlist of immutable files. A controlled
  delay precedes each reply. There is no bandwidth shaping, TLS or live provider.
* Require 200 for a complete object, 206 and one exact inclusive `bytes`
  Content-Range with explicit total for ranges, and one matching Content-Length.
  Reject coded bodies, multipart, wrong or ambiguous headers and changes in extent.
  Allow at most 16 KiB of response headers. A strong ETag binds subsequent reads
  and resumes with If-Match. Only the independent header and catalog pins and the
  pinned full-image GIX checks establish content integrity.
* The same E2 header, directory geometry, contiguous range planner and GIX verifier
  serve local and HTTP reads. Check at most 4,096 homogeneous L1 slots and 128 MiB
  of envelope. Cap each GIX at 16 MiB for this trial. The application plans bounded
  waves of at most K requests (1–4), with at most 32 MiB of **total staging** for
  all responses in a wave. Allocate one arena at the largest actual wave size.
  Each transfer owns a disjoint slice. No task per queued section.
* Wait for all writers to stop, then consume bounded children in catalog order
  through ordinary A BatchLocate. The separate 32 MiB image policy covers the
  active verified image. Directory, planner, validation scratch, HTTP stack, logs,
  queries and answer storage are additional. Require peak worker RSS below 1 GiB.
  No partial answer is committed after any failure. A first failed transfer cancels
  and drains peers. No next wave can start after failure or cancellation.
* A batch has a 15 s deadline. Each attempt including body reads has 3 s, reduced
  to 350 ms for body GETs in the timeout control. Retry only disconnects and
  attempt timeouts, at most three attempts per logical request and four additional
  attempts per batch. Back off 10 then 20 ms with cancellation. Retain the untrusted
  prefix privately, request only the missing suffix of a range with unchanged end
  and validator, and verify the assembled bytes. Whole-object A restarts the GET.
  Status, metadata, integrity and caller cancellation errors terminate the batch.

## Short matrix

Use [001](V1-FIRST-READ.md) real split images and [004](V1-SECTIONS.md) E2 files
from 1,000,000 locations in 1,024 packs. Check pins and compare every byte before
timing. Reuse 005's exact queries, hit counts, complete answer witnesses and
independent range forecasts.

| Target MiB | Added ms per GET | K | Workload | Rotations per reader |
|---:|---:|---:|---|---:|
| 1 | 8 | 4 | Dense 1,000, adjacent eight, scattered eight | 3 each |
| 1 | 8 | 1 | Same three | 1 each |
| 1 | 8 | 4 | Point | 1 |
| 1 | 0 | 4 | Dense | 1 |
| 4 | 8 | 4 | Dense under staging pressure | 1 |

45 measured workers. Rotate A, separate E2 and joined E2. Each process warms the
same workload once over HTTP, discards the client and view, collects, then times a
fresh directory and batch with new connections. The OS page cache is warm. Include
request creation, allocation of staging, transfer, validation and ordered hit emission.
Exclude client construction, input and answer arrays, final digest, serialization and
server CPU. Record wall time, process CPU, managed allocations, page faults and peak
RSS including warmup and `wait4`. Four selected CPUs are shared by both processes.
The server records both passes in arrival order. Only the second pass contributes
to cost and GET counts. The server peak covers both passes. Client attempts are
logged by slot and attempt number. Slots −2 and −1 denote the header and GIC.

42 additional workers run once each for correctness. Exercise malformed statuses,
lengths, units, totals, ETags, content coding, multipart, header limits, changed
or corrupted retries, prefix and directory failures, dropped bodies and pre-header
disconnects, per-request and aggregate budgets, timeout recovery, cancellation before
I/O, during a body and during backoff, and cancellation of a stalled peer. Origin
`sent` counts payload accepted by socket writes. Early rejects can close mid-write.
Reconcile every GET with both traces, checking waves up to within-wave permutations.
No retry observations enter the latency screen.

## Reproduce

Use the clean measured commit, four allowed CPU numbers and a fresh output directory
outside Git. Offline replay needs only the lab and retained JSON records. The small
smoke command creates independent images and needs no prior run directories.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_http_smoke.py"
python3.14 -B "$lab/v1_http.py" "$new" --images "$run001" --sections "$run004" --cpus 1 2 3 4 --sequence 006
python3.14 -B "$lab/v1_http.py" "$new" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_http*.py'
```
