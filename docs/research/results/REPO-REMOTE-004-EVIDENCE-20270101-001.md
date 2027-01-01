# REPO-REMOTE-004 · Ordered reconstruction over disjoint physical ranges

**REPO-REMOTE-004/EVIDENCE-20270101-001** · #148, #146 and #13 · 2027-01-01

**ADOPT** a shared transport-neutral plan and the explicit opt-in multipart
path for compatible endpoints. **DEFER** automatic policy selection.
One synthetic repeated range cannot establish a universal coalescing gap,
preferred concurrency or production remote throughput.

## Data and method

[Protocol](../../../tools/repository-verification-lab/RECONSTRUCTION.md) ·
[Worker](../../../tools/repository-verification-lab/PlanTrial.cs) ·
[Independent audit](../../../tools/repository-verification-lab/audit_plan.py) ·
[Raw TSV](data/REPO-REMOTE-004-20270101-001/raw.tsv.gz) · [Attempts](data/REPO-REMOTE-004-20270101-001/runs.json)

* `REPO-REMOTE-004/RUN-20270101-001-03c6281-linux-x64` · not-started
* `REPO-REMOTE-004/RUN-20270101-002-03c6281-linux-x64` · rejected
* `REPO-REMOTE-004/RUN-20270101-003-9687019-linux-x64` · passed

The first launch did not run the worker. The second stopped at manifest
admission. Reordering chunks can change the byte inspected to determine
the previous cut. The independent scalar implementation also rejected
the proposed reordered sequence. The revised fixture selects a repeated
interval with a matching first byte at the join and checks the full list
of cuts. No acceptance criterion changed. Only the third attempt contains
any restore or lookup samples.

Clean source [9687019](https://github.com/definitely-stable/ChunkShift/tree/968701936d93fa320af2b93544697afd207e20da),
SDK 11.0.101, .NET 10.0.16 X64, Linux x64, AMD EPYC 9V74 80-Core Processor.
One process with two logical processors, CPU affinity 0–3, 512 MiB GC
heap cap, 90 CPU seconds and 180 wall seconds. Peak process RSS
170,556 KiB includes the test origin and fixture.
Use a scratch directory with room for both placements. No paid endpoints,
NVMe claim, DNS, TLS, provider billing or WAN emulation. The origin waits
2 ms before responding. Methods run in both orders. Each pair gets a
fresh reader and session and immediately repeats the request. This is
a shared host and a small diagnostic trial. No timing threshold.

## Exact results

All 44 outputs equal the same 3,830,718-byte slice of 40 occurrences,
including partial first and last chunks and 8 repeats. The Python check
regenerates the source, FastCDC cuts and expected SHA-256 independently.
It recomputes transfer geometry from measured stored frame lengths and
checks the 16 separate lookup controls, intervals, limits and retries.
Every output byte in a forward window waits for verification. The
window held 3,830,718 bytes in each case.

Counts describe a successful restore. The throttle case adds a 429 and
one retry to each first request. Its table row shows repeat counts.
Payload covers local and remote pack ranges. HTTP counts the entity body
including MIME framing, excluding HTTP headers. Verified counts raw
repository frame bytes. First and total columns show min–max across
the four observations in ms. First starts at the range executor and
total starts before logical range resolution.

| Mode | Packs | Ranges | Local reads | GETs | Payload B | HTTP B | Verified B | First ms | Total ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| local | 8 | 32 | 32 | 0 | 2,366,367 | 0 | 3,148,911 | 2.24–173.87 | 14.24–295.40 |
| single | 8 | 32 | 0 | 32 | 2,366,367 | 2,366,367 | 3,148,911 | 7.08–746.09 | 96.18–943.82 |
| single4 | 8 | 32 | 0 | 32 | 2,366,367 | 2,366,367 | 3,148,911 | 8.58–12.77 | 67.64–109.36 |
| merge | 8 | 8 | 0 | 8 | 3,967,232 | 3,967,232 | 3,148,911 | 12.36–24.39 | 40.35–88.50 |
| batch | 8 | 32 | 0 | 8 | 2,366,367 | 2,368,246 | 3,148,911 | 11.81–91.62 | 53.24–224.10 |
| batch4 | 8 | 32 | 0 | 8 | 2,366,367 | 2,368,246 | 3,148,911 | 12.02–29.88 | 45.86–65.45 |
| primary | 8 | 32 | 0 | 32 | 2,366,367 | 2,366,367 | 3,148,911 | 6.98–83.15 | 293.99–1063.50 |
| cover | 1 | 1 | 0 | 1 | 2,366,367 | 2,366,367 | 3,148,911 | 13.18–127.49 | 21.86–288.15 |
| mixed | 1 | 9 | 0 | 9 | 1,742,223 | 1,742,223 | 2,312,767 | 1.14–32.48 | 44.78–191.17 |
| prefer | 3 | 20 | 8 | 12 | 1,742,223 | 1,136,292 | 2,312,767 | 1.53–7.30 | 67.78–144.94 |
| throttle | 8 | 32 | 0 | 8 | 2,366,367 | 2,368,246 | 3,148,911 | 16.52–26.89 | 87.93–110.23 |

* Grouping four ranges per pack changes 32 GETs to 8. MIME framing adds
  1,879 B. Coalescing across the gaps also uses 8 GETs, at the cost of
  1,600,865 extra payload bytes. Additional slots leave byte counts intact.
* With the deliberate extra location, greedy cover uses one contiguous
  GET. The first-eligible baseline still uses 32. The extra pack consumes
  physical storage, which is outside the timing comparison.
* Four seed and four cache hits per mixed request leave 24 repository
  keys. Preferring two local packs saves 605,931 HTTP bytes while increasing
  the GET count from 9 to 12. Neither ordering dominates both metrics.
* The 429 cases reduce the active request limit and complete without
  publishing partial bytes. All other cases have zero application retries.
  Failure, alternate and watchdog behavior are covered by separate tests.

## Index controls

One point lookup per distinct key compared with a single sorted BatchLocate
on newly opened views. The table shows median microseconds of two orders.
The comparison covers 32 queried keys in each row. Neither the tiny
segments nor the short JIT run support a large-index speed claim.

| Physical hits | Access | Verified A image B | Point µs | Batch µs |
| ---: | --- | ---: | ---: | ---: |
| 32 | first | 4,672 | 2198.9 | 1007.0 |
| 32 | repeat | 0 | 127.2 | 67.9 |
| 64 | first | 5,836 | 243.8 | 170.6 |
| 64 | repeat | 0 | 225.4 | 115.4 |

## Reproduction and integrity

1. Build `tools/repository-verification-lab` in Release for net10.0 at
   the measured source. Set the three controls recorded in the attempt,
   including affinity where available.
2. Run `dotnet ChunkShift.Repository.VerificationLab.dll plan` in the
   build directory with stdout redirected to a fresh TSV file. Timings
   are in ticks of 100 ns. The final field contains per-attempt completion
   time, attempt number, parts, concurrency, limit, outcome and duration.
   The [audit](../../../tools/repository-verification-lab/audit_plan.py)
   defines the remaining columns.
3. At the evidence revision, run the audit with that path. Use
   `python3 -B -m unittest discover -s tools/repository-verification-lab -p test_plan.py`
   to recheck the archived trial and the negative controls.

SHA-256 of attempts `823d629c8dd4bafc32b19bba578cd0320ae26f99fdbad47ca23d27e25b300fdd`.
Compressed TSV `05b3115f5a87e99f702e4137f0b599bb0f9b876b6743bb01c430cfce77a1eabc`.
Original TSV `dd48c2a36f1cbb41c4f5235afe94edbe538f4c22d3fb80a5396968d56ddfc2a2`.

## Review confirmation

After review, `REPO-REMOTE-004/RUN-20270101-004-48e8cb5-linux-x64` replayed the same
geometry, orders and attempt budget at `48e8cb5`. It covered
all 44 restorations and 16 lookup controls. This revision splits at the
actual endpoint cap, declines a gap that would save no transfer, keeps
the final stream write under the progress timer and redacts renewal
failures. The individual tests include the two one-byte frames that
would have triggered 65 GETs after an unprofitable merge.

The independent checker now derives the exact MIME overhead from the
eight pack lengths, frame positions and ASCII part headers. It rejects
a one-byte counter error. The original and confirmation trials agree on
all byte, lookup, selection, transport and output counters and digests.
Each four-part batch series accounts for exactly 1,879 MIME bytes across
eight packs. Only times, allocations and attempt timelines differed.
On this shared host the confirmation took 44.08 s wall, 11.23 s CPU,
and peaked at 232,808 KiB RSS. Do not combine timings across host loads.

[Confirmation bytes](data/REPO-REMOTE-004-20270101-001/raw-004.tsv.gz) ·
SHA-256 `2a94b46842292fcd61a072b14320e57d8ca16abb55fdd5fb16792850a9b5b232` compressed and
`5caf3565f1ff6e7c5210d4ca1d6fe1f3a8cbacee79455b4b3e77ad2fb3dc4153` uncompressed.
