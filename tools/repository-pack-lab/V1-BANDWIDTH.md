# REPO-INDEX-002 · Mixed batches under a shared HTTP payload limit

Refs #145. Follow [run 007](../../docs/research/results/REPO-INDEX-002-EVIDENCE-20261231-005.md)
and its [session protocol](V1-HTTP-SESSION.md). Keep direct A as the baseline.
This is a PackLab comparison over the same GIC, GIX and Fixed24 bytes.

## Question and decision screen

Does joining consecutive E2 reads still help under an aggregate bandwidth
limit, and should two 8 MiB requests or four 4 MiB requests be preferred?
Require exact independent answers, identical GIX body bytes, correct request
and connection traces, no retries, complete pacing replay and RSS below
1 GiB per client. Evaluate each query shape separately.

* Screen each joined HTTP variant against A at **the same K**. Require at
  least 10% lower median latency and a win in three or more of four paired
  rounds. For the two joined variants head-to-head require at least 5%
  lower median and three or more paired wins.
* A general preference would require passing on all three shapes. Keep
  shape-specific wins and losses even if no variant clears the full screen.
  Local latency, allocations, RSS, CPU, faults, GETs and useful throughput
  are descriptive. No timing here can freeze a layout or select a service
  policy. Report median and min–max with individual samples. Four workers
  per network cell do not estimate a tail percentile.

## Matched queries

Reuse the admitted 1 MiB target with 1 million real positions from 1,024
packs. Compare split and E2 bytes before launching workers. Each input has
1,000 sorted distinct full keys, 750 hits and 250 interior misses. The
Python reference independently reconstructs complete frame and PackId
witnesses. Resolve the actual keys against pinned inclusive boundaries.

| Scenario | Touched GIX slots | A GETs | 2 × 8 MiB GETs | 4 × 4 MiB GETs |
|---|---|---:|---:|---:|
| dense (007) | all 64 | 64 | 8 | 16 |
| clustered | runs of 8, 4, 2, 1, 1 | 16 | 5 | 6 |
| gapped | one run of 4 and 12 isolated | 16 | 13 | 13 |

The two mixtures have identical section sizes and total payload. For
each mixture use the first 63 interior hits in each of the first eight
selected slots, then 62 in each of the remaining eight. Draw candidates
in ordinal order across the first eight re-encoded packs. Flip the last
key bit for rows where the zero-based slot rank plus within-slot row
modulo four is three. This changes neither the targeted slots nor their
physical bytes. The local and HTTP workers consume identical query files.

## Execution

* HTTP/1.1 over IPv4 loopback, 8 ms added before every reply. Compare A
  at K=2 and K=4 with joined E2 at K=2 up to 8 MiB and K=4 up to 4 MiB.
  No gap filling. All use one pre-touched 16 MiB response arena, the same
  1 MiB active image budget and full per-child verification. Phase zero
  warms the **same query**, all lanes and the pinned directory. Phase one
  measures a single call, reusing the TCP connections and verified directory.
  As in 007, no GIX image survives between phases. Keep both traces.
* One monotonic service clock per origin limits **all** concurrent response
  bodies together to 100 MiB/s, including the warmup and its metadata. Each
  block (at most 64 KiB) reserves an interval starting at the later of
  arrival and the previous reservation end. Round duration up to integral
  nanoseconds. Wait outside the lock until the interval ends before writing.
  An idle origin banks no credit. Each connection can hold only one pending
  block. This caps issued payload grants, excluding headers, TCP overhead
  and packet scheduling. Delayed grants can emerge close together. CPU
  contention, socket backpressure and scheduling can reduce observed speed.
* Each phase stores flattened triples of connection number, nanoseconds
  since the last reservation arrival (zero initially), and nanoseconds
  before release. Replay infers each block size from the audited responses
  on that socket, including short tails. Recompute the aggregate lower
  bound for **every** release and reject overlaps on one lane, extra or
  missing grants, early releases and releases beyond client wall time.
* Use four interleaved rounds per network workload. Start with a balanced
  Latin square over [A2, E2 2×8, A4, E2 4×4]. Shift the index order
  [0,1,3,2] by [0,2,1,3] plus twice the workload number, modulo four.
  Every arm appears once in every position and every ordered pair is
  adjacent once within rounds. The two E2 arms alternate precedence.
* The local control takes the [sequential range reader](V1-RANGES.md)
  with A, joined 8 MiB and joined 4 MiB, three cyclic orders per shape.
  Keep a single active GIX, no spare images. Time opening separately and
  compare batch time after opening. There is no network, K or HTTP arena
  on this path. No inference about unmeasured disk classes or cold pages.
* Rotate workload order between rounds. 48 network and 27 local workers,
  one Release JIT process per observation, tiering disabled, four pinned
  CPUs shared with the Python origin. Capture process peak RSS including
  warmup and Linux wait4. OS page cache is warm. No TLS, WAN or cloud
  provider was exercised. Useful HTTP throughput divides verified GIX
  bytes by the whole measured batch time, including planning and checking.

## Replay

For a live run use a clean Release build, the original 001 and 004 layout
directories, a fresh external output path and four available CPU numbers.
Offline replay only needs the retained records and Python 3.14.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_bandwidth.py" "$new" --images "$run001" --sections "$run004" --cpus 1 2 3 4 --sequence 008
python3.14 -B "$lab/v1_bandwidth.py" "$new" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_bandwidth*.py'
```
