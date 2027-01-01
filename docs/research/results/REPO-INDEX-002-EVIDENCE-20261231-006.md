# REPO-INDEX-002/EVIDENCE-20261231-006 · Mixed BatchLocate on a shared link

Refs [#145](https://github.com/definitely-stable/ChunkShift/issues/145) and
[PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).
ExperimentId `REPO-INDEX-002`.

**Keep A as default. DEFER a universal E2 schedule.** Four concurrent
4 MiB ranges beat two 8 MiB ranges on both mixtures. They tied within the
screen on the dense batch. On scattered keys with gaps, four concurrent
A requests had a lower median than either E2 option.

## Question and method

Does the dense advantage in [007](REPO-INDEX-002-EVIDENCE-20261231-005.md)
survive when all HTTP connections share a byte rate? Follow the
[predeclared schedule and decision rule](../../../tools/repository-pack-lab/V1-BANDWIDTH.md).
Require at least 10% lower median than A at the same concurrency and at
least three wins in four paired rounds. For the two E2 schedules compare
at 5% and three wins. A general preference must pass all three shapes.

* `REPO-INDEX-002/RUN-20261231-008-75a8eb0-linux-x64` at clean commit `75a8eb072b283eeb627b88f609d50ee44968fe98`.
* [Raw workers, commands and source fingerprints](data/REPO-INDEX-002-20261231-008/results.json).
  SHA-256 `350c1b9943aaf7ec7b192f796638d74b1bc3b5feee78c5d4b7f6486df80da099`.
  Definition `6a1e790f60d38f7c7992ac32c281da94f1a58a79df370b91dfdf4c81bdd563c9`.

Linux x64 on AMD EPYC 9V74, .NET SDK 10.0.204, runtime 10.0.8, Release JIT,
tiering off, Python 3.14.10. The shared host had a four-CPU quota. File
pages may be warm. No observation excluded. Samples are too few to
estimate a meaningful p95. All claims below are scoped to this machine.
Run time 122.61 s including setup, validation and warmups. Pin four CPUs.
48 HTTP workers, one timed call after one warmup, balanced positions
and alternating E2 precedence. 27 local workers in three cyclic orders.
Use 1M real positions across 1,024 Fixed24 packs, 64 sections targeting
1 MiB. Every query has 1,000 sorted distinct keys, 750 hits and 250
misses. Full physical answer witnesses matched the Python reference.
Dense touches all 66,986,880 GIX bytes. Both mixtures touch 16,776,480
bytes. Clustered uses runs of 8, 4, 2, 1, 1 sections. Gapped uses one run
of four and 12 isolated sections. No transfer bridges an unrequested gap.

## HTTP/1.1 over IPv4 loopback

8 ms added per reply and **100 MiB/s total** for response bodies. One
origin scheduler charges all sockets in blocks up to 64 KiB. Every worker
touches the full 16 MiB response arena and allows one active 1 MiB GIX.
The peak column reports simultaneous use of the arena. All timed calls
reuse connections and a verified directory. No image survives warmup.
Every selected GIX is fully read, checked against its pin and structurally
verified. K is the observed and permitted peak concurrency.

| Workload | Arm | GETs / waves | MiB/s | Arena peak MiB | Batch ms, median [min–max] | vs matching A | Wins | Client CPU ms | Alloc MiB | Peak RSS MiB | Minor faults |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| dense | A K=2 | 64 / 32 | 49.21 | 2.00 | 1298.23 [1282.93–1416.27] | — | — | 635.51 | 5.53 | 64.92 | 1340 |
| dense | E2 2×8 | 8 / 4 | 63.09 | 15.97 | 1012.52 [840.18–1068.45] | -22.0% | 4/4 | 554.47 | 1.71 | 61.07 | 405 |
| dense | A K=4 | 64 / 16 | 57.48 | 4.00 | 1111.39 [1000.92–1410.28] | — | — | 584.96 | 3.49 | 63.01 | 802 |
| dense | E2 4×4 | 16 / 4 | 63.25 | 15.97 | 1009.99 [806.13–1081.91] | -9.1% | 4/4 | 638.10 | 1.75 | 61.14 | 406 |
| clustered | A K=2 | 16 / 8 | 47.44 | 2.00 | 337.27 [273.95–355.50] | — | — | 170.36 | 2.13 | 61.46 | 535 |
| clustered | E2 2×8 | 5 / 3 | 47.45 | 12.00 | 337.15 [279.41–367.93] | −0.04% | 1/4 | 165.70 | 1.45 | 60.61 | 370 |
| clustered | A K=4 | 16 / 4 | 65.89 | 4.00 | 242.84 [237.10–300.09] | — | — | 109.17 | 1.62 | 61.07 | 402.5 |
| clustered | E2 4×4 | 6 / 2 | 69.89 | 14.00 | 228.91 [218.52–241.23] | -5.7% | 4/4 | 129.12 | 1.33 | 60.62 | 333 |
| gapped | A K=2 | 16 / 8 | 47.15 | 2.00 | 339.35 [304.54–404.03] | — | — | 167.70 | 2.13 | 61.31 | 534.5 |
| gapped | E2 2×8 | 13 / 7 | 45.96 | 5.00 | 348.10 [277.81–527.55] | +2.6% | 2/4 | 185.82 | 2.00 | 61.20 | 500 |
| gapped | A K=4 | 16 / 4 | 60.73 | 4.00 | 263.47 [245.75–285.19] | — | — | 137.37 | 1.62 | 60.98 | 400.5 |
| gapped | E2 4×4 | 13 / 4 | 55.19 | 7.00 | 289.91 [284.88–328.71] | +10.0% | 1/4 | 153.00 | 1.61 | 60.89 | 401 |

Times include planning, transport and checked emission. MiB/s divides
verified GIX bytes by median elapsed. CPU, allocation and process-wide
minor fault deltas are medians. RSS is the maximum across workers,
including warmup and the wait4 high-water mark. No major faults during
the timed calls. No retry, additional connection or directory fetch on a
timed call. Across both phases 144 accepted sockets served 2,096 GETs,
including 1,012 timed GETs. Replay accounted for 3,217,625,088 response
bytes in 49,224 reservations. The rate applies to payload grants, with
no saved idle credit. Header bytes, TCP overhead and scheduling delays
are outside this rate. Client CPU excludes the Python origin.

* **Dense**. E2 2×8 cut GETs from 64 to 8 and elapsed by 22.0% at K=2.
  Only this cell cleared the paired same-K screen. E2 4×4 won all four
  trials against A4 but saved 9.1%, below 10%. Between E2 variants
  the median differed by 0.25% and paired wins were 2–2. Both used
  four waves. Fewer GETs alone do not ensure a faster batch.
* **Clustered**. E2 4×4 beat 2×8 by 32.1% with four wins. It used two
  waves to deliver six ranges versus three waves for five. Against A4
  the advantage was 5.7%, below the screen. The two-lane E2 median
  was within 0.2 ms of A2.
* **Gapped**. E2 4×4 beat 2×8 by 16.7% in median with three wins. Both
  schedules requested the same 13 ranges. A4 with 16 GETs had the same
  wave count as E2 4×4 and won three pairs. Here 4×4 took 10.0% longer.
  The reduction in request count did not offset other costs in this run.

## Sequential local files

Each fresh cursor charges the active image only. No HTTP, extra responses
or parallel reads. Count the logical ranges opened, separately from
low-level file reads. Timings below exclude the separately timed open.
The E2 number is the maximum joined size in MiB.

| Workload | Arm | Ranges | Open ms | Batch ms, median [min–max] | vs matching A | Wins | Client CPU ms | Alloc MiB | Peak RSS MiB | Minor faults |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| dense | A | 64 | 1.392 | 122.28 [113.41–202.68] | — | — | 122.26 | 1.18 | 39.02 | 356 |
| dense | E2 8 | 8 | 0.825 | 155.10 [142.89–162.91] | +26.8% | 1/3 | 154.78 | 1.14 | 39.02 | 345 |
| dense | E2 4 | 16 | 0.911 | 133.53 [123.51–135.17] | +9.2% | 1/3 | 133.53 | 1.14 | 39.02 | 346 |
| clustered | A | 16 | 1.032 | 39.80 [31.33–47.19] | — | — | 39.81 | 1.14 | 39.02 | 345 |
| clustered | E2 8 | 5 | 1.719 | 51.67 [35.13–55.67] | +29.8% | 1/3 | 51.69 | 1.13 | 39.02 | 344 |
| clustered | E2 4 | 6 | 1.067 | 38.69 [34.48–41.46] | -2.8% | 1/3 | 38.69 | 1.13 | 39.02 | 344 |
| gapped | A | 16 | 1.224 | 43.12 [33.25–48.70] | — | — | 42.97 | 1.14 | 39.02 | 345 |
| gapped | E2 8 | 13 | 1.067 | 37.70 [26.99–40.92] | -12.6% | 3/3 | 37.70 | 1.13 | 39.02 | 343 |
| gapped | E2 4 | 13 | 0.686 | 31.10 [27.26–31.84] | -27.9% | 3/3 | 31.11 | 1.13 | 39.02 | 344 |

A had the lowest dense median. Both joined options won all three gapped
pairs. Local clustered 4 MiB won only one pair despite the slightly lower
median. These are warm-file observations. They cannot establish disk-class,
WAN, HTTP/2, TLS, caching or provider behavior. The previous uncapped
series used a different schedule. Do not pool its times with this run.

## Decision and replay

ADOPT direct addressing as the continuing internal reference. DEFER E2
as default and any universal request cap. For remote read-mostly trials
start with 4×4 when locality varies. The 2×8 dense case uses half the GETs
at comparable median latency. Keep the scheduling policy outside the wire.
See [build and compaction](REPO-INDEX-002-EVIDENCE-20261231-007.md)
for the cost of updating such an object.

```sh
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_bandwidth.py" docs/research/results/data/REPO-INDEX-002-20261231-008 --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_bandwidth*.py'
```
