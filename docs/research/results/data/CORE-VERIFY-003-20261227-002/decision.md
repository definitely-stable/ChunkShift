# CORE-VERIFY-003 decision: ADOPT

R1, R2 and R3 hold on 2 of 3 platforms; R1 fails on 1

Commit: e5a04d3da360f24dc4eb5ff74942239ff63f9f14

## Provenance (section 3.3)

| check | outcome | detail |
|---|---|---|
| P1 | pass | ok |
| P2 | pass | ok |
| P3 | pass | ok |
| P4 | pass | ok |
| P5 | pass | ok |
| P6 | pass | ok |
| P7 | pass | ok |
| P8 | pass | ok |
| P9 | pass | ok |

## Rules (section 6.1)

| platform | oracle | R1 | R2 | R3 |
|---|---|---|---|---|
| linux-arm64 | passed | fails | holds | holds |
| linux-x64 | passed | holds | holds | holds |
| win-x64 | passed | holds | holds | holds |

| platform | rule | comparison | eligible blocks (of planned) | ratio over them | 95 % interval | status |
|---|---|---|---|---:|---|---|
| linux-arm64 | R1 | S1 warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.5270 | [1.5109, 1.5342] | fails |
| linux-arm64 | R1 | SL warm | {0,1,2,3,4} (5 of 5) | 1.4920 | [1.4826, 1.5137] | fails |
| linux-arm64 | R2 | warm | {0,1,2,3,4} (5 of 5) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.9455 | [1.9192, 1.9713] | holds |
| linux-arm64 | R2 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 3.8322 | [3.8298, 3.8331] | holds |
| linux-arm64 | R3 | warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 0.9980 | [0.9785, 1.0292] | holds |
| linux-arm64 | R3 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.3549 | [1.3531, 1.3551] | holds |
| linux-arm64 | R3' | warm (default) | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.0075 | [0.9666, 1.0183] | holds |
| linux-x64 | R1 | S1 warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 2.4278 | [2.3917, 2.4662] | holds |
| linux-x64 | R1 | SL warm | {0,1,2,3,4} (5 of 5) | 2.5852 | [2.5709, 2.5943] | holds |
| linux-x64 | R2 | warm | {0,1,2,3,4} (5 of 5) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 2.1978 | [2.1524, 2.2323] | holds |
| linux-x64 | R2 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 3.8365 | [3.8361, 3.8372] | holds |
| linux-x64 | R3 | warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 0.9837 | [0.9588, 1.0043] | holds |
| linux-x64 | R3 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.3567 | [1.3554, 1.3580] | holds |
| linux-x64 | R3' | warm (default) | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 0.9880 | [0.9591, 1.0279] | holds |
| win-x64 | R1 | S1 warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 2.0496 | [1.9677, 2.1333] | holds |
| win-x64 | R1 | SL warm | {0,1,2,3,4} (5 of 5) | 2.1287 | [2.1098, 2.1412] | holds |
| win-x64 | R2 | warm | {0,1,2,3,4} (5 of 5) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.3750 | [1.3409, 1.4486] | holds |
| win-x64 | R2 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 3.8182 | [3.7986, 3.8331] | holds |
| win-x64 | R3 | warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.0313 | [1.0120, 1.0822] | holds |
| win-x64 | R3 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.3503 | [1.3464, 1.3539] | holds |
| win-x64 | R3' | warm (default) | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.0187 | [0.9899, 1.0745] | holds |

- linux-arm64 R1 S1 warm: V1 / V0, p50 GiB per CPU-second = 1.5270 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.5109, 1.5342] against >= 1.6
- linux-arm64 R1 SL warm: V1 / V0, p50 GiB per CPU-second = 1.4920 over blocks {0,1,2,3,4}, 95 % interval [1.4826, 1.5137] against >= 1.6
- linux-arm64 R2 warm: best V2 on SL / best V1 x K on T, p50 GiB/s = 1.9455 over blocks {0,1,2,3,4} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.9192, 1.9713] against > 1
  - SL/blake3/warm/spin-0: best 4.3378 GiB/s, ran 2026-12-27 15:15:11Z to 2026-12-27 15:18:48Z
  - T/blake3/warm/spin-0: best 2.2297 GiB/s, ran 2026-12-27 15:28:31Z to 2026-12-27 15:37:56Z
- linux-arm64 R2 throttled: best V2 on S1 / best V1 x K on T, p50 GiB/s = 3.8322 over blocks {0,1,2,3,4,5,6,7,8,9} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [3.8298, 3.8331] against > 1
  - S1/blake3/throttled/spin-0: best 0.6341 GiB/s, ran 2026-12-27 15:03:20Z to 2026-12-27 15:12:10Z
  - T/blake3/throttled/spin-0: best 0.1655 GiB/s, ran 2026-12-27 15:48:36Z to 2026-12-27 16:23:10Z
- linux-arm64 R3 warm: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 0.9980 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9785, 1.0292] against >= 0.95
- linux-arm64 R3 throttled: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.3549 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.3531, 1.3551] against >= 0.95
- linux-arm64 R3' warm (default): best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.0075 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9666, 1.0183] against >= 0.95
- linux-arm64 section 4.4: R3 warm holds: the statement of section 4.4 is not needed.
- linux-x64 R1 S1 warm: V1 / V0, p50 GiB per CPU-second = 2.4278 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [2.3917, 2.4662] against >= 1.6
- linux-x64 R1 SL warm: V1 / V0, p50 GiB per CPU-second = 2.5852 over blocks {0,1,2,3,4}, 95 % interval [2.5709, 2.5943] against >= 1.6
- linux-x64 R2 warm: best V2 on SL / best V1 x K on T, p50 GiB/s = 2.1978 over blocks {0,1,2,3,4} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [2.1524, 2.2323] against > 1
  - SL/blake3/warm/spin-0: best 6.7637 GiB/s, ran 2026-12-27 15:19:03Z to 2026-12-27 15:22:20Z
  - T/blake3/warm/spin-0: best 3.0775 GiB/s, ran 2026-12-27 15:36:03Z to 2026-12-27 15:45:23Z
- linux-x64 R2 throttled: best V2 on S1 / best V1 x K on T, p50 GiB/s = 3.8365 over blocks {0,1,2,3,4,5,6,7,8,9} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [3.8361, 3.8372] against > 1
  - S1/blake3/throttled/spin-0: best 0.6348 GiB/s, ran 2026-12-27 15:07:12Z to 2026-12-27 15:16:05Z
  - T/blake3/throttled/spin-0: best 0.1655 GiB/s, ran 2026-12-27 15:59:23Z to 2026-12-27 16:34:19Z
- linux-x64 R3 warm: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 0.9837 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9588, 1.0043] against >= 0.95
- linux-x64 R3 throttled: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.3567 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.3554, 1.3580] against >= 0.95
- linux-x64 R3' warm (default): best V2-W2 x K / best V1 x K on T, p50 GiB/s = 0.9880 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9591, 1.0279] against >= 0.95
- linux-x64 section 4.4: R3 warm holds: the statement of section 4.4 is not needed.
- win-x64 R1 S1 warm: V1 / V0, p50 GiB per CPU-second = 2.0496 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.9677, 2.1333] against >= 1.6
- win-x64 R1 SL warm: V1 / V0, p50 GiB per CPU-second = 2.1287 over blocks {0,1,2,3,4}, 95 % interval [2.1098, 2.1412] against >= 1.6
- win-x64 R2 warm: best V2 on SL / best V1 x K on T, p50 GiB/s = 1.3750 over blocks {0,1,2,3,4} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.3409, 1.4486] against > 1
  - SL/blake3/warm/spin-0: best 4.2719 GiB/s, ran 2026-12-27 15:12:57Z to 2026-12-27 15:16:21Z
  - T/blake3/warm/spin-0: best 3.1068 GiB/s, ran 2026-12-27 15:17:58Z to 2026-12-27 15:28:57Z
- win-x64 R2 throttled: best V2 on S1 / best V1 x K on T, p50 GiB/s = 3.8182 over blocks {0,1,2,3,4,5,6,7,8,9} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [3.7986, 3.8331] against > 1
  - S1/blake3/throttled/spin-0: best 0.6304 GiB/s, ran 2026-12-27 15:00:53Z to 2026-12-27 15:09:51Z
  - T/blake3/throttled/spin-0: best 0.1651 GiB/s, ran 2026-12-27 15:28:57Z to 2026-12-27 16:05:28Z
- win-x64 R3 warm: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.0313 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.0120, 1.0822] against >= 0.95
- win-x64 R3 throttled: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.3503 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.3464, 1.3539] against >= 0.95
- win-x64 R3' warm (default): best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.0187 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9899, 1.0745] against >= 0.95
- win-x64 section 4.4: R3 warm holds: the statement of section 4.4 is not needed.

## Point-estimate verdict (reported, not gating): ADOPT

R1, R2 and R3 hold on 2 of 3 platforms

| platform | R1 | R2 | R3 |
|---|---|---|---|
| linux-arm64 | fails | holds | holds |
| linux-x64 | holds | holds | holds |
| win-x64 | holds | holds | holds |

- linux-arm64 R1: S1 warm: V1/V0 = 1.527 GiB per CPU-second (1.092 / 0.715); SL warm: V1/V0 = 1.492 GiB per CPU-second (1.097 / 0.735)
- linux-arm64 R2: warm: best V2 on SL 4.338 GiB/s vs best V1 x K on T 2.230 GiB/s; throttled: best V2 on S1 0.634 GiB/s vs best V1 x K on T 0.165 GiB/s
- linux-arm64 R3: warm: best V2-W2 x K / best V1 x K on T = 0.998 (2.225 / 2.230 GiB/s); throttled: best V2-W2 x K / best V1 x K on T = 1.355 (0.224 / 0.165 GiB/s)
- linux-x64 R1: S1 warm: V1/V0 = 2.428 GiB per CPU-second (2.385 / 0.983); SL warm: V1/V0 = 2.585 GiB per CPU-second (2.610 / 1.009)
- linux-x64 R2: warm: best V2 on SL 6.764 GiB/s vs best V1 x K on T 3.078 GiB/s; throttled: best V2 on S1 0.635 GiB/s vs best V1 x K on T 0.165 GiB/s
- linux-x64 R3: warm: best V2-W2 x K / best V1 x K on T = 0.984 (3.027 / 3.078 GiB/s); throttled: best V2-W2 x K / best V1 x K on T = 1.357 (0.224 / 0.165 GiB/s)
- win-x64 R1: S1 warm: V1/V0 = 2.050 GiB per CPU-second (2.099 / 1.024); SL warm: V1/V0 = 2.129 GiB per CPU-second (2.246 / 1.055)
- win-x64 R2: warm: best V2 on SL 4.272 GiB/s vs best V1 x K on T 3.107 GiB/s; throttled: best V2 on S1 0.630 GiB/s vs best V1 x K on T 0.165 GiB/s
- win-x64 R3: warm: best V2-W2 x K / best V1 x K on T = 1.031 (3.204 / 3.107 GiB/s); throttled: best V2-W2 x K / best V1 x K on T = 1.350 (0.223 / 0.165 GiB/s)

## Section 7

- Limitation 4 settled: yes (yes: 6 of 6 uncached reads successful; yes: all six positive-control trials pass; yes: the SL warm aggregates are resident; yes: win-x64 R1 holds; yes: win-x64 R2 holds)
- R2 margin (lower bound >= 1.25 in both modes on at least two platforms where R1-R3 hold): met (linux-x64, win-x64)
- Plan step 4 of #186 opens: yes
- Effect: Overturns the DEFER of CORE-VERIFY-002, which becomes SUPERSEDED by this record. The public-shape discussion of #186 (plan step 4) opens on this record's evidence. No API is added by this experiment.
- No public-API pull request of #186 merges until an independent confirmatory execution (a new workflow run of this frozen protocol, with new RunIds and its own record) reproduces ADOPT with limitation 4 settled and the R2 margin met (section 7).

## Limitations of CORE-VERIFY-002

1. **RunId per execution:** settled. P1-P4 pass
2. **R2 on one runner:** reported. linux-arm64: R2 holds from one document (job execute, runner GitHub Actions 1000104986); linux-x64: R2 holds from one document (job execute, runner GitHub Actions 1000104987); win-x64: R2 holds from one document (job execute, runner GitHub Actions 1000104988)
3. **Provenance in the evaluator:** settled. the rules were evaluated after P1-P9 passed
4. **Windows warm large file:** settled. yes: 6 of 6 uncached reads successful; yes: all six positive-control trials pass; yes: the SL warm aggregates are resident; yes: win-x64 R1 holds; yes: win-x64 R2 holds
5. **x64 R3:** reported. linux-arm64: R3 warm 0.9980 [0.9785, 1.0292] holds, R3 throttled 1.3549 [1.3531, 1.3551] holds, R3' 1.0075 [0.9666, 1.0183] holds. R3 warm holds: the statement of section 4.4 is not needed. linux-x64: R3 warm 0.9837 [0.9588, 1.0043] holds, R3 throttled 1.3567 [1.3554, 1.3580] holds, R3' 0.9880 [0.9591, 1.0279] holds. R3 warm holds: the statement of section 4.4 is not needed. win-x64: R3 warm 1.0313 [1.0120, 1.0822] holds, R3 throttled 1.3503 [1.3464, 1.3539] holds, R3' 1.0187 [0.9899, 1.0745] holds. R3 warm holds: the statement of section 4.4 is not needed.

## Residency, calibration and reference

| platform | SL bytes | calibration | U GiB/s | threshold GiB/s | controls | SL warm probes GiB/s (x U) | pre-read resident / not / unverified | verdicts changed by decide |
|---|---:|---|---:|---:|---|---|---|---:|
| linux-arm64 | 6442450944 | passed (3 trials) | — | — | n/a | 11.066–14.790 (—–—) | 495 / 0 / 0 | 0 |
| linux-x64 | 6442450944 | passed (3 trials) | — | — | n/a | 8.529–9.603 (—–—) | 495 / 0 / 0 | 0 |
| win-x64 | 6442450944 | passed (3 trials) | 0.522 | 1.565 | passed | 4.984–5.277 (9.554–10.114) | 495 / 0 / 0 | 0 |

win-x64:
- positive control 1 trial 0: probe 5.045 GiB/s against 1.565: pass; against the final threshold: pass
- positive control 1 trial 1: probe 4.996 GiB/s against 1.565: pass; against the final threshold: pass
- positive control 1 trial 2: probe 4.912 GiB/s against 1.565: pass; against the final threshold: pass
- positive control 2 trial 0: probe 4.995 GiB/s against 1.565: pass; against the final threshold: pass
- positive control 2 trial 1: probe 4.979 GiB/s against 1.565: pass; against the final threshold: pass
- positive control 2 trial 2: probe 4.993 GiB/s against 1.565: pass; against the final threshold: pass

## Aggregates (decide's residency verdicts)

| platform/workload | suite | mode | pool | lane | K | n | residency (resident) | p50 GiB/s | p50 GiB per CPU-s | p50 cores | p50 wall s | p95 wall s | p50 peak over idle MiB | min probe GiB/s | min resident |
|---|---|---|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| linux-arm64/S1 | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.740 | 0.715 | 1.034 | 1.351 | 1.362 | 36.910 | 13.463 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.102 | 1.092 | 1.009 | 0.907 | 0.918 | 48.447 | 13.541 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 2.199 | 1.071 | 2.054 | 0.455 | 0.456 | 57.723 | 13.520 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V2-W4 | 1 | 10 | resident (10) | 4.104 | 1.069 | 3.838 | 0.244 | 0.247 | 69.484 | 13.348 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V2-W8 | 1 | 10 | resident (10) | 4.176 | 1.088 | 3.841 | 0.239 | 0.245 | 97.768 | 13.096 | 1.000 |
| linux-arm64/S1 | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.426 | 0.634 | 0.672 | 2.345 | 2.357 | 34.916 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.429 | 1.046 | 0.410 | 2.332 | 2.345 | 46.123 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.430 | 0.928 | 0.463 | 2.326 | 2.354 | 51.303 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V2-W4 | 1 | 10 | n/a (0) | 0.427 | 0.853 | 0.502 | 2.340 | 2.368 | 67.457 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V2-W8 | 1 | 10 | n/a (0) | 0.426 | 0.820 | 0.520 | 2.348 | 2.397 | 95.750 | — | — |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.081 | 0.618 | 0.131 | 12.305 | 12.306 | 37.791 | 9.243 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.081 | 0.910 | 0.089 | 12.341 | 12.344 | 48.650 | 9.248 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.162 | 0.921 | 0.175 | 6.187 | 6.188 | 54.605 | 9.247 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V2-W4 | 1 | 10 | resident (10) | 0.323 | 0.910 | 0.354 | 3.100 | 3.103 | 74.137 | 9.150 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V2-W8 | 1 | 10 | resident (10) | 0.634 | 0.918 | 0.691 | 1.577 | 1.579 | 102.264 | 9.148 | 1.000 |
| linux-arm64/S1 | sha256 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.912 | 0.885 | 1.030 | 1.096 | 1.106 | 36.471 | 9.172 | 1.000 |
| linux-arm64/S1 | sha256 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.515 | 1.470 | 1.031 | 0.660 | 0.668 | 46.670 | 9.105 | 1.000 |
| linux-arm64/S1 | blake3 | warm | default | V0 | 1 | 10 | resident (10) | 0.722 | 0.615 | 1.175 | 1.385 | 1.392 | 36.893 | 9.135 | 1.000 |
| linux-arm64/S1 | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 1.063 | 1.038 | 1.024 | 0.941 | 0.943 | 48.307 | 9.128 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V0 | 1 | 5 | resident (5) | 0.752 | 0.735 | 1.022 | 7.982 | 8.049 | 37.492 | 13.805 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V1 | 1 | 5 | resident (5) | 1.106 | 1.097 | 1.008 | 5.426 | 5.445 | 58.730 | 13.753 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V2-W2 | 1 | 5 | resident (5) | 2.241 | 1.106 | 2.025 | 2.678 | 2.699 | 63.652 | 13.826 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V2-W4 | 1 | 5 | resident (5) | 4.338 | 1.102 | 3.937 | 1.383 | 1.384 | 83.332 | 13.642 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V2-W8 | 1 | 5 | resident (5) | 4.331 | 1.101 | 3.932 | 1.385 | 1.391 | 108.160 | 13.658 | 1.000 |
| linux-arm64/SL | blake3 | cold | spin-0 | V0 | 1 | 5 | n/a (0) | 0.391 | 0.649 | 0.602 | 15.359 | 15.372 | 34.664 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V1 | 1 | 5 | n/a (0) | 0.391 | 1.051 | 0.372 | 15.355 | 15.371 | 53.422 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V2-W2 | 1 | 5 | n/a (0) | 0.391 | 0.954 | 0.409 | 15.359 | 15.366 | 59.270 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V2-W4 | 1 | 5 | n/a (0) | 0.391 | 0.863 | 0.453 | 15.345 | 15.364 | 73.672 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V2-W8 | 1 | 5 | n/a (0) | 0.391 | 0.833 | 0.470 | 15.339 | 15.356 | 100.953 | — | — |
| linux-arm64/SL | blake3 | warm | default | V0 | 1 | 5 | resident (5) | 0.740 | 0.634 | 1.165 | 8.114 | 8.147 | 37.508 | 11.066 | 1.000 |
| linux-arm64/SL | blake3 | warm | default | V1 | 1 | 5 | resident (5) | 1.095 | 1.070 | 1.022 | 5.480 | 5.503 | 58.465 | 11.178 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.574 | 0.439 | 1.300 | 1.387 | 1.424 | 53.521 | 10.491 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 0.699 | 0.552 | 1.263 | 1.140 | 1.178 | 129.459 | 10.783 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.856 | 0.515 | 1.667 | 0.930 | 0.958 | 164.537 | 10.883 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 2 | 10 | resident (10) | 1.078 | 0.475 | 2.268 | 0.739 | 0.757 | 54.939 | 10.516 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 2 | 10 | resident (10) | 1.367 | 0.598 | 2.308 | 0.583 | 0.599 | 142.045 | 10.840 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 2 | 10 | resident (10) | 1.577 | 0.611 | 2.531 | 0.505 | 0.528 | 168.434 | 10.703 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 4 | 10 | resident (10) | 1.844 | 0.553 | 3.358 | 0.432 | 0.491 | 63.605 | 10.626 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 4 | 10 | resident (10) | 2.195 | 0.681 | 3.247 | 0.363 | 0.384 | 194.098 | 10.484 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 4 | 10 | resident (10) | 2.215 | 0.650 | 3.394 | 0.360 | 0.371 | 227.893 | 10.852 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 8 | 10 | resident (10) | 1.995 | 0.554 | 3.591 | 0.399 | 0.420 | 80.326 | 10.725 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 8 | 10 | resident (10) | 2.230 | 0.619 | 3.621 | 0.357 | 0.367 | 231.201 | 10.954 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 8 | 10 | resident (10) | 2.225 | 0.602 | 3.693 | 0.358 | 0.392 | 262.279 | 10.547 | 1.000 |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.330 | 0.350 | 0.941 | 2.413 | 2.650 | 42.486 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.330 | 0.431 | 0.765 | 2.416 | 2.576 | 117.281 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.329 | 0.395 | 0.834 | 2.419 | 2.590 | 139.457 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 2 | 10 | n/a (0) | 0.427 | 0.346 | 1.235 | 1.866 | 1.876 | 48.893 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 2 | 10 | n/a (0) | 0.428 | 0.416 | 1.029 | 1.862 | 1.879 | 128.727 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 2 | 10 | n/a (0) | 0.428 | 0.378 | 1.135 | 1.861 | 1.884 | 154.117 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 4 | 10 | n/a (0) | 0.430 | 0.361 | 1.195 | 1.853 | 1.864 | 56.410 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 4 | 10 | n/a (0) | 0.431 | 0.434 | 0.990 | 1.846 | 1.859 | 169.645 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 4 | 10 | n/a (0) | 0.434 | 0.404 | 1.075 | 1.835 | 1.869 | 217.766 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 8 | 10 | n/a (0) | 0.432 | 0.370 | 1.164 | 1.844 | 1.857 | 74.057 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 8 | 10 | n/a (0) | 0.433 | 0.430 | 1.006 | 1.842 | 1.848 | 243.533 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 8 | 10 | n/a (0) | 0.428 | 0.386 | 1.112 | 1.860 | 1.869 | 302.871 | — | — |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.032 | 0.241 | 0.132 | 25.023 | 25.024 | 53.729 | 8.454 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.025 | 0.328 | 0.076 | 32.183 | 32.183 | 112.414 | 8.440 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.032 | 0.339 | 0.094 | 24.981 | 25.024 | 129.432 | 8.389 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 2 | 10 | resident (10) | 0.062 | 0.262 | 0.236 | 12.912 | 12.913 | 67.275 | 8.323 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 2 | 10 | resident (10) | 0.048 | 0.340 | 0.143 | 16.430 | 16.430 | 121.254 | 8.519 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 2 | 10 | resident (10) | 0.063 | 0.343 | 0.184 | 12.603 | 12.616 | 176.887 | 8.443 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 4 | 10 | resident (10) | 0.114 | 0.283 | 0.403 | 6.974 | 6.975 | 100.838 | 8.371 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 4 | 10 | resident (10) | 0.091 | 0.355 | 0.256 | 8.760 | 8.763 | 152.189 | 8.280 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 4 | 10 | resident (10) | 0.121 | 0.361 | 0.335 | 6.584 | 6.594 | 192.902 | 8.518 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 8 | 10 | resident (10) | 0.208 | 0.305 | 0.682 | 3.825 | 3.828 | 140.172 | 8.297 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 8 | 10 | resident (10) | 0.165 | 0.378 | 0.437 | 4.815 | 4.816 | 199.822 | 8.390 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 8 | 10 | resident (10) | 0.224 | 0.378 | 0.592 | 3.554 | 3.563 | 201.672 | 8.523 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 0.721 | 0.460 | 1.563 | 1.106 | 1.154 | 138.240 | 8.524 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 1 | 10 | resident (10) | 0.887 | 0.432 | 2.062 | 0.899 | 0.912 | 149.918 | 8.514 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 2 | 10 | resident (10) | 1.363 | 0.525 | 2.602 | 0.584 | 0.597 | 145.168 | 8.308 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 2 | 10 | resident (10) | 1.664 | 0.569 | 2.891 | 0.479 | 0.496 | 187.682 | 8.451 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 4 | 10 | resident (10) | 2.283 | 0.685 | 3.364 | 0.349 | 0.358 | 172.141 | 6.577 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 4 | 10 | resident (10) | 2.300 | 0.648 | 3.525 | 0.346 | 0.375 | 223.938 | 8.426 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 8 | 10 | resident (10) | 2.202 | 0.607 | 3.666 | 0.362 | 0.376 | 250.627 | 8.512 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 8 | 10 | resident (10) | 2.207 | 0.590 | 3.730 | 0.361 | 0.385 | 273.922 | 8.452 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 1.032 | 0.983 | 1.050 | 0.969 | 1.009 | 36.387 | 9.119 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 2.624 | 2.385 | 1.096 | 0.381 | 0.384 | 46.852 | 9.352 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 5.073 | 2.255 | 2.252 | 0.197 | 0.208 | 51.613 | 9.326 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V2-W4 | 1 | 10 | resident (10) | 6.465 | 1.715 | 3.759 | 0.155 | 0.158 | 65.271 | 9.118 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V2-W8 | 1 | 10 | resident (10) | 6.336 | 1.678 | 3.776 | 0.158 | 0.163 | 97.533 | 9.184 | 1.000 |
| linux-x64/S1 | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.232 | 0.842 | 0.275 | 4.315 | 4.329 | 34.121 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.232 | 1.861 | 0.124 | 4.318 | 4.324 | 44.035 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.232 | 1.371 | 0.169 | 4.317 | 4.320 | 48.744 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V2-W4 | 1 | 10 | n/a (0) | 0.232 | 1.208 | 0.192 | 4.317 | 4.320 | 65.111 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V2-W8 | 1 | 10 | n/a (0) | 0.232 | 1.221 | 0.190 | 4.314 | 4.319 | 95.139 | — | — |
| linux-x64/S1 | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.081 | 0.810 | 0.100 | 12.305 | 12.306 | 37.758 | 8.128 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.081 | 1.626 | 0.050 | 12.340 | 12.340 | 47.936 | 8.331 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.162 | 1.717 | 0.094 | 6.186 | 6.187 | 52.242 | 8.383 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V2-W4 | 1 | 10 | resident (10) | 0.323 | 1.536 | 0.210 | 3.098 | 3.100 | 67.643 | 8.167 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V2-W8 | 1 | 10 | resident (10) | 0.635 | 1.387 | 0.458 | 1.575 | 1.576 | 99.922 | 8.263 | 1.000 |
| linux-x64/S1 | sha256 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.675 | 0.653 | 1.034 | 1.482 | 1.551 | 35.902 | 8.152 | 1.000 |
| linux-x64/S1 | sha256 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.126 | 1.097 | 1.026 | 0.888 | 0.890 | 45.639 | 8.350 | 1.000 |
| linux-x64/S1 | blake3 | warm | default | V0 | 1 | 10 | resident (10) | 1.028 | 0.853 | 1.206 | 0.973 | 0.982 | 36.295 | 8.201 | 1.000 |
| linux-x64/S1 | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 2.530 | 2.243 | 1.129 | 0.395 | 0.398 | 46.695 | 8.382 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V0 | 1 | 5 | resident (5) | 1.045 | 1.009 | 1.035 | 5.741 | 5.752 | 37.871 | 9.139 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V1 | 1 | 5 | resident (5) | 2.684 | 2.610 | 1.028 | 2.236 | 2.248 | 56.715 | 9.315 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V2-W2 | 1 | 5 | resident (5) | 5.295 | 2.488 | 2.131 | 1.133 | 1.139 | 61.609 | 9.239 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V2-W4 | 1 | 5 | resident (5) | 6.764 | 1.727 | 3.915 | 0.887 | 0.897 | 77.230 | 8.932 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V2-W8 | 1 | 5 | resident (5) | 6.674 | 1.714 | 3.908 | 0.899 | 0.916 | 109.590 | 9.141 | 1.000 |
| linux-x64/SL | blake3 | cold | spin-0 | V0 | 1 | 5 | n/a (0) | 0.232 | 0.867 | 0.267 | 25.846 | 26.273 | 34.125 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V1 | 1 | 5 | n/a (0) | 0.232 | 1.919 | 0.121 | 25.840 | 25.843 | 53.363 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V2-W2 | 1 | 5 | n/a (0) | 0.232 | 1.427 | 0.157 | 25.864 | 27.081 | 58.629 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V2-W4 | 1 | 5 | n/a (0) | 0.232 | 1.258 | 0.184 | 25.850 | 25.872 | 74.512 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V2-W8 | 1 | 5 | n/a (0) | 0.232 | 1.262 | 0.184 | 25.849 | 26.294 | 106.840 | — | — |
| linux-x64/SL | blake3 | warm | default | V0 | 1 | 5 | resident (5) | 1.044 | 0.876 | 1.194 | 5.746 | 5.756 | 36.621 | 8.529 | 1.000 |
| linux-x64/SL | blake3 | warm | default | V1 | 1 | 5 | resident (5) | 2.642 | 2.501 | 1.054 | 2.271 | 2.279 | 56.652 | 8.889 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.788 | 0.551 | 1.437 | 1.011 | 1.036 | 63.646 | 8.517 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.245 | 0.808 | 1.528 | 0.640 | 0.674 | 120.031 | 8.309 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 1.293 | 0.724 | 1.786 | 0.616 | 0.639 | 129.133 | 8.467 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 2 | 10 | resident (10) | 1.398 | 0.617 | 2.253 | 0.570 | 0.591 | 69.078 | 8.455 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 2 | 10 | resident (10) | 2.055 | 0.968 | 2.099 | 0.388 | 0.403 | 137.346 | 8.450 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 2 | 10 | resident (10) | 2.362 | 0.967 | 2.455 | 0.337 | 0.347 | 151.869 | 8.371 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 4 | 10 | resident (10) | 2.157 | 0.630 | 3.363 | 0.369 | 0.406 | 75.576 | 8.341 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 4 | 10 | resident (10) | 3.078 | 0.990 | 3.081 | 0.259 | 0.270 | 202.557 | 8.454 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 4 | 10 | resident (10) | 3.027 | 0.930 | 3.265 | 0.263 | 0.279 | 234.441 | 8.442 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 8 | 10 | resident (10) | 2.257 | 0.624 | 3.589 | 0.353 | 0.376 | 91.574 | 8.452 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 8 | 10 | resident (10) | 2.990 | 0.879 | 3.394 | 0.266 | 0.275 | 238.947 | 8.391 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 8 | 10 | resident (10) | 2.906 | 0.830 | 3.512 | 0.274 | 0.295 | 289.537 | 8.435 | 1.000 |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.194 | 0.408 | 0.477 | 4.099 | 4.141 | 41.191 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.191 | 0.593 | 0.322 | 4.168 | 4.192 | 111.967 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.190 | 0.490 | 0.389 | 4.195 | 4.248 | 131.039 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 2 | 10 | n/a (0) | 0.226 | 0.389 | 0.582 | 3.528 | 3.544 | 48.045 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 2 | 10 | n/a (0) | 0.225 | 0.542 | 0.414 | 3.544 | 4.143 | 129.518 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 2 | 10 | n/a (0) | 0.221 | 0.451 | 0.490 | 3.602 | 3.832 | 147.543 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 4 | 10 | n/a (0) | 0.227 | 0.373 | 0.610 | 3.507 | 4.282 | 52.596 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 4 | 10 | n/a (0) | 0.227 | 0.500 | 0.452 | 3.507 | 3.723 | 161.553 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 4 | 10 | n/a (0) | 0.227 | 0.440 | 0.515 | 3.509 | 3.994 | 205.818 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 8 | 10 | n/a (0) | 0.227 | 0.379 | 0.599 | 3.507 | 3.512 | 75.555 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 8 | 10 | n/a (0) | 0.227 | 0.496 | 0.458 | 3.507 | 3.512 | 225.771 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 8 | 10 | n/a (0) | 0.227 | 0.438 | 0.519 | 3.509 | 3.517 | 244.719 | — | — |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.032 | 0.247 | 0.129 | 25.023 | 25.024 | 73.908 | 7.816 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.025 | 0.356 | 0.070 | 32.182 | 32.183 | 111.160 | 7.780 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.032 | 0.364 | 0.087 | 25.070 | 25.127 | 120.387 | 7.601 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 2 | 10 | resident (10) | 0.062 | 0.271 | 0.227 | 12.913 | 12.913 | 70.031 | 7.883 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 2 | 10 | resident (10) | 0.048 | 0.378 | 0.128 | 16.430 | 16.431 | 122.910 | 7.771 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 2 | 10 | resident (10) | 0.063 | 0.387 | 0.163 | 12.639 | 12.659 | 163.127 | 7.755 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 4 | 10 | resident (10) | 0.114 | 0.282 | 0.405 | 6.975 | 6.977 | 92.537 | 7.808 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 4 | 10 | resident (10) | 0.091 | 0.393 | 0.232 | 8.761 | 8.762 | 157.635 | 7.753 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 4 | 10 | resident (10) | 0.121 | 0.396 | 0.305 | 6.588 | 6.605 | 174.209 | 7.756 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 8 | 10 | resident (10) | 0.208 | 0.285 | 0.731 | 3.826 | 3.827 | 136.785 | 7.630 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 8 | 10 | resident (10) | 0.165 | 0.423 | 0.391 | 4.815 | 4.816 | 189.639 | 7.582 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 8 | 10 | resident (10) | 0.224 | 0.408 | 0.550 | 3.549 | 3.555 | 228.311 | 7.624 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 1.174 | 0.662 | 1.782 | 0.679 | 0.710 | 118.992 | 7.636 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 1 | 10 | resident (10) | 1.321 | 0.610 | 2.146 | 0.603 | 0.635 | 140.768 | 7.736 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 2 | 10 | resident (10) | 2.007 | 0.753 | 2.624 | 0.397 | 0.407 | 140.777 | 7.783 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 2 | 10 | resident (10) | 2.334 | 0.786 | 2.973 | 0.341 | 0.360 | 160.475 | 7.831 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 4 | 10 | resident (10) | 3.009 | 0.931 | 3.246 | 0.265 | 0.273 | 192.764 | 7.730 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 4 | 10 | resident (10) | 2.973 | 0.863 | 3.441 | 0.268 | 0.277 | 231.002 | 7.756 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 8 | 10 | resident (10) | 2.907 | 0.850 | 3.415 | 0.274 | 0.283 | 238.980 | 7.742 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 8 | 10 | resident (10) | 2.743 | 0.787 | 3.466 | 0.290 | 0.310 | 279.896 | 7.657 | 1.000 |
| win-x64/S1 | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 1.048 | 1.024 | 1.011 | 0.954 | 1.050 | 25.049 | 4.447 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 2.191 | 2.099 | 1.031 | 0.456 | 0.483 | 35.162 | 4.411 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 3.922 | 1.830 | 2.024 | 0.255 | 0.312 | 40.217 | 4.474 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V2-W4 | 1 | 10 | resident (10) | 3.844 | 1.778 | 2.012 | 0.260 | 0.314 | 61.318 | 4.629 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V2-W8 | 1 | 10 | resident (10) | 3.829 | 1.778 | 2.171 | 0.261 | 0.304 | 92.066 | 4.631 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.081 | 0.964 | 0.084 | 12.309 | 12.343 | 24.137 | 4.795 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.081 | 1.884 | 0.043 | 12.342 | 12.352 | 32.916 | 4.906 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.161 | 1.458 | 0.111 | 6.194 | 6.201 | 39.900 | 4.960 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V2-W4 | 1 | 10 | resident (10) | 0.322 | 2.682 | 0.143 | 3.104 | 3.119 | 60.248 | 4.567 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V2-W8 | 1 | 10 | resident (10) | 0.630 | 1.175 | 0.537 | 1.586 | 1.606 | 92.873 | 4.843 | — |
| win-x64/S1 | sha256 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.725 | 0.719 | 1.011 | 1.379 | 1.393 | 24.725 | 4.848 | — |
| win-x64/S1 | sha256 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.153 | 1.143 | 1.012 | 0.867 | 0.877 | 33.430 | 4.908 | — |
| win-x64/S1 | blake3 | warm | default | V0 | 1 | 10 | resident (10) | 1.050 | 0.955 | 1.098 | 0.952 | 0.967 | 24.898 | 4.673 | — |
| win-x64/S1 | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 2.184 | 2.065 | 1.054 | 0.458 | 0.476 | 35.312 | 4.524 | — |
| win-x64/SL | blake3 | warm | spin-0 | V0 | 1 | 5 | resident (5) | 1.068 | 1.055 | 1.012 | 5.621 | 5.635 | 23.738 | 5.015 | — |
| win-x64/SL | blake3 | warm | spin-0 | V1 | 1 | 5 | resident (5) | 2.263 | 2.246 | 1.010 | 2.652 | 2.654 | 44.797 | 4.984 | — |
| win-x64/SL | blake3 | warm | spin-0 | V2-W2 | 1 | 5 | resident (5) | 4.272 | 2.122 | 2.018 | 1.405 | 1.411 | 50.250 | 5.151 | — |
| win-x64/SL | blake3 | warm | spin-0 | V2-W4 | 1 | 5 | resident (5) | 4.194 | 1.969 | 2.134 | 1.431 | 1.479 | 65.090 | 5.072 | — |
| win-x64/SL | blake3 | warm | spin-0 | V2-W8 | 1 | 5 | resident (5) | 4.205 | 1.949 | 2.127 | 1.427 | 1.447 | 101.352 | 5.096 | — |
| win-x64/SL | blake3 | warm | default | V0 | 1 | 5 | resident (5) | 1.072 | 0.995 | 1.077 | 5.598 | 5.691 | 22.891 | 5.143 | — |
| win-x64/SL | blake3 | warm | default | V1 | 1 | 5 | resident (5) | 2.280 | 2.220 | 1.025 | 2.632 | 2.637 | 44.938 | 5.047 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.747 | 0.573 | 1.284 | 1.067 | 1.106 | 63.713 | 4.218 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.152 | 0.850 | 1.366 | 0.692 | 0.710 | 104.225 | 4.226 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 1.272 | 0.756 | 1.667 | 0.626 | 0.653 | 108.732 | 4.259 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 2 | 10 | resident (10) | 1.270 | 0.596 | 2.132 | 0.627 | 0.642 | 63.193 | 4.204 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 2 | 10 | resident (10) | 1.794 | 0.797 | 2.242 | 0.444 | 0.466 | 112.773 | 3.959 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 2 | 10 | resident (10) | 1.994 | 0.745 | 2.638 | 0.399 | 0.422 | 141.521 | 4.204 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 4 | 10 | resident (10) | 2.205 | 0.633 | 3.495 | 0.361 | 0.389 | 63.277 | 4.152 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 4 | 10 | resident (10) | 2.989 | 0.936 | 3.150 | 0.267 | 0.310 | 150.717 | 4.344 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 4 | 10 | resident (10) | 3.204 | 0.895 | 3.607 | 0.249 | 0.253 | 190.625 | 4.242 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 8 | 10 | resident (10) | 2.219 | 0.622 | 3.605 | 0.359 | 0.370 | 68.096 | 4.116 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 8 | 10 | resident (10) | 3.107 | 0.864 | 3.451 | 0.256 | 0.283 | 191.156 | 3.761 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 8 | 10 | resident (10) | 3.146 | 0.879 | 3.530 | 0.253 | 0.280 | 230.324 | 4.227 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.032 | 0.327 | 0.097 | 25.037 | 25.047 | 64.441 | 4.253 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.025 | 0.534 | 0.046 | 32.193 | 32.200 | 110.342 | 3.912 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.032 | 0.472 | 0.068 | 25.117 | 25.140 | 121.984 | 4.148 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 2 | 10 | resident (10) | 0.062 | 0.309 | 0.200 | 12.921 | 12.936 | 88.650 | 4.177 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 2 | 10 | resident (10) | 0.048 | 0.423 | 0.115 | 16.442 | 16.452 | 116.365 | 4.226 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 2 | 10 | resident (10) | 0.063 | 0.394 | 0.160 | 12.679 | 12.697 | 159.768 | 4.151 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 4 | 10 | resident (10) | 0.114 | 0.301 | 0.379 | 6.990 | 6.993 | 134.602 | 4.347 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 4 | 10 | resident (10) | 0.091 | 0.383 | 0.237 | 8.770 | 8.780 | 146.434 | 4.228 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 4 | 10 | resident (10) | 0.121 | 0.466 | 0.263 | 6.599 | 6.626 | 182.887 | 4.125 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 8 | 10 | resident (10) | 0.207 | 0.345 | 0.602 | 3.847 | 3.857 | 188.465 | 4.108 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 8 | 10 | resident (10) | 0.165 | 0.484 | 0.341 | 4.825 | 4.834 | 202.361 | 3.240 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 8 | 10 | resident (10) | 0.223 | 0.436 | 0.532 | 3.574 | 3.584 | 224.996 | 3.894 | — |
| win-x64/T | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 1.126 | 0.750 | 1.486 | 0.708 | 0.756 | 102.740 | 4.208 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 1 | 10 | resident (10) | 1.195 | 0.662 | 1.801 | 0.666 | 0.717 | 120.875 | 4.023 | — |
| win-x64/T | blake3 | warm | default | V1 | 2 | 10 | resident (10) | 1.795 | 0.728 | 2.424 | 0.444 | 0.475 | 114.166 | 4.158 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 2 | 10 | resident (10) | 2.003 | 0.728 | 2.742 | 0.398 | 0.434 | 137.076 | 4.214 | — |
| win-x64/T | blake3 | warm | default | V1 | 4 | 10 | resident (10) | 3.192 | 0.936 | 3.356 | 0.250 | 0.275 | 137.803 | 3.874 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 4 | 10 | resident (10) | 3.252 | 0.911 | 3.607 | 0.245 | 0.277 | 182.910 | 3.977 | — |
| win-x64/T | blake3 | warm | default | V1 | 8 | 10 | resident (10) | 3.074 | 0.895 | 3.414 | 0.259 | 0.289 | 203.609 | 4.057 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 8 | 10 | resident (10) | 3.048 | 0.864 | 3.517 | 0.261 | 0.266 | 224.875 | 4.307 | — |

## Runs

- CORE-VERIFY-003/RUN-20261227-1343-e5a04d3-linux-arm64 (linux-arm64), execution 333e6e5df784e4a4710d40fe1a483d37, commit e5a04d3da360f24dc4eb5ff74942239ff63f9f14, plan 39688e3ad71e01e362b7cdd8faf2edc830f0e8689622234d95ad274c722a3c97, 690 samples, memory 16715862016 bytes, 4 logical processors (unavailable physical cores), CPU: CPU implementer 0x41, CPU part 0xd49, CPU revision 0, CPU variant 0x0, model name unavailable; storage: device sda (mount 8:1 /dev/sda1), fileSystem ext4, model Virtual Disk, rotational 1, size 161061273600 bytes, transport unavailable; S1 1073741824 bytes, SL 6442450944 bytes, T 855440301 bytes; started 2026-12-27 14:55:11Z, ended 2026-12-27 16:29:25Z
- CORE-VERIFY-003/RUN-20261227-1343-e5a04d3-linux-x64 (linux-x64), execution 37296a44f0c9abb0bbc77bb187e61088, commit e5a04d3da360f24dc4eb5ff74942239ff63f9f14, plan 39688e3ad71e01e362b7cdd8faf2edc830f0e8689622234d95ad274c722a3c97, 690 samples, memory 16759283712 bytes, 4 logical processors (2 physical cores), CPU: model name INTEL(R) XEON(R) PLATINUM 8573C; storage: device sda (mount 8:1 /dev/sda1), fileSystem ext4, model Virtual Disk, rotational 1, size 161061273600 bytes, transport unavailable; S1 1073741824 bytes, SL 6442450944 bytes, T 855440301 bytes; started 2026-12-27 14:57:29Z, ended 2026-12-27 16:40:33Z
- CORE-VERIFY-003/RUN-20261227-1343-e5a04d3-win-x64 (win-x64), execution b548322a1aa435d10ad8fed5e278f214, commit e5a04d3da360f24dc4eb5ff74942239ff63f9f14, plan 987d365b87f127debbf638eb109f9311f6699c20f96fc1d12036ca4e37882d31, 495 samples, memory 17174360064 bytes, 4 logical processors (2 physical cores), CPU: PROCESSOR_IDENTIFIER Intel64 Family 6 Model 207 Stepping 2, GenuineIntel, ProcessorNameString INTEL(R) XEON(R) PLATINUM 8573C; storage: busType NVMe, fileSystem NTFS, friendlyName Microsoft NVMe Direct Disk v2, mediaType SSD, size 236223201280 bytes, volume D:\; S1 1073741824 bytes, SL 6442450944 bytes, T 855440301 bytes; started 2026-12-27 14:56:29Z, ended 2026-12-27 16:13:24Z
