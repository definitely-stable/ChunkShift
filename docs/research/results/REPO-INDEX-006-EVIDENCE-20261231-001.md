# REPO-INDEX-006/EVIDENCE-20261231-001 · Immutable direct segments

Refs #145. **Short resource gate passed. DEFER production selection.**
The fixed-width A candidate recovered all physical answers and met the
[predeclared limits](../../../tools/repository-pack-lab/V1-SEGMENTS.md)
on the tested layouts. Full-image verification made a sparse first sweep
over 200 ranges expensive. This result supports an internal baseline with
a separate investigation of retained-image reuse and cold access.

## Provenance

* REPO-INDEX-006/RUN-20261231-001-65e600d-linux-x64, clean
  `65e600d7c1d120523fa01a1fa389a47225af838e`. No excluded cells.
* [Raw samples, commands, binary and source fingerprints](data/REPO-INDEX-006-20261231-001/results.json).
  File SHA-256 `3897882800d474b4f2e5d350e38a88397662004826fd35d5d27dd0f94b8531bc`.
* Linux x64, AMD EPYC 9V74, quota four CPUs, 32 GiB cgroup. SDK
  10.0.204, .NET 10.0.8 Release JIT with tiering off. Six fresh workers,
  one invocation per operation unless stated. Python 3.14.10 and libzstd
  1.5.7 for the separate reference checks. Timings exclude the oracle.
* Later reader-limit hardening and any later experiments have their own
  revision. These figures describe precisely the recorded commit.

## Rebuild and admission

The hypothesis was that one active range per stable level, direct coordinates,
sparse alternates and external sorting would preserve all locations within
fixed space and memory limits. The driver reused pinned, deterministic
[V1-SCALE](../../../tools/repository-pack-lab/V1-SCALE.md) packs.
The independent Python reader decoded all 1,068,000 physical frames and
compared descriptors, keys and every coordinate including CRC and encoding.
It also rechecked the 64,000 compacted locations. All matched. All source
pack fingerprints remained unchanged.

| Input | Packs | Frames | GIX files | Total B incl. catalog | Rebuild ms | CPU ms | Allocated B | Admission ms | Worker peak MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blake | 16 | 4,000 | 5 | 242,876 | 425.91 | 442.95 | 8,611,576 | 36.60 | 38.31 |
| mixed | 128 | 64,000 | 8 | 3,868,384 | 633.14 | 655.27 | 34,192,664 | 144.76 | 79.36 |
| ceiling | 1,024 | 1,000,000 | 4 | 62,312,224 | 6,539.18 | 6,647.86 | 389,970,384 | 3,056.49 | 244.88 |

Ceiling processed about 152,924 frames/s including pack verification,
sorting, writing, flush and catalog creation. Its small objects hold
8,000,000 decoded bytes in 68,172,032 physical bytes. Each of four ranges
needed all 1,024 descriptors. Sixteen runs wrote 92,000,000 bytes, all
live together. The separate exact coverage pass wrote 91,831,640 bytes
because most ordinals arrived out of order. Both smaller cases stayed in
memory. Allocation is cumulative. Peak RSS covers each entire worker.
These are first invocations including JIT, unsuitable for ranking codecs.

Mixed metadata compaction read 4,007,680 bytes from eight input segments,
wrote 3,867,392 new segment bytes in eight outputs and took 160.78 ms
(148.72 ms CPU). The complete segment descriptor sequence matched a clean
rebuild. Parentage changes CatalogId. The byte counts exclude catalog I/O,
file-system amplification and validation of any existing output. No payload
pack was opened by the compactor.

## Physical metadata scaling

The series wrote, reopened and verified every range of actual index
files. Synthetic ordered keys and descriptor placeholders have no payloads.
The 10M time forecast was 43.46 s against the 90 s guard. All three
increments and queries together took 42.27 s. New work per increment was
1M, 9M and 90M respectively.

| Keys | Ranges | Generation B | New build s | Open catalog ms | Peak RSS so far MiB | Query phase minor faults |
|---:|---:|---:|---:|---:|---:|---:|
| 1M | 2 | 62,019,512 | 0.355 | 10.397 | 327.04 | 47,975 |
| 10M | 20 | 620,194,256 | 2.430 | 0.044 | 593.48 | 94,323 |
| 100M | 200 | 6,201,941,696 | 26.277 | 0.238 | 593.48 | 537,628 |

Allocated filesystem blocks for the 200 GIX files totalled 6,202,163,200
bytes, excluding the catalog. Zero major faults were observed. Faults
are process-wide from before catalog open through the last query. The
implementation uses private byte images. There is no mapped-file RSS.
The first catalog open includes one-time work. The series does not
establish an open-latency curve.

| Keys | First point ms | Warm p50 / p95 µs | Local 1k ms | Local 10k ms | Local 1M ms | Spread 1k ms | Spread opens |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1M | 65.94 | 1.503 / 4.046 | 88.07 | 194.35 | 290.79 | 69.38 | 2 |
| 10M | 51.72 | 1.642 / 3.315 | 76.09 | 91.63 | 340.90 | 896.67 | 20 |
| 100M | 34.28 | 1.413 / 14.862 | 101.60 | 81.86 | 293.14 | 10,180.54 | 200 |

Each point series used one 31,009,596-byte active image and 256 timed
warm queries. The local batches each opened exactly two images at 75%
hits. Spread consumed 998, 980 and 800 hits respectively, including both
endpoints of every range. Each batch began with an empty application
view, possibly warm OS pages, and included the exact streaming checker.
At 100M the spread call loaded 6,201,919,200 bytes and allocated about
5,915 MiB cumulatively. Checking every image dominates this workload.
The measured warm-point percentiles and single batch calls cannot predict
cold storage, remote performance or tail latency under concurrency.

## Sparse locations and 1B arithmetic

| Extra copies per distinct key | Table rows | 1M-key generation B | Extra B vs zero | Verified hits |
|---:|---:|---:|---:|---:|
| 0% | 250 | 62,019,512 | 0 | 1,000,000 |
| 0.1% | 252 | 62,053,664 | 34,152 | 1,001,000 |
| 1% | 254 | 62,359,816 | 340,304 | 1,010,000 |
| 10% | 276 | 65,421,488 | 3,401,976 | 1,100,000 |

The zero-copy catalogs independently reproduced identical bytes. Each
extra adds 34 bytes plus any new 76-byte descriptor rows. The primary
cost is 62 B. The local layouts stayed below 72 B/key with auxiliary
tables. Peak RSS in the copies worker was 497.87 MiB.

**1B is projected.** For 2,000 ranges with no copies the formula
`96 + 208S + 62N + 34C + 76ΣPᵢ` gives 62,019,416,096 B with 125
local pack rows per range and 100,000,416,096 B with all 250,000 packs
per range. Only the last high-fan-out range was constructed, 50,000,096
bytes. All 500,000 addresses matched. Open took 221.11 ms and worker peak
RSS was 250.75 MiB. The view budget applies to simultaneous segment images
in a read view, separately from the writer and validation scratch.

Pack locality can therefore change the global storage cost substantially.
Do not apply the 72 B/key local result to arbitrary pack placement. No
full 1B I/O, RSS or lookup time is claimed. Next, measure reuse on a
small repeated window and retain compulsory full-image reads as a control.

## Offline check

```sh
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_segments.py" docs/research/results/data/REPO-INDEX-006-20261231-001 --audit
python3.14 -B -m unittest discover -s "$lab" -p test_v1_segments.py
```
