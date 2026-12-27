# CORE-VERIFY-003 decision: ADOPT

R1, R2 and R3 hold on 2 of 3 platforms; R1 fails on 0

Commit: fb40269649212edc30bcbf7e2a59a36213110c3d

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
| linux-arm64 | passed | indeterminate | holds | holds |
| linux-x64 | passed | holds | holds | holds |
| win-x64 | passed | holds | holds | holds |

| platform | rule | comparison | eligible blocks (of planned) | ratio over them | 95 % interval | status |
|---|---|---|---|---:|---|---|
| linux-arm64 | R1 | S1 warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.6049 | [1.5963, 1.6245] | indeterminate |
| linux-arm64 | R1 | SL warm | {0,1,2,3,4} (5 of 5) | 1.5868 | [1.5825, 1.6194] | indeterminate |
| linux-arm64 | R2 | warm | {0,1,2,3,4} (5 of 5) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.9186 | [1.8517, 1.9695] | holds |
| linux-arm64 | R2 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 3.8310 | [3.8304, 3.8339] | holds |
| linux-arm64 | R3 | warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 0.9921 | [0.9647, 1.0164] | holds |
| linux-arm64 | R3 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.3552 | [1.3531, 1.3561] | holds |
| linux-arm64 | R3' | warm (default) | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 0.9793 | [0.9265, 1.0270] | indeterminate |
| linux-x64 | R1 | S1 warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 2.2996 | [2.2675, 2.3984] | holds |
| linux-x64 | R1 | SL warm | {0,1,2,3,4} (5 of 5) | 2.4090 | [2.3840, 2.5291] | holds |
| linux-x64 | R2 | warm | {0,1,2,3,4} (5 of 5) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 2.3598 | [2.2841, 2.4021] | holds |
| linux-x64 | R2 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 3.8412 | [3.8390, 3.8424] | holds |
| linux-x64 | R3 | warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 0.9900 | [0.9613, 1.0537] | holds |
| linux-x64 | R3 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.3567 | [1.3559, 1.3578] | holds |
| linux-x64 | R3' | warm (default) | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.0183 | [0.9477, 1.0331] | indeterminate |
| win-x64 | R1 | S1 warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 2.4628 | [2.4074, 2.6296] | holds |
| win-x64 | R1 | SL warm | {0,1,2,3,4} (5 of 5) | 2.5000 | [2.3949, 2.5306] | holds |
| win-x64 | R2 | warm | {0,1,2,3,4} (5 of 5) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.9019 | [1.8682, 1.9747] | holds |
| win-x64 | R2 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) / {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 3.8202 | [3.8048, 3.8361] | holds |
| win-x64 | R3 | warm | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 0.9951 | [0.9751, 1.0408] | holds |
| win-x64 | R3 | throttled | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.3548 | [1.3538, 1.3558] | holds |
| win-x64 | R3' | warm (default) | {0,1,2,3,4,5,6,7,8,9} (10 of 10) | 1.0212 | [0.9871, 1.0670] | holds |

- linux-arm64 R1 S1 warm: V1 / V0, p50 GiB per CPU-second = 1.6049 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.5963, 1.6245] against >= 1.6
- linux-arm64 R1 SL warm: V1 / V0, p50 GiB per CPU-second = 1.5868 over blocks {0,1,2,3,4}, 95 % interval [1.5825, 1.6194] against >= 1.6
- linux-arm64 R2 warm: best V2 on SL / best V1 x K on T, p50 GiB/s = 1.9186 over blocks {0,1,2,3,4} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.8517, 1.9695] against > 1
  - SL/blake3/warm/spin-0: best 3.8738 GiB/s, ran 2026-12-27 10:37:25Z to 2026-12-27 10:41:16Z
  - T/blake3/warm/spin-0: best 2.0191 GiB/s, ran 2026-12-27 10:51:10Z to 2026-12-27 11:00:57Z
- linux-arm64 R2 throttled: best V2 on S1 / best V1 x K on T, p50 GiB/s = 3.8310 over blocks {0,1,2,3,4,5,6,7,8,9} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [3.8304, 3.8339] against > 1
  - S1/blake3/throttled/spin-0: best 0.6338 GiB/s, ran 2026-12-27 10:25:27Z to 2026-12-27 10:34:18Z
  - T/blake3/throttled/spin-0: best 0.1654 GiB/s, ran 2026-12-27 11:12:03Z to 2026-12-27 11:47:14Z
- linux-arm64 R3 warm: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 0.9921 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9647, 1.0164] against >= 0.95
- linux-arm64 R3 throttled: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.3552 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.3531, 1.3561] against >= 0.95
- linux-arm64 R3' warm (default): best V2-W2 x K / best V1 x K on T, p50 GiB/s = 0.9793 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9265, 1.0270] against >= 0.95
- linux-arm64 section 4.4: R3 warm holds: the statement of section 4.4 is not needed.
- linux-x64 R1 S1 warm: V1 / V0, p50 GiB per CPU-second = 2.2996 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [2.2675, 2.3984] against >= 1.6
- linux-x64 R1 SL warm: V1 / V0, p50 GiB per CPU-second = 2.4090 over blocks {0,1,2,3,4}, 95 % interval [2.3840, 2.5291] against >= 1.6
- linux-x64 R2 warm: best V2 on SL / best V1 x K on T, p50 GiB/s = 2.3598 over blocks {0,1,2,3,4} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [2.2841, 2.4021] against > 1
  - SL/blake3/warm/spin-0: best 10.6299 GiB/s, ran 2026-12-27 10:36:43Z to 2026-12-27 10:39:05Z
  - T/blake3/warm/spin-0: best 4.5046 GiB/s, ran 2026-12-27 10:48:00Z to 2026-12-27 10:56:23Z
- linux-x64 R2 throttled: best V2 on S1 / best V1 x K on T, p50 GiB/s = 3.8412 over blocks {0,1,2,3,4,5,6,7,8,9} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [3.8390, 3.8424] against > 1
  - S1/blake3/throttled/spin-0: best 0.6356 GiB/s, ran 2026-12-27 10:25:24Z to 2026-12-27 10:34:05Z
  - T/blake3/throttled/spin-0: best 0.1655 GiB/s, ran 2026-12-27 11:06:59Z to 2026-12-27 11:41:32Z
- linux-x64 R3 warm: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 0.9900 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9613, 1.0537] against >= 0.95
- linux-x64 R3 throttled: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.3567 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.3559, 1.3578] against >= 0.95
- linux-x64 R3' warm (default): best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.0183 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9477, 1.0331] against >= 0.95
- linux-x64 section 4.4: R3 warm holds: the statement of section 4.4 is not needed.
- win-x64 R1 S1 warm: V1 / V0, p50 GiB per CPU-second = 2.4628 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [2.4074, 2.6296] against >= 1.6
- win-x64 R1 SL warm: V1 / V0, p50 GiB per CPU-second = 2.5000 over blocks {0,1,2,3,4}, 95 % interval [2.3949, 2.5306] against >= 1.6
- win-x64 R2 warm: best V2 on SL / best V1 x K on T, p50 GiB/s = 1.9019 over blocks {0,1,2,3,4} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.8682, 1.9747] against > 1
  - SL/blake3/warm/spin-0: best 6.3236 GiB/s, ran 2026-12-27 10:31:48Z to 2026-12-27 10:34:40Z
  - T/blake3/warm/spin-0: best 3.3249 GiB/s, ran 2026-12-27 10:36:09Z to 2026-12-27 10:46:07Z
- win-x64 R2 throttled: best V2 on S1 / best V1 x K on T, p50 GiB/s = 3.8202 over blocks {0,1,2,3,4,5,6,7,8,9} | {0,1,2,3,4,5,6,7,8,9}, 95 % interval [3.8048, 3.8361] against > 1
  - S1/blake3/throttled/spin-0: best 0.6307 GiB/s, ran 2026-12-27 10:20:03Z to 2026-12-27 10:28:54Z
  - T/blake3/throttled/spin-0: best 0.1651 GiB/s, ran 2026-12-27 10:46:07Z to 2026-12-27 11:21:53Z
- win-x64 R3 warm: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 0.9951 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9751, 1.0408] against >= 0.95
- win-x64 R3 throttled: best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.3548 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [1.3538, 1.3558] against >= 0.95
- win-x64 R3' warm (default): best V2-W2 x K / best V1 x K on T, p50 GiB/s = 1.0212 over blocks {0,1,2,3,4,5,6,7,8,9}, 95 % interval [0.9871, 1.0670] against >= 0.95
- win-x64 section 4.4: R3 warm holds: the statement of section 4.4 is not needed.

## Point-estimate verdict (reported, not gating): ADOPT

R1, R2 and R3 hold on 2 of 3 platforms

| platform | R1 | R2 | R3 |
|---|---|---|---|
| linux-arm64 | fails | holds | holds |
| linux-x64 | holds | holds | holds |
| win-x64 | holds | holds | holds |

- linux-arm64 R1: S1 warm: V1/V0 = 1.605 GiB per CPU-second (0.967 / 0.603); SL warm: V1/V0 = 1.587 GiB per CPU-second (0.974 / 0.614)
- linux-arm64 R2: warm: best V2 on SL 3.874 GiB/s vs best V1 x K on T 2.019 GiB/s; throttled: best V2 on S1 0.634 GiB/s vs best V1 x K on T 0.165 GiB/s
- linux-arm64 R3: warm: best V2-W2 x K / best V1 x K on T = 0.992 (2.003 / 2.019 GiB/s); throttled: best V2-W2 x K / best V1 x K on T = 1.355 (0.224 / 0.165 GiB/s)
- linux-x64 R1: S1 warm: V1/V0 = 2.300 GiB per CPU-second (3.514 / 1.528); SL warm: V1/V0 = 2.409 GiB per CPU-second (3.726 / 1.547)
- linux-x64 R2: warm: best V2 on SL 10.630 GiB/s vs best V1 x K on T 4.505 GiB/s; throttled: best V2 on S1 0.636 GiB/s vs best V1 x K on T 0.165 GiB/s
- linux-x64 R3: warm: best V2-W2 x K / best V1 x K on T = 0.990 (4.460 / 4.505 GiB/s); throttled: best V2-W2 x K / best V1 x K on T = 1.357 (0.225 / 0.165 GiB/s)
- win-x64 R1: S1 warm: V1/V0 = 2.463 GiB per CPU-second (2.370 / 0.962); SL warm: V1/V0 = 2.500 GiB per CPU-second (2.560 / 1.024)
- win-x64 R2: warm: best V2 on SL 6.324 GiB/s vs best V1 x K on T 3.325 GiB/s; throttled: best V2 on S1 0.631 GiB/s vs best V1 x K on T 0.165 GiB/s
- win-x64 R3: warm: best V2-W2 x K / best V1 x K on T = 0.995 (3.309 / 3.325 GiB/s); throttled: best V2-W2 x K / best V1 x K on T = 1.355 (0.224 / 0.165 GiB/s)

## Section 7

- Limitation 4 settled: yes (yes: 6 of 6 uncached reads successful; yes: all six positive-control trials pass; yes: the SL warm aggregates are resident; yes: win-x64 R1 holds; yes: win-x64 R2 holds)
- R2 margin (lower bound >= 1.25 in both modes on at least two platforms where R1-R3 hold): met (linux-x64, win-x64)
- Plan step 4 of #186 opens: yes
- Effect: Overturns the DEFER of CORE-VERIFY-002, which becomes SUPERSEDED by this record. The public-shape discussion of #186 (plan step 4) opens on this record's evidence. No API is added by this experiment.
- No public-API pull request of #186 merges until an independent confirmatory execution (a new workflow run of this frozen protocol, with new RunIds and its own record) reproduces ADOPT with limitation 4 settled and the R2 margin met (section 7).

## Limitations of CORE-VERIFY-002

1. **RunId per execution:** settled. P1-P4 pass
2. **R2 on one runner:** reported. linux-arm64: R2 holds from one document (job execute, runner GitHub Actions 1000103978); linux-x64: R2 holds from one document (job execute, runner GitHub Actions 1000103969); win-x64: R2 holds from one document (job execute, runner GitHub Actions 1000103905)
3. **Provenance in the evaluator:** settled. the rules were evaluated after P1-P9 passed
4. **Windows warm large file:** settled. yes: 6 of 6 uncached reads successful; yes: all six positive-control trials pass; yes: the SL warm aggregates are resident; yes: win-x64 R1 holds; yes: win-x64 R2 holds
5. **x64 R3:** reported. linux-arm64: R3 warm 0.9921 [0.9647, 1.0164] holds, R3 throttled 1.3552 [1.3531, 1.3561] holds, R3' 0.9793 [0.9265, 1.0270] indeterminate. R3 warm holds: the statement of section 4.4 is not needed. linux-x64: R3 warm 0.9900 [0.9613, 1.0537] holds, R3 throttled 1.3567 [1.3559, 1.3578] holds, R3' 1.0183 [0.9477, 1.0331] indeterminate. R3 warm holds: the statement of section 4.4 is not needed. win-x64: R3 warm 0.9951 [0.9751, 1.0408] holds, R3 throttled 1.3548 [1.3538, 1.3558] holds, R3' 1.0212 [0.9871, 1.0670] holds. R3 warm holds: the statement of section 4.4 is not needed.

## Residency, calibration and reference

| platform | SL bytes | calibration | U GiB/s | threshold GiB/s | controls | SL warm probes GiB/s (x U) | pre-read resident / not / unverified | verdicts changed by decide |
|---|---:|---|---:|---:|---|---|---|---:|
| linux-arm64 | 6442450944 | passed (3 trials) | — | — | n/a | 10.831–14.647 (—–—) | 495 / 0 / 0 | 0 |
| linux-x64 | 6442450944 | passed (3 trials) | — | — | n/a | 21.395–30.257 (—–—) | 495 / 0 / 0 | 0 |
| win-x64 | 6442450944 | passed (3 trials) | 0.521 | 1.563 | passed | 9.064–9.695 (17.393–18.603) | 495 / 0 / 0 | 0 |

win-x64:
- positive control 1 trial 0: probe 9.351 GiB/s against 1.563: pass; against the final threshold: pass
- positive control 1 trial 1: probe 9.399 GiB/s against 1.563: pass; against the final threshold: pass
- positive control 1 trial 2: probe 9.125 GiB/s against 1.563: pass; against the final threshold: pass
- positive control 2 trial 0: probe 9.019 GiB/s against 1.563: pass; against the final threshold: pass
- positive control 2 trial 1: probe 8.915 GiB/s against 1.563: pass; against the final threshold: pass
- positive control 2 trial 2: probe 8.895 GiB/s against 1.563: pass; against the final threshold: pass

## Aggregates (decide's residency verdicts)

| platform/workload | suite | mode | pool | lane | K | n | residency (resident) | p50 GiB/s | p50 GiB per CPU-s | p50 cores | p50 wall s | p95 wall s | p50 peak over idle MiB | min probe GiB/s | min resident |
|---|---|---|---|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| linux-arm64/S1 | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.646 | 0.603 | 1.072 | 1.549 | 1.573 | 34.273 | 13.219 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 0.977 | 0.967 | 1.009 | 1.024 | 1.029 | 46.447 | 13.549 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 1.956 | 0.964 | 2.030 | 0.511 | 0.516 | 51.352 | 12.922 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V2-W4 | 1 | 10 | resident (10) | 3.704 | 0.958 | 3.849 | 0.270 | 0.277 | 67.283 | 13.264 | 1.000 |
| linux-arm64/S1 | blake3 | warm | spin-0 | V2-W8 | 1 | 10 | resident (10) | 3.678 | 0.952 | 3.841 | 0.272 | 0.277 | 95.732 | 13.479 | 1.000 |
| linux-arm64/S1 | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.424 | 0.523 | 0.811 | 2.360 | 2.411 | 32.184 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.429 | 0.919 | 0.467 | 2.328 | 2.349 | 42.969 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.429 | 0.831 | 0.515 | 2.333 | 2.346 | 51.771 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V2-W4 | 1 | 10 | n/a (0) | 0.430 | 0.755 | 0.570 | 2.326 | 2.360 | 64.195 | — | — |
| linux-arm64/S1 | blake3 | cold | spin-0 | V2-W8 | 1 | 10 | n/a (0) | 0.428 | 0.733 | 0.583 | 2.339 | 2.374 | 92.812 | — | — |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.081 | 0.575 | 0.141 | 12.308 | 12.308 | 36.582 | 8.603 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.081 | 0.788 | 0.103 | 12.341 | 12.342 | 47.734 | 8.960 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.162 | 0.809 | 0.200 | 6.188 | 6.191 | 53.926 | 8.926 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V2-W4 | 1 | 10 | resident (10) | 0.322 | 0.801 | 0.403 | 3.101 | 3.103 | 63.734 | 9.149 | 1.000 |
| linux-arm64/S1 | blake3 | throttled | spin-0 | V2-W8 | 1 | 10 | resident (10) | 0.634 | 0.810 | 0.783 | 1.578 | 1.579 | 96.139 | 8.925 | 1.000 |
| linux-arm64/S1 | sha256 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.837 | 0.772 | 1.082 | 1.195 | 1.219 | 33.098 | 9.105 | 1.000 |
| linux-arm64/S1 | sha256 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.516 | 1.457 | 1.035 | 0.659 | 0.670 | 46.658 | 9.158 | 1.000 |
| linux-arm64/S1 | blake3 | warm | default | V0 | 1 | 10 | resident (10) | 0.644 | 0.425 | 1.514 | 1.553 | 1.566 | 34.314 | 9.307 | 1.000 |
| linux-arm64/S1 | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 0.947 | 0.926 | 1.022 | 1.056 | 1.059 | 46.305 | 9.301 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V0 | 1 | 5 | resident (5) | 0.649 | 0.614 | 1.058 | 9.241 | 9.415 | 35.125 | 12.728 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V1 | 1 | 5 | resident (5) | 0.981 | 0.974 | 1.007 | 6.116 | 6.123 | 56.625 | 13.285 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V2-W2 | 1 | 5 | resident (5) | 1.985 | 0.981 | 2.022 | 3.023 | 3.025 | 65.164 | 14.039 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V2-W4 | 1 | 5 | resident (5) | 3.874 | 0.983 | 3.943 | 1.549 | 1.556 | 73.344 | 13.899 | 1.000 |
| linux-arm64/SL | blake3 | warm | spin-0 | V2-W8 | 1 | 5 | resident (5) | 3.819 | 0.971 | 3.931 | 1.571 | 1.602 | 105.594 | 13.843 | 1.000 |
| linux-arm64/SL | blake3 | cold | spin-0 | V0 | 1 | 5 | n/a (0) | 0.390 | 0.536 | 0.729 | 15.368 | 15.377 | 32.305 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V1 | 1 | 5 | n/a (0) | 0.391 | 0.929 | 0.420 | 15.364 | 15.369 | 53.883 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V2-W2 | 1 | 5 | n/a (0) | 0.391 | 0.852 | 0.459 | 15.341 | 15.374 | 58.773 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V2-W4 | 1 | 5 | n/a (0) | 0.391 | 0.779 | 0.502 | 15.355 | 15.365 | 73.918 | — | — |
| linux-arm64/SL | blake3 | cold | spin-0 | V2-W8 | 1 | 5 | n/a (0) | 0.391 | 0.756 | 0.517 | 15.353 | 15.393 | 102.684 | — | — |
| linux-arm64/SL | blake3 | warm | default | V0 | 1 | 5 | resident (5) | 0.652 | 0.433 | 1.509 | 9.196 | 9.208 | 34.828 | 10.831 | 1.000 |
| linux-arm64/SL | blake3 | warm | default | V1 | 1 | 5 | resident (5) | 0.972 | 0.953 | 1.020 | 6.171 | 6.191 | 56.527 | 11.186 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.506 | 0.390 | 1.301 | 1.573 | 1.590 | 48.500 | 10.215 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 0.636 | 0.511 | 1.243 | 1.253 | 1.282 | 118.408 | 10.149 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.759 | 0.459 | 1.654 | 1.049 | 1.097 | 152.604 | 9.480 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 2 | 10 | resident (10) | 0.961 | 0.418 | 2.288 | 0.829 | 0.863 | 48.898 | 9.476 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 2 | 10 | resident (10) | 1.204 | 0.526 | 2.290 | 0.662 | 0.743 | 150.320 | 9.768 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 2 | 10 | resident (10) | 1.385 | 0.538 | 2.590 | 0.575 | 0.599 | 177.646 | 9.671 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 4 | 10 | resident (10) | 1.518 | 0.479 | 3.233 | 0.525 | 0.567 | 53.080 | 10.012 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 4 | 10 | resident (10) | 1.910 | 0.595 | 3.216 | 0.417 | 0.446 | 192.100 | 10.227 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 4 | 10 | resident (10) | 2.003 | 0.583 | 3.447 | 0.398 | 0.431 | 246.791 | 10.138 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V0 | 8 | 10 | resident (10) | 1.698 | 0.488 | 3.464 | 0.469 | 0.491 | 62.736 | 10.010 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V1 | 8 | 10 | resident (10) | 2.019 | 0.555 | 3.656 | 0.395 | 0.421 | 230.457 | 10.079 | 1.000 |
| linux-arm64/T | blake3 | warm | spin-0 | V2-W2 | 8 | 10 | resident (10) | 1.919 | 0.523 | 3.692 | 0.415 | 0.448 | 297.740 | 10.446 | 1.000 |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.250 | 0.294 | 0.855 | 3.184 | 3.269 | 39.018 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.288 | 0.380 | 0.772 | 2.764 | 2.884 | 112.709 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.284 | 0.345 | 0.823 | 2.807 | 2.877 | 129.004 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 2 | 10 | n/a (0) | 0.420 | 0.288 | 1.457 | 1.896 | 1.905 | 41.010 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 2 | 10 | n/a (0) | 0.421 | 0.369 | 1.144 | 1.894 | 1.960 | 138.590 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 2 | 10 | n/a (0) | 0.424 | 0.342 | 1.237 | 1.879 | 1.906 | 160.607 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 4 | 10 | n/a (0) | 0.430 | 0.297 | 1.448 | 1.853 | 1.866 | 41.014 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 4 | 10 | n/a (0) | 0.431 | 0.389 | 1.111 | 1.848 | 1.864 | 176.326 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 4 | 10 | n/a (0) | 0.434 | 0.357 | 1.214 | 1.835 | 1.849 | 249.615 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V0 | 8 | 10 | n/a (0) | 0.430 | 0.310 | 1.396 | 1.853 | 1.866 | 44.859 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V1 | 8 | 10 | n/a (0) | 0.432 | 0.385 | 1.127 | 1.842 | 1.871 | 217.363 | — | — |
| linux-arm64/T | blake3 | cold | spin-0 | V2-W2 | 8 | 10 | n/a (0) | 0.431 | 0.347 | 1.240 | 1.847 | 1.886 | 302.568 | — | — |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.031 | 0.199 | 0.155 | 25.849 | 25.850 | 49.520 | 7.262 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.025 | 0.288 | 0.086 | 32.182 | 32.183 | 99.211 | 7.277 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.032 | 0.297 | 0.107 | 25.021 | 25.070 | 138.271 | 7.580 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 2 | 10 | resident (10) | 0.060 | 0.195 | 0.308 | 13.316 | 13.317 | 51.881 | 7.332 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 2 | 10 | resident (10) | 0.048 | 0.298 | 0.162 | 16.430 | 16.431 | 124.600 | 7.351 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 2 | 10 | resident (10) | 0.063 | 0.299 | 0.211 | 12.610 | 12.635 | 158.016 | 7.451 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 4 | 10 | resident (10) | 0.111 | 0.236 | 0.471 | 7.176 | 7.178 | 83.145 | 7.371 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 4 | 10 | resident (10) | 0.091 | 0.310 | 0.293 | 8.761 | 8.763 | 171.195 | 7.381 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 4 | 10 | resident (10) | 0.121 | 0.307 | 0.393 | 6.591 | 6.603 | 173.289 | 7.557 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V0 | 8 | 10 | resident (10) | 0.203 | 0.260 | 0.780 | 3.934 | 3.935 | 117.869 | 7.379 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V1 | 8 | 10 | resident (10) | 0.165 | 0.328 | 0.504 | 4.816 | 4.816 | 199.410 | 5.388 | 1.000 |
| linux-arm64/T | blake3 | throttled | spin-0 | V2-W2 | 8 | 10 | resident (10) | 0.224 | 0.321 | 0.699 | 3.553 | 3.562 | 203.014 | 7.508 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 0.634 | 0.416 | 1.523 | 1.256 | 1.295 | 119.461 | 8.151 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 1 | 10 | resident (10) | 0.779 | 0.386 | 2.013 | 1.023 | 1.090 | 143.900 | 7.912 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 2 | 10 | resident (10) | 1.219 | 0.474 | 2.583 | 0.653 | 0.673 | 141.324 | 7.948 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 2 | 10 | resident (10) | 1.447 | 0.508 | 2.851 | 0.551 | 0.568 | 147.105 | 8.221 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 4 | 10 | resident (10) | 2.073 | 0.610 | 3.393 | 0.384 | 0.425 | 180.068 | 7.997 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 4 | 10 | resident (10) | 2.030 | 0.578 | 3.490 | 0.392 | 0.413 | 231.891 | 7.847 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V1 | 8 | 10 | resident (10) | 2.014 | 0.550 | 3.657 | 0.396 | 0.429 | 224.260 | 8.026 | 1.000 |
| linux-arm64/T | blake3 | warm | default | V2-W2 | 8 | 10 | resident (10) | 1.932 | 0.529 | 3.651 | 0.412 | 0.445 | 268.107 | 8.077 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 1.803 | 1.528 | 1.179 | 0.555 | 0.587 | 32.955 | 28.220 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 3.810 | 3.514 | 1.081 | 0.262 | 0.269 | 45.867 | 29.084 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 7.127 | 3.216 | 2.215 | 0.140 | 0.145 | 50.998 | 22.909 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V2-W4 | 1 | 10 | resident (10) | 9.930 | 2.758 | 3.631 | 0.101 | 0.109 | 62.604 | 28.963 | 1.000 |
| linux-x64/S1 | blake3 | warm | spin-0 | V2-W8 | 1 | 10 | resident (10) | 9.043 | 2.443 | 3.732 | 0.111 | 0.124 | 91.236 | 23.595 | 1.000 |
| linux-x64/S1 | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.426 | 1.322 | 0.319 | 2.350 | 2.383 | 31.727 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.427 | 2.738 | 0.156 | 2.344 | 2.560 | 42.965 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.427 | 2.044 | 0.209 | 2.343 | 2.597 | 48.166 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V2-W4 | 1 | 10 | n/a (0) | 0.427 | 1.726 | 0.243 | 2.343 | 2.738 | 63.977 | — | — |
| linux-x64/S1 | blake3 | cold | spin-0 | V2-W8 | 1 | 10 | n/a (0) | 0.427 | 1.492 | 0.288 | 2.340 | 2.361 | 92.451 | — | — |
| linux-x64/S1 | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.081 | 1.474 | 0.055 | 12.306 | 12.307 | 32.943 | 17.877 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.081 | 2.350 | 0.034 | 12.338 | 12.339 | 46.830 | 17.768 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.162 | 2.264 | 0.071 | 6.185 | 6.186 | 51.268 | 17.663 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V2-W4 | 1 | 10 | resident (10) | 0.323 | 2.043 | 0.158 | 3.097 | 3.099 | 63.613 | 15.919 | 1.000 |
| linux-x64/S1 | blake3 | throttled | spin-0 | V2-W8 | 1 | 10 | resident (10) | 0.636 | 1.784 | 0.356 | 1.573 | 1.575 | 95.254 | 17.688 | 1.000 |
| linux-x64/S1 | sha256 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 1.122 | 1.016 | 1.107 | 0.891 | 0.946 | 33.246 | 17.509 | 1.000 |
| linux-x64/S1 | sha256 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.669 | 1.599 | 1.045 | 0.599 | 0.620 | 45.689 | 17.473 | 1.000 |
| linux-x64/S1 | blake3 | warm | default | V0 | 1 | 10 | resident (10) | 1.926 | 0.937 | 2.054 | 0.519 | 0.542 | 32.879 | 17.561 | 1.000 |
| linux-x64/S1 | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 3.503 | 3.082 | 1.135 | 0.285 | 0.294 | 45.820 | 18.007 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V0 | 1 | 5 | resident (5) | 1.766 | 1.547 | 1.142 | 3.398 | 3.588 | 33.438 | 28.736 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V1 | 1 | 5 | resident (5) | 3.823 | 3.726 | 1.027 | 1.569 | 1.581 | 56.004 | 29.209 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V2-W2 | 1 | 5 | resident (5) | 7.234 | 3.441 | 2.102 | 0.829 | 0.844 | 61.520 | 28.847 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V2-W4 | 1 | 5 | resident (5) | 10.630 | 2.737 | 3.874 | 0.564 | 0.581 | 76.434 | 28.964 | 1.000 |
| linux-x64/SL | blake3 | warm | spin-0 | V2-W8 | 1 | 5 | resident (5) | 9.576 | 2.470 | 3.885 | 0.627 | 0.690 | 100.895 | 28.961 | 1.000 |
| linux-x64/SL | blake3 | cold | spin-0 | V0 | 1 | 5 | n/a (0) | 0.390 | 1.347 | 0.290 | 15.371 | 16.232 | 31.562 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V1 | 1 | 5 | n/a (0) | 0.391 | 2.830 | 0.138 | 15.351 | 15.371 | 53.195 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V2-W2 | 1 | 5 | n/a (0) | 0.391 | 2.122 | 0.184 | 15.352 | 15.392 | 58.008 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V2-W4 | 1 | 5 | n/a (0) | 0.390 | 1.773 | 0.220 | 15.376 | 15.522 | 70.625 | — | — |
| linux-x64/SL | blake3 | cold | spin-0 | V2-W8 | 1 | 5 | n/a (0) | 0.391 | 1.571 | 0.249 | 15.355 | 15.401 | 101.992 | — | — |
| linux-x64/SL | blake3 | warm | default | V0 | 1 | 5 | resident (5) | 1.974 | 0.975 | 2.024 | 3.039 | 3.138 | 33.422 | 21.395 | 1.000 |
| linux-x64/SL | blake3 | warm | default | V1 | 1 | 5 | resident (5) | 3.647 | 3.340 | 1.092 | 1.645 | 1.677 | 55.848 | 21.658 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 1.315 | 0.916 | 1.476 | 0.606 | 0.625 | 48.562 | 19.840 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 2.043 | 1.485 | 1.362 | 0.390 | 0.405 | 105.695 | 21.127 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 2.183 | 1.486 | 1.460 | 0.365 | 0.389 | 119.057 | 21.497 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 2 | 10 | resident (10) | 2.260 | 0.981 | 2.317 | 0.353 | 0.370 | 50.465 | 20.002 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 2 | 10 | resident (10) | 3.305 | 1.567 | 2.145 | 0.241 | 0.258 | 131.842 | 17.159 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 2 | 10 | resident (10) | 3.744 | 1.557 | 2.392 | 0.213 | 0.224 | 148.088 | 18.598 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 4 | 10 | resident (10) | 3.181 | 1.002 | 3.166 | 0.250 | 0.268 | 52.629 | 17.849 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 4 | 10 | resident (10) | 4.505 | 1.501 | 3.023 | 0.177 | 0.182 | 168.055 | 19.464 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 4 | 10 | resident (10) | 4.460 | 1.421 | 3.160 | 0.179 | 0.188 | 214.453 | 21.098 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V0 | 8 | 10 | resident (10) | 3.343 | 0.975 | 3.439 | 0.238 | 0.251 | 61.824 | 19.787 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V1 | 8 | 10 | resident (10) | 4.171 | 1.308 | 3.237 | 0.191 | 0.204 | 232.730 | 14.250 | 1.000 |
| linux-x64/T | blake3 | warm | spin-0 | V2-W2 | 8 | 10 | resident (10) | 4.179 | 1.283 | 3.239 | 0.191 | 0.207 | 251.529 | 15.145 | 1.000 |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 1 | 10 | n/a (0) | 0.343 | 0.677 | 0.502 | 2.321 | 2.518 | 36.463 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 1 | 10 | n/a (0) | 0.359 | 0.969 | 0.368 | 2.219 | 2.787 | 117.346 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 1 | 10 | n/a (0) | 0.350 | 0.794 | 0.442 | 2.279 | 2.399 | 129.143 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 2 | 10 | n/a (0) | 0.428 | 0.628 | 0.681 | 1.861 | 1.867 | 37.008 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 2 | 10 | n/a (0) | 0.430 | 0.887 | 0.480 | 1.853 | 1.912 | 129.230 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 2 | 10 | n/a (0) | 0.430 | 0.739 | 0.579 | 1.854 | 1.870 | 139.775 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 4 | 10 | n/a (0) | 0.431 | 0.583 | 0.739 | 1.847 | 1.861 | 38.928 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 4 | 10 | n/a (0) | 0.429 | 0.818 | 0.526 | 1.858 | 1.876 | 154.438 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 4 | 10 | n/a (0) | 0.431 | 0.703 | 0.613 | 1.848 | 2.192 | 192.215 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V0 | 8 | 10 | n/a (0) | 0.430 | 0.560 | 0.771 | 1.851 | 1.864 | 41.881 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V1 | 8 | 10 | n/a (0) | 0.430 | 0.754 | 0.570 | 1.854 | 1.900 | 221.551 | — | — |
| linux-x64/T | blake3 | cold | spin-0 | V2-W2 | 8 | 10 | n/a (0) | 0.430 | 0.659 | 0.656 | 1.852 | 1.879 | 247.271 | — | — |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.031 | 0.379 | 0.081 | 25.848 | 25.849 | 49.387 | 15.145 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.025 | 0.577 | 0.043 | 32.181 | 32.182 | 105.740 | 15.424 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.032 | 0.576 | 0.055 | 25.054 | 25.104 | 111.021 | 14.462 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 2 | 10 | resident (10) | 0.060 | 0.381 | 0.157 | 13.315 | 13.315 | 49.873 | 15.615 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 2 | 10 | resident (10) | 0.048 | 0.578 | 0.084 | 16.429 | 16.430 | 126.146 | 15.671 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 2 | 10 | resident (10) | 0.063 | 0.593 | 0.106 | 12.632 | 12.647 | 149.654 | 15.828 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 4 | 10 | resident (10) | 0.111 | 0.440 | 0.252 | 7.174 | 7.175 | 75.861 | 15.225 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 4 | 10 | resident (10) | 0.091 | 0.618 | 0.147 | 8.759 | 8.760 | 157.279 | 15.647 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 4 | 10 | resident (10) | 0.121 | 0.625 | 0.194 | 6.581 | 6.595 | 160.334 | 15.517 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V0 | 8 | 10 | resident (10) | 0.203 | 0.493 | 0.411 | 3.933 | 3.934 | 104.109 | 15.334 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V1 | 8 | 10 | resident (10) | 0.165 | 0.662 | 0.250 | 4.814 | 4.815 | 192.840 | 14.108 | 1.000 |
| linux-x64/T | blake3 | throttled | spin-0 | V2-W2 | 8 | 10 | resident (10) | 0.225 | 0.662 | 0.339 | 3.549 | 3.552 | 199.387 | 15.925 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 1.967 | 1.025 | 1.947 | 0.405 | 0.419 | 110.826 | 14.703 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 1 | 10 | resident (10) | 2.206 | 0.951 | 2.368 | 0.361 | 0.391 | 130.633 | 15.510 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 2 | 10 | resident (10) | 3.150 | 1.114 | 2.801 | 0.253 | 0.263 | 131.590 | 14.991 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 2 | 10 | resident (10) | 3.541 | 1.147 | 3.098 | 0.225 | 0.232 | 151.668 | 13.936 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 4 | 10 | resident (10) | 4.267 | 1.365 | 3.213 | 0.187 | 0.204 | 182.010 | 14.601 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 4 | 10 | resident (10) | 4.346 | 1.288 | 3.384 | 0.183 | 0.197 | 211.027 | 14.516 | 1.000 |
| linux-x64/T | blake3 | warm | default | V1 | 8 | 10 | resident (10) | 4.142 | 1.222 | 3.378 | 0.192 | 0.214 | 227.621 | 10.677 | 1.000 |
| linux-x64/T | blake3 | warm | default | V2-W2 | 8 | 10 | resident (10) | 3.842 | 1.167 | 3.328 | 0.207 | 0.237 | 241.729 | 14.820 | 1.000 |
| win-x64/S1 | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.993 | 0.962 | 1.025 | 1.007 | 1.188 | 21.490 | 6.484 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 2.450 | 2.370 | 1.027 | 0.408 | 0.416 | 34.025 | 8.807 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 4.133 | 2.099 | 1.975 | 0.242 | 0.298 | 38.328 | 6.964 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V2-W4 | 1 | 10 | resident (10) | 5.723 | 1.803 | 3.130 | 0.175 | 0.219 | 57.961 | 7.780 | — |
| win-x64/S1 | blake3 | warm | spin-0 | V2-W8 | 1 | 10 | resident (10) | 5.411 | 1.641 | 3.259 | 0.185 | 0.232 | 86.531 | 8.458 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.081 | 1.000 | 0.081 | 12.319 | 12.322 | 21.285 | 9.279 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.081 | 1.665 | 0.049 | 12.347 | 12.354 | 32.424 | 8.806 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.161 | 1.778 | 0.091 | 6.196 | 6.207 | 39.176 | 9.215 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V2-W4 | 1 | 10 | resident (10) | 0.322 | 1.407 | 0.229 | 3.109 | 3.123 | 54.875 | 8.935 | — |
| win-x64/S1 | blake3 | throttled | spin-0 | V2-W8 | 1 | 10 | resident (10) | 0.631 | 1.321 | 0.476 | 1.586 | 1.594 | 87.398 | 8.644 | — |
| win-x64/S1 | sha256 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.759 | 0.744 | 1.034 | 1.317 | 1.352 | 20.783 | 9.045 | — |
| win-x64/S1 | sha256 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.380 | 1.377 | 1.002 | 0.725 | 0.726 | 33.115 | 9.075 | — |
| win-x64/S1 | blake3 | warm | default | V0 | 1 | 10 | resident (10) | 1.017 | 0.790 | 1.286 | 0.983 | 1.014 | 21.506 | 8.986 | — |
| win-x64/S1 | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 2.495 | 2.370 | 1.034 | 0.401 | 0.411 | 33.832 | 9.206 | — |
| win-x64/SL | blake3 | warm | spin-0 | V0 | 1 | 5 | resident (5) | 1.059 | 1.024 | 1.034 | 5.667 | 5.681 | 19.879 | 9.451 | — |
| win-x64/SL | blake3 | warm | spin-0 | V1 | 1 | 5 | resident (5) | 2.584 | 2.560 | 1.013 | 2.322 | 2.422 | 44.109 | 9.261 | — |
| win-x64/SL | blake3 | warm | spin-0 | V2-W2 | 1 | 5 | resident (5) | 4.658 | 2.327 | 2.001 | 1.288 | 1.325 | 48.777 | 9.170 | — |
| win-x64/SL | blake3 | warm | spin-0 | V2-W4 | 1 | 5 | resident (5) | 6.324 | 1.846 | 3.444 | 0.949 | 0.950 | 67.406 | 9.064 | — |
| win-x64/SL | blake3 | warm | spin-0 | V2-W8 | 1 | 5 | resident (5) | 5.846 | 1.707 | 3.449 | 1.026 | 1.033 | 95.914 | 9.482 | — |
| win-x64/SL | blake3 | warm | default | V0 | 1 | 5 | resident (5) | 1.056 | 0.817 | 1.267 | 5.682 | 5.928 | 20.301 | 9.431 | — |
| win-x64/SL | blake3 | warm | default | V1 | 1 | 5 | resident (5) | 2.519 | 2.477 | 1.017 | 2.382 | 2.397 | 44.145 | 9.208 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 1 | 10 | resident (10) | 0.710 | 0.554 | 1.281 | 1.122 | 1.158 | 38.250 | 5.090 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 1 | 10 | resident (10) | 1.166 | 0.857 | 1.335 | 0.683 | 0.747 | 99.881 | 5.330 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 1 | 10 | resident (10) | 1.183 | 0.718 | 1.655 | 0.673 | 0.685 | 107.443 | 5.238 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 2 | 10 | resident (10) | 1.164 | 0.548 | 2.146 | 0.685 | 0.699 | 44.633 | 5.402 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 2 | 10 | resident (10) | 1.897 | 0.857 | 2.193 | 0.420 | 0.449 | 118.416 | 5.230 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 2 | 10 | resident (10) | 2.028 | 0.791 | 2.565 | 0.393 | 0.411 | 129.646 | 4.788 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 4 | 10 | resident (10) | 1.951 | 0.573 | 3.408 | 0.408 | 0.432 | 43.168 | 5.384 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 4 | 10 | resident (10) | 3.209 | 0.962 | 3.405 | 0.248 | 0.277 | 150.000 | 5.415 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 4 | 10 | resident (10) | 3.287 | 0.945 | 3.470 | 0.242 | 0.287 | 177.598 | 5.601 | — |
| win-x64/T | blake3 | warm | spin-0 | V0 | 8 | 10 | resident (10) | 1.974 | 0.576 | 3.465 | 0.404 | 0.420 | 43.406 | 5.376 | — |
| win-x64/T | blake3 | warm | spin-0 | V1 | 8 | 10 | resident (10) | 3.325 | 0.944 | 3.521 | 0.240 | 0.250 | 197.908 | 4.231 | — |
| win-x64/T | blake3 | warm | spin-0 | V2-W2 | 8 | 10 | resident (10) | 3.309 | 0.927 | 3.572 | 0.241 | 0.272 | 209.939 | 5.088 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 1 | 10 | resident (10) | 0.031 | 0.324 | 0.095 | 25.859 | 25.871 | 43.709 | 4.920 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 1 | 10 | resident (10) | 0.025 | 0.513 | 0.048 | 32.189 | 32.199 | 105.912 | 5.268 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 1 | 10 | resident (10) | 0.032 | 0.526 | 0.060 | 25.061 | 25.100 | 113.232 | 5.371 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 2 | 10 | resident (10) | 0.060 | 0.324 | 0.185 | 13.320 | 13.332 | 57.863 | 5.382 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 2 | 10 | resident (10) | 0.048 | 0.510 | 0.095 | 16.437 | 16.445 | 117.031 | 5.068 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 2 | 10 | resident (10) | 0.063 | 0.500 | 0.126 | 12.653 | 12.671 | 147.592 | 5.160 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 4 | 10 | resident (10) | 0.111 | 0.326 | 0.340 | 7.186 | 7.197 | 91.674 | 4.942 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 4 | 10 | resident (10) | 0.091 | 0.537 | 0.169 | 8.765 | 8.780 | 147.867 | 5.381 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 4 | 10 | resident (10) | 0.121 | 0.513 | 0.235 | 6.605 | 6.615 | 163.361 | 5.451 | — |
| win-x64/T | blake3 | throttled | spin-0 | V0 | 8 | 10 | resident (10) | 0.202 | 0.355 | 0.568 | 3.946 | 3.960 | 127.283 | 5.254 | — |
| win-x64/T | blake3 | throttled | spin-0 | V1 | 8 | 10 | resident (10) | 0.165 | 0.573 | 0.288 | 4.826 | 4.834 | 186.010 | 5.246 | — |
| win-x64/T | blake3 | throttled | spin-0 | V2-W2 | 8 | 10 | resident (10) | 0.224 | 0.604 | 0.371 | 3.562 | 3.582 | 217.941 | 5.386 | — |
| win-x64/T | blake3 | warm | default | V1 | 1 | 10 | resident (10) | 1.153 | 0.755 | 1.494 | 0.691 | 0.741 | 89.369 | 5.465 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 1 | 10 | resident (10) | 1.210 | 0.654 | 1.831 | 0.659 | 0.688 | 107.588 | 5.289 | — |
| win-x64/T | blake3 | warm | default | V1 | 2 | 10 | resident (10) | 1.888 | 0.750 | 2.498 | 0.422 | 0.450 | 118.855 | 5.553 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 2 | 10 | resident (10) | 2.127 | 0.767 | 2.847 | 0.375 | 0.402 | 139.789 | 5.224 | — |
| win-x64/T | blake3 | warm | default | V1 | 4 | 10 | resident (10) | 3.257 | 0.990 | 3.247 | 0.245 | 0.281 | 140.350 | 5.581 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 4 | 10 | resident (10) | 3.237 | 0.895 | 3.634 | 0.246 | 0.258 | 168.803 | 5.449 | — |
| win-x64/T | blake3 | warm | default | V1 | 8 | 10 | resident (10) | 3.280 | 0.936 | 3.442 | 0.243 | 0.270 | 180.859 | 5.397 | — |
| win-x64/T | blake3 | warm | default | V2-W2 | 8 | 10 | resident (10) | 3.350 | 0.903 | 3.707 | 0.238 | 0.258 | 218.717 | 5.191 | — |

## Runs

- CORE-VERIFY-003/RUN-20261227-1332-fb40269-linux-arm64 (linux-arm64), execution 92fbe3cc940dfe598d1925ca9130075f, commit fb40269649212edc30bcbf7e2a59a36213110c3d, plan 39688e3ad71e01e362b7cdd8faf2edc830f0e8689622234d95ad274c722a3c97, 690 samples, memory 16715862016 bytes, 4 logical processors (unavailable physical cores), CPU: CPU implementer 0x41, CPU part 0xd49, CPU revision 0, CPU variant 0x0, model name unavailable; storage: device sda (mount 8:1 /dev/sda1), fileSystem ext4, model Virtual Disk, rotational 1, size 161061273600 bytes, transport unavailable; S1 1073741824 bytes, SL 6442450944 bytes, T 855440301 bytes; started 2026-12-27 10:17:09Z, ended 2026-12-27 11:53:45Z
- CORE-VERIFY-003/RUN-20261227-1332-fb40269-linux-x64 (linux-x64), execution 8e918bdc15f6d1bfc4393af10fbbcadd, commit fb40269649212edc30bcbf7e2a59a36213110c3d, plan 39688e3ad71e01e362b7cdd8faf2edc830f0e8689622234d95ad274c722a3c97, 690 samples, memory 16760320000 bytes, 4 logical processors (2 physical cores), CPU: model name AMD EPYC 9V45 96-Core Processor; storage: device nvme0n1 (mount 259:1 /dev/nvme0n1p1), fileSystem ext4, model MSFT NVMe Accelerator v1.0, rotational 0, size 161061273600 bytes, transport nvme; S1 1073741824 bytes, SL 6442450944 bytes, T 855440301 bytes; started 2026-12-27 10:17:42Z, ended 2026-12-27 11:47:15Z
- CORE-VERIFY-003/RUN-20261227-1332-fb40269-win-x64 (win-x64), execution ac764a86a8f9748fa4bccaea0388d4e6, commit fb40269649212edc30bcbf7e2a59a36213110c3d, plan 987d365b87f127debbf638eb109f9311f6699c20f96fc1d12036ca4e37882d31, 495 samples, memory 17174360064 bytes, 4 logical processors (2 physical cores), CPU: PROCESSOR_IDENTIFIER AMD64 Family 25 Model 17 Stepping 1, AuthenticAMD, ProcessorNameString AMD EPYC 9V74 80-Core Processor; storage: busType NVMe, fileSystem NTFS, friendlyName Microsoft NVMe Direct Disk v2, mediaType SSD, size 236223201280 bytes, volume D:\; S1 1073741824 bytes, SL 6442450944 bytes, T 855440301 bytes; started 2026-12-27 10:15:50Z, ended 2026-12-27 11:29:09Z
