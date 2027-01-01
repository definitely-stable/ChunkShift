# A2.4d holdout read pair on Linux x64

**REPO-COMP-005/EVIDENCE-20270101-001** · Refs #138, #144, #10

[Preregistered protocol](../../../tools/repository-a24d-pair/PROTOCOL.md) ·
[Capture and replay](../../../tools/repository-a24d-pair/README.md) ·
[Original A2.4d](REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md) ·
[Hosted gate](REPO-COMP-138-DECISION-20261227-001.md#5-remaining-open-gates-before-production-default-promotion)

**DEFER any default change.** This local control tests whether the historical
accelerated read comparison and independent audits fit a two-minute hosted
trial. Approval requires every scheduled sample, case and audit without
exclusion. The protocol sets no speed threshold. The 2026 Windows workstation
and this single shared Linux host cannot establish a cross-platform result.

## Source and execution

* Run `REPO-COMP-005/RUN-20270101-001-29c57dc-linux-x64` on clean
  `29c57dc80e05512ae6e3c508fb2e1f3d2ce403a8`. Protocol committed at
  `50539817c07422f366baff3cdaae556a425fb7d5`.
* Historical Core, P0 and A2.4d source
  `73dae5419327e337089e3d747ecf3c2faa52cad5` (#626). Reusing the current
  P0 reader would change the measured logical hash path. The historical
  reader initializes a digest per read. The focused driver keeps the original
  timed read and profiling methods intact. Its variant list and measurement
  history differ from the full sweep.
* SDK 11.0.101, Release JIT .NET 10.0.16, Blake3 3.1.0, ZstdSharp.Port 0.9.1,
  CPython 3.14.10 and stdlib zstd 1.5.7. AMD EPYC 9V74, Linux x64, one CPU
  via taskset and `DOTNET_PROCESSOR_COUNT=1`. Shared machine, concurrent
  work on other CPUs, warm page cache. Hardware CRC32C `sse42-x64` in both
  readers. Only the P0 encoder uses portable CRC32C.
* Started 2027-01-01 23:19:00 UTC. Clean staged tree from the historical
  project, local offline NuGet cache and SDK supplied by the measuring
  checkout. The build took 45.64 seconds separately. The .NET worker took
  50.26 seconds and independent audit plus cleanup took 23.19 seconds,
  **73.45 seconds total**. All 16 cells, 48 encodes, 16 full warmups,
  80 measured observations and four separate profiles passed on the first
  run. No exclusions.
* [Compact measurements and embedded host record](data/REPO-COMP-005-20270101-001/linux-x64.json.gz)
  SHA-256 `ea2409e5dd05ea865eac96f78aefbf4223cb62b50fada70e63c7a46db801c132`.
  Definition `316499b2ea7f4f371d6dc5eb7781fc2898f420a53b1c59fc130b5cfd421cf039`.
  Replay the summaries with
  `python3.14 -I -S -B tools/repository-a24d-pair/check.py docs/research/results/data/REPO-COMP-005-20270101-001/linux-x64.json.gz`.
  Use the capture procedure with an unused serial to repeat the image checks.
  The record contains hashes and frame lengths. It omits original bytes.

## Invariants

The six-version CDC scans excluded calibration keys. Each suite produced
470 unique holdout chunks totaling 37,477,358 bytes across the four families.
Both suites reproduced all published logical SHA-256 prefixes, counts and
two-decimal size savings. The new capture also records full logical,
random-output, key, payload and file digests. Both suites agree on the
full logical and random-output digests and payload bytes by digest. The
historical report only published prefixes for these logical streams.

| Family | Z1-L3 payload B | Raw groups | Physical savings | Historical P0-equivalent | Random fetch ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| code-text | 856,963 | 0/156 | 93.070% | 93.110% | 0.0683 |
| managed-binary | 6,207,583 | 0/177 | 50.572% | 50.617% | 0.4918 |
| game-asset-mixed | 5,362,561 | 27/71 | 22.149% | 22.183% | 0.7675 |
| incompressible-ctrl | 5,418,892 | 66/66 | −0.040% | 0.000% | 1.0000 |

Every random and sequential decode ratio was 1.0. Across measured blocks
and warmups the readers returned 2,013,361,176 random bytes and 899,456,592
sequential bytes. Both C# paths verified logical ChunkIds and aggregate
SHA-256 digests. Python verified all eight P0 controls and eight CSCLAB03
images using separate parsers, CRC32C, libzstd, exact ordered IDs and
lengths, sequential and seeded random output SHA-256. The SHA-256 suite
also had independent per-chunk hashing. Python matched the BLAKE3 IDs
between the formats without independently computing BLAKE3. Flipping the
first payload byte failed both parsers on CRC even after resealing the
CSCLAB03 image.

## Timings

Each timing cell shows median block p50 / median block p95 in microseconds
and the minimum–maximum block p95. Each measured block used 256 draws.
Ratios use unrounded five-block medians of Z1-L3 divided by C0H.
Smaller random ratios and larger throughput ratios favor Z1-L3.

| Suite | Holdout | C0H random µs | Z1-L3 random µs | p95 ratio | Sequential MiB/s C0H / Z1-L3 | Throughput ratio |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| blake3 | code-text | 72.87 / 375.66 (197.97–935.59) | 258.06 / 704.36 (581.93–1296.16) | 1.875 | 510.6 / 222.1 | 0.435 |
| blake3 | managed-binary | 67.25 / 267.39 (164.51–339.58) | 349.46 / 1318.74 (1129.77–4538.98) | 4.932 | 350.8 / 134.8 | 0.384 |
| blake3 | game-asset-mixed | 99.26 / 1237.01 (272.00–2549.65) | 360.79 / 3043.60 (829.98–5338.56) | 2.460 | 227.7 / 70.8 | 0.311 |
| blake3 | incompressible-ctrl | 82.56 / 468.90 (188.89–4193.31) | 77.92 / 1327.73 (236.41–3360.32) | 2.832 | 111.9 / 432.9 | 3.869 |
| sha256 | code-text | 93.39 / 762.75 (278.13–890.98) | 117.64 / 1476.42 (289.48–2633.39) | 1.936 | 241.0 / 203.8 | 0.846 |
| sha256 | managed-binary | 77.12 / 186.34 (174.33–617.69) | 159.49 / 448.16 (361.59–8169.11) | 2.405 | 497.7 / 290.8 | 0.584 |
| sha256 | game-asset-mixed | 100.01 / 1314.08 (247.06–2518.38) | 178.66 / 546.90 (450.11–9340.39) | 0.416 | 245.7 / 380.4 | 1.548 |
| sha256 | incompressible-ctrl | 93.59 / 375.38 (183.70–2239.21) | 81.74 / 312.23 (151.60–1388.08) | 0.832 | 361.6 / 435.4 | 1.204 |

**Timing is inconclusive.** Even on the BLAKE3 control with no compressed
frames, C0H block p95 ranged from 188.89 to 4,193.31 µs and the Z1-L3 p95
ratio reached 2.832. The earlier workstation reported 0.91 there. The
SHA-256 game holdout ratio also reversed direction from 1.53 to 0.416.
Competing builds and tests, timer placement and JIT history limit
attribution. No observation was discarded to recover the earlier ranking.

The separate profiler attributed 79.35% and 73.06% of instrumented
BLAKE3 stage time to decoding code and managed binaries, respectively.
The corresponding SHA-256 shares were 44.30% and 47.94%. These are summed
instrumented times from separate passes, outside the p95 samples.

| Range of per-cell statistics | C0H | Z1-L3 |
| --- | ---: | ---: |
| Verify wall ms | 18.993–37.107 | 11.197–98.481 |
| Encode CPU ms | 70.77–136.98 | 25.31–270.80 |
| Sequential CPU ms | 14.24–49.76 | 11.89–83.14 |
| Allocation B per 256 random reads | 18,753,904–24,491,904 | 18,669,936–24,406,704 |
| Allocation B per sequential pass | 5,461,904–12,711,056 | 5,440,256–12,652,776 |
| Compressed reader payload scratch B | 0 | 160,209–438,082 |

The recorded median peak working set was 245,497,856 B in every cell.
It is a shared process maximum, including corpus preparation. It cannot
establish per-lane memory consumption or production limits.

## Remaining work

Run the [same two-lane capture](../../../.github/workflows/repository-a24d-pair.yml)
on Linux x64, Linux ARM64 and Windows x64, then compare the three compact
records with `check.py`. Evaluate the dispersion and per-suite directions
individually. Full workstation reproduction, local assembly cross-checks,
calibration timings, all other levels, guard sweeps and repacking are outside
the focused comparison. Retain the original rule of strictly smaller payload
for this historical matrix. The 500 bps runtime option and Fixed24 physical
geometry have separate evidence. This experiment supplies no wire freeze or
production-default decision.
