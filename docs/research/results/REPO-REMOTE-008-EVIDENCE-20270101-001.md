# REPO-REMOTE-008 · response bytes and request prices

**REPO-REMOTE-008/EVIDENCE-20270101-001** · #13, #148, #146 · 2027-01-01

**ADOPT for sensitivity analysis only.** Measured traffic is an input.
Prices, repeated operation counts and USD/TiB are modelled. No live cloud
services or billing records were used. **DEFER** deployment policy.

## Scope and reproducibility

* `REPO-REMOTE-008/RUN-20270101-001-382b43c-linux-x64`. Clean
  `382b43cc77931f59a935aaa8b2cc0fbc0a9be21a`, Linux x64, AMD EPYC
  9V74, CPython 3.14.10. Calculation started 21:12:48 and finished
  21:12:59 UTC. The first test import on `7905195` selected the wrong
  file named `audit.py` and produced no capture. Both checks are now
  loaded by path. All four control groups passed before recording.
* [Assumptions and reproduction](../../../tools/repository-cost-model/README.md)
  SHA-256 `576ffb47eb0259da4d2ae4a7d44acfc03340fa541de79b31c56116a77a13ead1`.
  [Calculator](../../../tools/repository-cost-model/costs.py) SHA-256
  `1df793161d58ee4b550edacacf7174d07625d7d977b07efff38a224ec27e0336`.
* [Complete results and input pins](data/REPO-REMOTE-008-20270101-001/costs.json)
  SHA-256 `440b6b9e234665ef65823ebdaf152e224c8027cdfb78723fac1e2d4b6b1390dd`.
  The original [004 loopback replay](REPO-REMOTE-004-EVIDENCE-20270101-001.md)
  and [006 provider data](REPO-REMOTE-006-EVIDENCE-20270101-001.md)
  passed their original audits. No attempt to price latencies was made.

For **charged** assume USD 0.40 and 5.00 per million GETs and PUTs plus
0.09 per decimal GB of response body. For **included** assume USD 0.36
and 4.50 per million with zero egress charge. Both charge all attempts.
They omit storage, uploads, processing, headers, TLS and non-data error
bodies. Replicate each operation independently to one TiB of logical
demand. A single TiB-sized restore could amortize metadata very differently.

## One target, local metadata

Each row reconstructs the same 3,830,718 logical bytes. Monetary columns
are USD per logical TiB. The table shows one representative row where
different parallelism or placement produced identical traffic. All
orderings, modes and input hashes remain in the linked data and sources.

| Case | GET | HTTP body B | Charged | Included |
| --- | ---: | ---: | ---: | ---: |
| Single or first location | 32 | 2,366,367 | 64.80 | 3.31 |
| Contiguous over gaps | 8 | 3,967,232 | 103.40 | 0.83 |
| Multipart | 8 | 2,368,246 | 62.10 | 0.83 |
| Multipart with one throttle retry | 9 | 2,368,246 | 62.21 | 0.93 |
| Deliberate covering replica | 1 | 2,366,367 | 61.24 | 0.10 |
| Seed and cache, greedy cover | 9 | 1,742,223 | 46.04 | 0.93 |
| Seed and cache, prefer local | 12 | 1,136,292 | 30.73 | 1.24 |

Fewer requests can cost more if they transfer large gaps. At the charged
rate the savings on 24 requests pay for about 106,667 extra bytes per
operation. The observed 1,600,865-byte gap cost exceeds that allowance.
Multipart has 1,879 extra bytes. The local-first comparison reverses when
egress is included. Pricing a covering replica also needs storage, build,
retention and maintenance costs, which are outside this model.

## Pinned provider phases

Both disposable S3 endpoints have the same counts. G1 is 524,365 B and
G2 is 917,535 B. The G2 clip returns 159,734 B. Cold and delta compositions
include the extra one-byte transport probes used by the measured 006
worker. These projections do not assume any later reader improvements.

| Case | GET | PUT | Response B | Charged | Included |
| --- | ---: | ---: | ---: | ---: | ---: |
| G1 cold | 9 | 0 | 526,464 | 106.90 | 6.79 |
| G1 warm | 3 | 0 | 524,621 | 101.52 | 2.26 |
| G2 update and restore | 10 | 0 | 920,140 | 104.03 | 4.31 |
| G2 held, 4 MiB | 2 | 0 | 917,535 | 99.91 | 0.86 |
| G2 held, 64 KiB | 15 | 0 | 917,535 | 106.15 | 6.47 |
| G2 warm, 4 MiB | 4 | 0 | 917,791 | 100.90 | 1.73 |
| G2 warm, 64 KiB | 17 | 0 | 917,791 | 107.13 | 7.33 |
| G2 warm clip | 4 | 0 | 314,432 | 205.81 | 9.91 |
| G2 commit only | 11 | 10 | 984,036 | 171.32 | 58.67 |

The two warm ref reads double the request count of the held 4 MiB
case. The short clip pays for two physical ranges covering five frames plus
metadata even though the consumer requests only part of the target.
A publisher currently pays for full readback including objects it reuses.
Evaluate any incremental alternative under unchanged verification rules.
