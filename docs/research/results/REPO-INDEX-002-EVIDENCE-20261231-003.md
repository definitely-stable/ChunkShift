# REPO-INDEX-002/EVIDENCE-20261231-003 · Bounded E2 ranges and GET costs

Refs #145, [PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).

**Keep direct A as the default.** The dense 1 MiB case met the
[precommitted screen](../../../tools/repository-pack-lab/V1-RANGES.md)
for a transport trial. **DEFER** choosing E2 as a persisted format,
a default range size or a remote execution policy. The local median
favored A. For eight adjacent sections, joining saved GETs but lost
a round trip against A in the parallel WAN projection.

## What was measured

[Run 005](data/REPO-INDEX-002-20261231-005/results.json) ·
`REPO-INDEX-002/RUN-20261231-005-b92b5bb-linux-x64` ·
`b92b5bba953e8e98537297aeedb32c508027b675` ·
SHA-256 `ef4e1e54af54544cd9506fbecdbfb3ae8e140fe4c1129662521570bef57d14a1`.

- Linux x64, AMD EPYC 9V74, affinity CPU 2, four-CPU quota and 32 GiB
  cgroup limit. Release .NET 10.0.8, SDK 10.0.204, tiering off, Python
  3.14.10. The short run took 34.87 s including setup and process starts.
- Reuse the [admitted 004 layouts](REPO-INDEX-002-EVIDENCE-20261231-002.md)
  of 1,000,000 locations in 1,024 real Fixed24 packs. Before timing,
  Python validated the envelope and all embedded image digests, then
  compared each GIC and GIX byte for byte with the split files. This
  holds physical layout and all repeated pack rows constant.
- Compare A (separate files), E2 (one request per section) and joined E2
  (up to 16 MiB and eight consecutive needed sections per response).
  Every mode retains direct addressing. The reader logs the starting slot,
  count, byte offset and length of each requested body. Successful requests
  must be consumed completely. A local response can span many read syscalls.
- 66 isolated workers, 78 calls. Three cyclic orders for dense, adjacent
  and scattered at 1 MiB. Other cells have one observation per mode.
  Measure fresh application open and checked lookup including emission,
  with code warmed on unrelated data. Exclude input and answer setup,
  lab trace storage, final witness and full admission. OS page cache
  uncontrolled. No WAN service, sleeps, per-key RPCs or pack payload I/O.

## Measured traces and projected network cost

The primary batch has 1,000 sorted keys, 750 hits. All three readers
open 64 complete images. A reads 7,264 directory bytes plus 66,986,880
GIX bytes. Both E2 readers read 7,328 directory bytes and the **same**
66,986,880 image bytes. All three are charged for the entire directory
on first use. Unrequested gaps and already cached images contribute
zero extra body bytes.

The [#146 assumptions](../../../tools/repository-locality-lab/LocalityModels.cs)
use 45 ms to first byte, 100 MiB/s and up to eight concurrent requests
for WAN. A needs one initial directory request. E2 needs the header
and then the pinned directory because the header supplies the length.
These dependencies are sequential. Model a total length supplied by the
range response and no separate HEAD. Add transfer time once for the exact
bytes fetched. Serial scheduling reflects the implemented reader.
Parallel waves are a sensitivity model with the same trace and shared
aggregate bandwidth. The charge is $0.0004 per 1,000 GETs. It excludes
egress, retries and compute. Modeled latency excludes local verification.

| 1 MiB target | GETs A / E2 / joined | Serial WAN ms A / E2 / joined | Parallel WAN ms A / E2 / joined | USD per million batches A / E2 / joined |
|---|---:|---:|---:|---:|
| Dense | 65 / 66 / 10 | 3,563.91 / 3,608.91 / 1,088.91 | 1,043.91 / 1,088.91 / 773.91 | 26 / 26.40 / 4 |
| 8 adjacent | 9 / 10 / 3 | 485.07 / 530.07 / 215.07 | 170.07 / 215.07 / 215.07 | 3.60 / 4 / 1.20 |
| 8 scattered | 9 / 10 / 10 | 485.07 / 530.07 / 530.07 | 170.07 / 215.07 / 215.07 | 3.60 / 4 / 4 |
| Original 8 keys | 8 / 9 / 8 | 429.78 / 474.78 / 429.78 | 159.78 / 204.78 / 204.78 | 3.20 / 3.60 / 3.20 |
| Point | 2 / 3 / 3 | 100.07 / 145.07 / 145.07 | 100.07 / 145.07 / 145.07 | 0.80 / 1.20 / 1.20 |

Dense joined E2 reduces modeled total GETs **84.6%** and parallel WAN
time **25.9%** versus A, above the 50% and 10% screens. Against plain
E2 the savings are 84.8% and 28.9%. Of the 66 plain E2 requests, two
are metadata and 64 carry verified GIX bytes. Joining reduces only the
latter, to eight. The serial WAN estimate falls 69.4% versus A.

The matched eight-key controls both have six hits, two interior misses
and 8,388,240 GIX bytes. The adjacent case becomes one body response.
The scattered case stays at eight. A can already request all eight in
one parallel wave. This makes its shorter directory chain decisive.
The original eight keys select seven images with just one adjacent pair.

| Dense at 1 MiB | A / E2 / joined waves | Projected ms A / E2 / joined | Joined saving vs A |
|---|---:|---:|---:|
| Regional · 12 ms, 500 MiB/s, K=16 | 5 / 6 / 3 | 187.78 / 199.78 / 163.78 | 12.8% |
| WAN · 45 ms, 100 MiB/s, K=8 | 9 / 10 / 3 | 1,043.91 / 1,088.91 / 773.91 | 25.9% |
| Edge · 120 ms, 25 MiB/s, K=4 | 17 / 18 / 4 | 4,595.62 / 4,715.63 / 3,035.63 | 33.9% |

## Where the benefit ends

| Dense target MiB | Joined body responses | Total GETs A / E2 / joined | Projected parallel WAN ms A / E2 / joined | Local ms A / E2 / joined |
|---:|---:|---:|---:|---:|
| 1 | 8 | 65 / 66 / 10 | 1,043.91 / 1,088.91 / 773.91 | 94.79 / 106.82 / 108.75 |
| 2 | 4 | 33 / 34 / 6 | 840.09 / 885.09 / 750.09 | 75.36 / 118.14 / 81.19 |
| 4 | 4 | 17 / 18 / 6 | 738.19 / 783.19 / 738.19 | 87.21 / 81.16 / 105.59 |
| 8 | 4 | 9 / 10 / 6 | 687.23 / 732.23 / 732.23 | 256.87 / 145.30 / 140.22 |
| 16 | 4 | 5 / 6 / 6 | 684.26 / 729.26 / 729.26 | 153.08 / 209.89 / 202.25 |

When M images need R joined ranges, a first use saves GETs versus A
only if M − R > 1. In this parallel model it must save more than one body
wave to repay the extra E2 metadata wave and 64 bytes. At 4 MiB one
wave is saved, leaving just the header transfer difference. At 8 MiB all
A bodies already fit one WAN wave. At 16 MiB no pair fits the byte limit.
A point takes two requests versus three at every target.

A separate **offline** sensitivity check replays the measured dense 1 MiB
E2 slots under different count caps, retaining the 16 MiB byte limit.

| Section cap | Total GETs | Parallel WAN ms | Serial WAN ms | GET USD / million batches |
|---:|---:|---:|---:|---:|
| 1 | 66 | 1,088.91 | 3,608.91 | 26.40 |
| 2 | 34 | 908.91 | 2,168.91 | 13.60 |
| 4 | 18 | 818.91 | 1,448.91 | 7.20 |
| 8 | 10 | 773.91 | 1,088.91 | 4.00 |
| 16 | 6 | 773.91 | 908.91 | 2.40 |
| 32 | 6 | 773.91 | 908.91 | 2.40 |

At eight sections the bodies already fit one WAN wave. Larger spans can
reduce charges further but concentrate retry work. At 16 sections the
byte limit binds. Only the eight-section cap was timed as joined E2.

## Local costs, cache behavior and correctness

| 1 MiB medians | Local ms A / E2 / joined | CPU ms A / E2 / joined | Allocated B A / E2 / joined | Minor faults A / E2 / joined |
|---|---:|---:|---:|---:|
| Dense | 94.79 / 106.82 / 108.75 | 94.79 / 106.82 / 108.75 | 1,264,736 / 1,222,472 / 1,222,552 | 356 / 348 / 345 |
| Adjacent | 15.07 / 14.17 / 18.31 | 15.08 / 14.18 / 18.32 | 1,213,216 / 1,208,584 / 1,208,664 | 304 / 304 / 302 |
| Scattered | 14.90 / 15.46 / 13.43 | 14.90 / 15.47 / 13.44 | 1,213,216 / 1,208,584 / 1,209,112 | 304 / 304 / 302 |

The dense joined median was 14.7% higher than A locally. Its three samples
were 110.63, 108.75 and 103.33 ms. The active image held 1,048,530 B even
while consuming up to eight sections in one response. Across the run,
peak RSS including the opt-in cache was 101.69 MiB. No measured interval
had major faults. Keep the 464.13 ms first pass and 22.28 ms fully cached
repeat for A in the separate fit sequence. Short samples are noisy and
cannot establish tail latency.

| 1 MiB replay, directory warm | Verified hits | Body GETs A / E2 / joined | Image bytes | Parallel WAN ms A / E2 / joined |
|---|---:|---:|---:|---:|
| 64 MiB after priming even slots 0–6 | 4/8 | 4 / 4 / 4 | 4,194,120 | 85 / 85 / 85 |
| Same eight again | 8/8 | 0 / 0 / 0 | 0 | 0 / 0 / 0 |
| 3 MiB after adjacent eight | 2/8 | 6 / 6 / 2 | 6,291,180 | 105 / 105 / 105 |
| 64 MiB after dense | 64/64 | 0 / 0 / 0 | 0 | 0 / 0 / 0 |

With two verified spares, the replay fetches slots 0–4 together and 7
alone, preserving 5 and 6. The serial WAN estimate drops from 330 to
150 ms. In the partial case the remaining slots 1, 3, 5 and 7 cannot
be combined. Zero projected fetch time still incurs local lookup work.

- Python independently reconstructed every result witness and matched
  all trace offsets, counts, limits, resident bytes and costs. Its dynamic
  programming check covers 2,304 subsets and cap combinations around a
  shorter section. C# compared all 256 masks across three changing cache
  states with the separate reader. Both BLAKE3 and SHA-256 cases include
  alternate physical copies.
- No gap reads, partial GIX verification, aggregate response-sized image
  or unbounded staging. On an interior miss the selected image must still
  validate fully. Corruption in a later child aborts the batch. Tests cover
  cancellation, reentry and reuse after failure. The direct reader,
  Fixed24, GIC, GIX and E2 wire bytes and activation rules are unchanged.
- The next discriminating step is a bounded transport trial with specified
  concurrency, response-size checks, cancellation and retry costs. Compare
  adjacent and scattered keys at fixed transfer volume. Keep the pinned
  directory warm as a separate case. This study leaves #145 open.

## Offline audit

```sh
lab=tools/repository-pack-lab
run=docs/research/results/data/REPO-INDEX-002-20261231-005
python3.14 -B "$lab/v1_ranges.py" "$run" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_range*.py'
```
