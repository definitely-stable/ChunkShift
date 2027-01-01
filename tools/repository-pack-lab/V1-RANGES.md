# REPO-INDEX-002 · Adjacent E2 ranges under modeled GET costs

Refs #145. Short follow-up to [verified E2 sections](V1-SECTIONS.md).
Keep direct A as the baseline and the E2 file experimental. The fixed
inputs are [run 004](../../docs/research/results/data/REPO-INDEX-002-20261231-004/results.json)
and its pinned real split layouts from 001. No new format or admission rule.

## Question and decision screen

How much request overhead can we remove by fetching **only consecutive
uncached sections** together? Test whether dense batches repay the extra
E2 directory dependency. Compare three readers on the same keys, exact
GIX images, per-image checks and image budget.

* `direct` uses A with one pinned GIC and a separate object per GIX.
* `e2` uses the same direct layout inside one E2 file with individual
  section requests.
* `joined` uses the same E2 bytes with a streamed response for each
  maximal run of eligible sections. Cap each at 16 MiB and eight sections.
  A 16 MiB limit accommodates the largest individual section in this set.
  These are experimental settings. A required section larger than the
  configured bound fails before requesting it.

Require all pins, trace coordinates, answer witnesses, hit and miss counts,
bytes, cache accounting and limits to agree with the independent oracle.
No excess body bytes. The two E2 readers must transfer identical bytes.
On first use E2 may cost exactly 64 additional directory bytes versus A.
Limit each view to 64 MiB of images or the smaller declared policy and
each process to 1 GiB peak RSS. Preserve unfavorable samples.

For the 1 MiB target and 1,000-key cold application view, require at least
50% fewer total GETs and 10% lower projected WAN time under the parallel
model versus direct A before recommending a transport trial. Report all
other cells, including losses, separately. A model cannot establish actual
network performance or justify changing the default.

## Implementation and integrity

`SectionFile.RangeReader` receives the same fixed input memory for the
duration of each sorted batch. GlobalIndex validates the query contract
and handles the active image and optional LRU first. On a real miss, look
ahead only within this homogeneous L1. Stop before a non-requested slot,
a verified spare, the byte or count cap, or the end. An interior miss must
still select its full section. Start a response at the first missed slot's
catalog-derived offset. A gap always ends a request, even a one-slot gap.

Consume the response left to right with a bounded child stream for each
complete GIX. The position must match the next absolute section start.
Each image passes all normal checks before its hits can be emitted.
No aggregate range buffer, new image cache or cross-generation reuse.
Release the response and query reference on every exit. As for ordinary A,
discard partial output after any error. Full coverage admission continues
through the existing independent pass over all sections.

The lab logs one request descriptor per body response. `first` and `count`
are zero-based starting slot and number of sections. `offset` is absolute
in E2 and zero within each individual A object. `bytes` is exact response
length. On successful batches, match the sum of all traced bytes to the
sum of all fully verified image bytes. Underlying local reads still happen
in chunks. A response can require many system calls. A canceled or rejected
batch yields no chargeable benchmark observation.

## Measurements and projections

Linux x64, one selected CPU, Release JIT with tiering off. Warm code on
unrelated tiny images. Use a fresh process for each mode and sequence.
Time catalog open, view setup and checked lookup including emission.
Preallocate inputs, answer storage and lab-only trace storage outside the
timers. Record elapsed, CPU, allocations, process faults and peak RSS
including `wait4`. Measure each repeat separately. The OS page cache is
uncontrolled. No network calls, waits, device-cache eviction or payload
reads. No local elapsed time is added to a network estimate.

The provider assumptions follow the existing
[#146 profiles](../repository-locality-lab/LocalityModels.cs) and
[wave and transfer calculation](../repository-locality-lab/ReconstructionPlanner.cs).
Its bandwidth divisor is 1,048,576 bytes. The independent directory
dependencies here precede any body requests.

| Profile | TTFB ms | MiB/s | Maximum concurrent GETs K | USD / 1,000 GETs |
|---|---:|---:|---:|---:|
| wan-object-store | 45 | 100 | 8 | 0.0004 |
| regional-cloud-store | 12 | 500 | 16 | 0.0004 |
| high-latency-edge | 120 | 25 | 4 | 0.0004 |

On first use D is 1 for A (GIC), 2 for E2 (fixed header, then pinned GIC).
On later calls to the same view D is zero. R is the measured number of
body responses after cache lookups. B includes directory bytes on first
use and the exact sum of requested body bytes. Model no other operations.

```text
GETs                   = D + R
transfer_ms            = 1000 B / (MiB_per_second × 1048576)
serial_ms              = (D + R) × TTFB_ms + transfer_ms
parallel_projection_ms = (D + ceil(R / K)) × TTFB_ms + transfer_ms
GET_USD_per_1M_batches = (D + R) × 1000 × USD_per_1000_GETs
```

Serial scheduling matches the single-consumer reader. Parallel waves are
a sensitivity calculation assuming the same completed response trace and
shared aggregate bandwidth. There is no concurrent executor here. Neither
model includes retries, egress charges, compute, verification overlap,
server-side throttling or tails. All-hit repeats have zero modeled fetch
time. They retain local CPU cost.

## Fixed workloads and reproduction

* At 1 MiB run three cyclic orders for dense (1,000 keys), adjacent and
  scattered. The latter two have eight queries each, six hits, two interior
  misses and exactly 8,388,240 GIX bytes. Select slots 0–7 or 0,2,…,14.
* One point at each 1/2/4/8/16 MiB target. One dense sweep at 2/4/8/16 MiB
  and one original eight-key batch at 1 MiB.
* At 1 MiB also run the following sequences on a single view per mode.
  `fit` is dense twice with 64 MiB. `partial` primes 0,2,4,6 then runs
  adjacent twice with 64 MiB. `pressure` runs adjacent twice with 3 MiB,
  enough for the active slot and two spares. Compare exact uncached spans.
* 66 fresh workers, 78 batches. Each mode occupies every position once
  for the three repeated cells. Other cells have one observation per mode.

Use the clean measured commit and the original source directories from
[001](V1-FIRST-READ.md) and [004](V1-SECTIONS.md). Before timing, the
runner verifies every E2 pin and digest and compares every byte with the
admitted A images in bounded chunks. Offline audit needs only Git and the
retained records. Use an allowed CPU and a fresh output directory outside Git.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_ranges.py" "$new" --images "$run001" --sections "$run004" --cpu 2 --sequence 005
python3.14 -B "$lab/v1_ranges.py" "$new" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_range*.py'
```
