# CORE-VERIFY-004 — speed and cost of public file verification

| Field | Value |
| --- | --- |
| EvidenceId | `CORE-VERIFY-004/EVIDENCE-20261230-601` |
| Decision | DEFER the positional path for transfer |
| Issues and PRs | #186, #152, #631, #633 and #634 |
| Date | 2026-12-30 |

## Question and rules

A launcher has a trusted manifest and wants to check the installed bytes.
Can it save time by verifying the recorded lengths and IDs? Is a pool of
positional workers justified over the independent sequential stream path?
The new [package protocol](../../benchmarks/CORE012-PAIR-PROTOCOL.md)
preserves CORE-VERIFY-003. The primary is a read-only 256 MiB BLAKE3
file. Require a median paired throughput ratio ≥1.05 and lower bound >1.
Protect CPU and wall separately, each upper cost bound ≤1.05. Include
eight simultaneous files, sequential streams and SHA-256. Keep a direct
comparison with the same verification semantics.

The methods differ. Strict runs CDC and requires canonical boundaries.
Integrity on a valid manifest checks the bytes according to the supplied
records. It leaves `ContentBoundariesVerified` false. D1 passes only the
latter. Applications requiring the declared profile must stay on strict
verification. The invalid-manifest fallback can run CDC if rewind is
possible or if no content has been consumed. See the [fault record](CORE-VERIFY-004-EVIDENCE-20261230-501.md)
for flags, non-seekable cases, arithmetic, growth and cancellation.

## Compared lanes and runs

Use RunIds `CORE-VERIFY-004/RUN-20261230-NNN-REV-RID`. The paired
archives give exact IDs, dependencies, commands, arm order, raw rows and
summaries. The local and hosted comparisons address different package
compositions and are never pooled.

| NNN | REV | RID | .NET | Question | Processes per RID |
| --- | --- | --- | --- | --- | ---: |
| 601 / 603 | 3ee4a1e | linux-x64 | 10.0.8 / 8.0.34 | methods | 120 each |
| 602 / 604 | 3ee4a1e | linux-x64 | 10.0.8 / 8.0.34 | W caps | 80 each |
| 732 / 742 | c0e57ff | linux-x64, linux-arm64, win-x64 | 10.0.16 / 8.0.34 | methods | 120 each |

The [local comparisons](core012/paired-x64.zip) used SDK 10.0.204,
EPYC 9V74, a four-CPU quota and the 3.1.0, large-read, automatic scanner.
These runs predate the separate fix for an exception thrown by a
registered cancellation callback. The [hosted measurements](core012/verify-hosted.zip)
use the corrected verifier, scalar scanner, original read size, managed
3.0.2, writer A, original return policy, pending-file correction and
ZstdSharp.Port 0.8.8. SDK 10.0.405, four logical processors on each
runner, EPYC 7763 and Neoverse-N2 on Ubuntu 24.04, AMD64 Family 25
Model 1 on Windows Server 2025. The [job records](core012/verify-hosted.json)
identify the source under test, loaded libraries and artifact digests
for [run 52751421629](https://github.com/definitely-stable/ChunkShift/actions/runs/52751421629).
SHA-256 of the hosted series ZIP is
`ddee3ae669295de67cdc21b7aace9c50278518565785b6682a0b0895196c726b`.

D is the actual integrity call on a concrete read-only FileStream.
S is the same API on a FileStream subclass. That calls the independent
sequential implementation. T is strict VerifyAsync on a concrete file.
Workers use positional reads only for supported files larger than 4 MiB.
W=1 retains the producer, queue and positional reads. It is distinct from S.
W=4 is a cap with up to 16 MiB requested per verification plus descriptors.
The [measured pressure](CORE-VERIFY-004-EVIDENCE-20261230-501.md)
reached 664 MiB at 43 overlapping calls and 1 GiB under a K=64 barrier.

## Reproduction

Use the [package procedure](../../../benchmarks/core012/README.md).
For the local screen use `3ee4a1ee0574c1cb331a8ffec440851006068a0e`,
packages at `b81d16bdb92457276d3bcf3c1ff11adb209142e5`, lanes
`published na w1 w2` and groups `verify` and `workers`, one fresh
output per framework and group. The [hosted wrapper](https://github.com/definitely-stable/ChunkShift/blob/dc5830aa764010e80631aacf32d003d93f994520/.github/workflows/core012-consumers.yml)
pins `c0e57ff9bc3bb2384a2c2672b090efe04fca20d1`.
Use fresh run numbers and local package versions for a replay.

```bash
d=benchmarks/core012
python3.14 -B "$d/qualify.py" --mode verify --scope integrity --tfm net10.0 \
  --number "$n" --batch "$batch" --rid "$rid" --out "$work"
python3.14 -B "$d/collect.py" --hosts "$work/hosts" --corpus "$work/corpus" \
  --out "$work/paired8" --group verify --selected selected --number "$((n+10))" --tfm net8.0
python3.14 -B "$d/evaluate.py" "$work/paired8"
python3.14 -B "$d/check_stage.py" --work "$work" --run-number 6
```

At the integrated review revision recompute the comparisons from the
original rows.

```bash
for series in paired-x64 verify-hosted
do
  python3.14 -B benchmarks/core012/evidence.py "docs/research/results/core012/$series.zip" --repeat
done
```

Use n=10 matched blocks of fresh JIT processes per case. Reverse the whole
order on alternating blocks. Warm up the call in each process, pre-read
the files and time two passes over the data, 512 MiB total. OS cache state
is unknown. Count all process threads. Median of paired ratios and 95%
bootstrap intervals, 10,000 resamples of complete blocks with seed
20261230. Per-lane p95 is descriptive. No samples dropped.

## BLAKE3 at 256 MiB

Absolute throughput in GiB/s p50 / p95. The other columns are paired
throughput ratios, greater is faster.

| NNN | RID | T | S | D | D/T | S/T | D/S |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 601 | linux-x64 | 1.167 / 1.239 | 1.933 / 2.240 | 4.519 / 6.823 | 3.916 [2.592, 5.374] | 1.685 [1.482, 1.748] | 2.495 [1.516, 3.146] |
| 603 | linux-x64 | 0.821 / 1.236 | 1.062 / 1.996 | 2.868 / 5.729 | 3.154 [2.093, 5.924] | 1.119 [1.003, 2.115] | 2.530 [1.967, 3.249] |
| 732 | linux-x64 | 0.760 / 0.804 | 1.288 / 1.316 | 3.330 / 3.401 | 4.385 [4.248, 4.651] | 1.701 [1.638, 1.866] | 2.580 [2.473, 2.617] |
| 732 | linux-arm64 | 0.658 / 0.667 | 0.963 / 0.971 | 3.706 / 3.739 | 5.608 [5.580, 5.681] | 1.465 [1.450, 1.480] | 3.866 [3.780, 3.883] |
| 732 | win-x64 | 1.195 / 1.285 | 2.566 / 2.887 | 5.353 / 6.027 | 4.330 [4.279, 4.514] | 2.129 [2.054, 2.283] | 2.061 [1.888, 2.234] |
| 742 | linux-x64 | 0.621 / 0.632 | 0.985 / 1.012 | 2.509 / 2.662 | 4.100 [4.033, 4.183] | 1.606 [1.572, 1.631] | 2.580 [2.492, 2.631] |
| 742 | linux-arm64 | 0.220 / 0.220 | 0.253 / 0.254 | 0.959 / 0.966 | 4.368 [4.347, 4.392] | 1.150 [1.149, 1.153] | 3.795 [3.784, 3.813] |
| 742 | win-x64 | 1.221 / 1.250 | 2.623 / 2.915 | 5.793 / 6.311 | 4.766 [4.585, 4.885] | 2.160 [2.084, 2.307] | 2.152 [2.051, 2.330] |

CPU in seconds/GiB p50 / p95. D/S is paired CPU cost. Deltas are paired
D minus S medians. RSS is observed after one second of natural idle.
The maximum number of active arrays and the last GC heap sample have
different meanings from allocation and idle RSS.

| NNN | RID | T | S | D | D/S CPU | Δ B/file | Δ idle MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 601 | linux-x64 | 1.344 / 1.539 | 0.601 / 1.339 | 0.862 / 2.076 | 1.328 [1.113, 1.922] | +6,242,132 | +25.33 |
| 603 | linux-x64 | 1.780 / 4.060 | 1.260 / 2.020 | 1.330 / 2.960 | 1.152 [0.841, 1.491] | +6,316,056 | +24.60 |
| 732 | linux-x64 | 2.399 / 2.726 | 1.088 / 1.158 | 1.160 / 1.319 | 1.069 [1.036, 1.211] | +6,228,660 | +24.00 |
| 732 | linux-arm64 | 2.364 / 2.525 | 1.329 / 1.415 | 1.028 / 1.079 | 0.784 [0.750, 0.803] | +4,134,314 | +21.30 |
| 732 | win-x64 | 1.188 / 1.344 | 0.406 / 0.469 | 0.469 / 0.562 | 1.154 [1.000, 1.199] | +4,129,428 | +20.68 |
| 742 | linux-x64 | 2.730 / 2.860 | 1.310 / 1.420 | 1.540 / 1.720 | 1.163 [1.121, 1.244] | +6,229,378 | +25.18 |
| 742 | linux-arm64 | 7.040 / 7.060 | 4.160 / 4.200 | 4.040 / 4.080 | 0.971 [0.967, 0.974] | +7,278,752 | +27.16 |
| 742 | win-x64 | 1.156 / 1.250 | 0.406 / 0.469 | 0.531 / 0.625 | 1.310 [1.091, 1.439] | +4,131,862 | +20.88 |

## Protected costs

Count of cases passing both bounds. Parentheses give the largest upper
wall and CPU bounds among the four cases. Different rows may supply the
two maxima.

| NNN | RID | D/T | S/T | D/S |
| --- | --- | ---: | ---: | ---: |
| 601 | linux-x64 | 4/4 (0.820, 1.046) | 3/4 (1.187, 1.092) | 1/4 (1.085, 1.922) |
| 603 | linux-x64 | 3/4 (0.737, 1.234) | 4/4 (1.003, 1.038) | 1/4 (1.146, 1.491) |
| 732 | linux-x64 | 4/4 (0.526, 0.520) | 4/4 (0.611, 0.496) | 2/4 (1.047, 1.211) |
| 732 | linux-arm64 | 4/4 (0.613, 0.606) | 4/4 (0.690, 0.598) | 4/4 (0.978, 0.986) |
| 732 | win-x64 | 4/4 (0.582, 0.650) | 4/4 (0.618, 0.593) | 1/4 (1.230, 1.235) |
| 742 | linux-x64 | 4/4 (0.555, 0.570) | 4/4 (0.636, 0.521) | 2/4 (1.040, 1.244) |
| 742 | linux-arm64 | 4/4 (0.844, 0.878) | 4/4 (0.972, 0.906) | 4/4 (0.943, 0.981) |
| 742 | win-x64 | 4/4 (0.586, 0.616) | 4/4 (0.627, 0.598) | 1/4 (1.146, 1.439) |

All eight-file comparisons and any additional single-file misses are
shown below. Sizes in MiB. Ratios compare D against S at identical
integrity semantics. Lower is better for costs.

| NNN | RID | Files | Suite | Throughput | Wall cost | CPU cost | Guard |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| 601 | linux-x64 | 1 × 256 | BLAKE3 | 2.495 [1.516, 3.146] | 0.401 [0.318, 0.660] | 1.328 [1.113, 1.922] | DEFER |
| 601 | linux-x64 | 8 × 32 | BLAKE3 | 1.324 [0.932, 2.198] | 0.774 [0.498, 1.085] | 0.895 [0.602, 1.219] | DEFER |
| 601 | linux-x64 | 8 × 32 | SHA-256 | 1.475 [0.971, 1.867] | 0.680 [0.551, 1.054] | 0.817 [0.618, 1.134] | DEFER |
| 603 | linux-x64 | 1 × 256 | BLAKE3 | 2.530 [1.967, 3.249] | 0.396 [0.308, 0.529] | 1.152 [0.841, 1.491] | DEFER |
| 603 | linux-x64 | 1 × 256 | SHA-256 | 3.623 [2.844, 4.137] | 0.276 [0.242, 0.358] | 0.879 [0.765, 1.084] | DEFER |
| 603 | linux-x64 | 8 × 32 | BLAKE3 | 1.410 [0.873, 1.622] | 0.710 [0.620, 1.146] | 0.782 [0.664, 1.278] | DEFER |
| 603 | linux-x64 | 8 × 32 | SHA-256 | 1.282 [1.188, 1.668] | 0.780 [0.600, 0.842] | 0.902 [0.767, 1.010] | PASS |
| 732 | linux-x64 | 1 × 256 | BLAKE3 | 2.580 [2.473, 2.617] | 0.388 [0.382, 0.405] | 1.069 [1.036, 1.211] | DEFER |
| 732 | linux-x64 | 8 × 32 | BLAKE3 | 0.988 [0.955, 1.033] | 1.012 [0.969, 1.047] | 1.029 [1.002, 1.064] | DEFER |
| 732 | linux-x64 | 8 × 32 | SHA-256 | 1.054 [1.032, 1.085] | 0.949 [0.922, 0.970] | 0.983 [0.973, 0.999] | PASS |
| 732 | linux-arm64 | 8 × 32 | BLAKE3 | 1.066 [1.022, 1.086] | 0.938 [0.921, 0.978] | 0.973 [0.968, 0.986] | PASS |
| 732 | linux-arm64 | 8 × 32 | SHA-256 | 1.068 [1.050, 1.109] | 0.936 [0.902, 0.953] | 0.958 [0.946, 0.966] | PASS |
| 732 | win-x64 | 1 × 256 | BLAKE3 | 2.061 [1.888, 2.234] | 0.486 [0.448, 0.530] | 1.154 [1.000, 1.199] | DEFER |
| 732 | win-x64 | 1 × 256 | SHA-256 | 2.963 [2.839, 2.988] | 0.338 [0.335, 0.352] | 1.143 [1.000, 1.200] | DEFER |
| 732 | win-x64 | 8 × 32 | BLAKE3 | 0.885 [0.814, 0.913] | 1.131 [1.095, 1.230] | 1.000 [0.875, 1.235] | DEFER |
| 732 | win-x64 | 8 × 32 | SHA-256 | 1.002 [0.978, 1.024] | 0.998 [0.977, 1.023] | 0.981 [0.917, 1.000] | PASS |
| 742 | linux-x64 | 1 × 256 | BLAKE3 | 2.580 [2.492, 2.631] | 0.388 [0.380, 0.401] | 1.163 [1.121, 1.244] | DEFER |
| 742 | linux-x64 | 8 × 32 | BLAKE3 | 1.043 [0.965, 1.076] | 0.959 [0.929, 1.040] | 1.000 [0.980, 1.088] | DEFER |
| 742 | linux-x64 | 8 × 32 | SHA-256 | 1.045 [1.036, 1.067] | 0.957 [0.938, 0.965] | 0.976 [0.955, 0.977] | PASS |
| 742 | linux-arm64 | 8 × 32 | BLAKE3 | 1.109 [1.083, 1.138] | 0.902 [0.879, 0.923] | 0.972 [0.967, 0.981] | PASS |
| 742 | linux-arm64 | 8 × 32 | SHA-256 | 1.075 [1.061, 1.096] | 0.930 [0.913, 0.943] | 0.957 [0.914, 0.971] | PASS |
| 742 | win-x64 | 1 × 256 | BLAKE3 | 2.152 [2.051, 2.330] | 0.465 [0.430, 0.488] | 1.310 [1.091, 1.439] | DEFER |
| 742 | win-x64 | 1 × 256 | SHA-256 | 2.876 [2.793, 2.936] | 0.348 [0.341, 0.358] | 1.143 [0.962, 1.239] | DEFER |
| 742 | win-x64 | 8 × 32 | BLAKE3 | 0.948 [0.873, 1.036] | 1.056 [0.966, 1.146] | 1.000 [0.833, 1.062] | DEFER |
| 742 | win-x64 | 8 × 32 | SHA-256 | 0.996 [0.973, 1.035] | 1.004 [0.967, 1.027] | 0.906 [0.867, 1.001] | PASS |

## Worker sensitivity on the local 3.1.0 screen

For each BLAKE3 comparison with S, show throughput with its interval,
then upper bounds on wall / CPU cost. Smaller caps alone cannot meet
the full guard in both frameworks. No global setting or worker control
is proposed.

| NNN | Files in MiB | W=1 | W=2 | W=4 |
| --- | --- | ---: | ---: | ---: |
| 602 | 1 × 256 | 0.917 [0.819, 1.067] · 1.221 / 1.556 | 1.439 [0.948, 1.712] · 1.120 / 2.206 | 2.618 [2.251, 2.810] · 0.454 / 1.548 |
| 602 | 8 × 32 | 1.244 [0.875, 1.525] · 1.143 / 1.295 | 1.632 [1.009, 1.709] · 0.991 / 1.223 | 1.500 [0.998, 1.666] · 1.028 / 1.141 |
| 604 | 1 × 256 | 0.923 [0.698, 1.073] · 1.432 / 1.500 | 1.798 [1.523, 1.962] · 0.657 / 1.224 | 2.706 [2.276, 2.880] · 0.439 / 1.444 |
| 604 | 8 × 32 | 1.102 [0.907, 1.425] · 1.105 / 1.057 | 1.128 [0.750, 1.367] · 1.474 / 1.497 | 1.276 [1.065, 1.717] · 0.957 / 1.000 |

## Contract checks, exclusions and conclusion

The hosted 36-case pilots agreed on both frameworks. On each host,
910 Core tests per TFM and 1,635 Patching tests passed on the staged
sources. The actual scanner ran 12,010 cases per process with seeds
20261227, 20261228, 20261230, 100 and 101. The scanner resolver remained
absent with the scalar build. The JIT checks included AVX2-disabled x64.
The independent checks matched 14,661 CSM cases, 8,539 CSP cases twice
and 50,000 zstd frames per host. The 48 CSMs, eight patches, all twelve
producer/consumer and TFM combinations including the old binary and the
portable evidence agreed. An independent audit verified the earlier
CRLF listing using the same 38-line reconstruction as [dispatch](CORE011-SCAN-002-EVIDENCE-20261230-704.md).
All input bytes outside that listing matched.

Both portable NativeAOT clients matched JIT on Linux. A 4 GiB source
under 128 MiB with no swap reached 16,130,048 bytes peak RSS on x64
and 15,073,280 on ARM64. These are scanner conformance results.
No AOT speed or 128 MiB guarantee for concurrent verification follows.
The initial audit expected an additional explicit AVX2 binary on a
scalar build. The corrected check requires that binary exactly for
Linux x64 dispatch builds. An earlier queued
[731 job](https://github.com/definitely-stable/ChunkShift/actions/runs/52749390160)
was superseded before starting any jobs and has no observations.

All six primary hosted comparisons cleared the speed rule. Both D and S
cleared protected wall and CPU costs against T in all 24 cases each.
Only 14 of 24 D/S comparisons passed both bounds. ARM64 cleared all
eight D/S cases. Windows BLAKE3 eight-file wall cost exceeded the limit,
and single-file CPU guards failed on x64. A cost interval crossing a
limit precludes promotion even if its median suggests a smaller effect.

**DEFER positional integrity for transfer.** Keep the ownership,
cancellation and error-handling corrections on the engineering path.
The [sequential-only protocol](../../benchmarks/CORE012-SEQUENTIAL-VERIFY.md)
requires a fresh comparison on ordinary files before any decision on
the additive API. Keeping the original verification surface removes
both proposed members together. Strict verification remains available
under every composition.
