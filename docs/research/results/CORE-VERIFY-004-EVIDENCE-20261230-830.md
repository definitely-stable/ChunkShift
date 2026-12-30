# CORE-VERIFY-004 — hosted sequential-only integrity verification (series 830/840)

| Field | Value |
| --- | --- |
| EvidenceId | `CORE-VERIFY-004/EVIDENCE-20261230-830` |
| Decision | DEFER sequential integrity verification for 0.1.2 transfer; retain original 0.1.1 verification surface |
| Issues and PRs | #186, #152, #631, #633 and #634 |
| Date | 2026-12-30 |

## Hypothesis and frozen decision rule

Evaluate the sequential-only `VerifyContentIntegrityAsync` reduction
(positional worker branch removed, both `VerifyContentIntegrityAsync`
and `ContentBoundariesVerified` preserved) against strict `VerifyAsync`
and a `FileStream` subclass (`wrapped`) inside the reduced package
composition (`Blake3` 3.0.2, `ZstdSharp.Port` 0.8.8, scalar scanner,
original 64 KiB reads, Writer A, unchanged return policy, and
pending-file cleanup).

The [pre-registered protocol](../../benchmarks/CORE012-SEQUENTIAL-VERIFY.md)
requires, across all three GitHub-hosted platforms and both TFMs (`n=30`
alternating blocks per cell):

* **Primary:** `strict/direct` BLAKE3 `file256` median throughput ≥ `1.05`
  with 95% CI lower bound > `1.00` on every host and TFM.
* **Protected:** all 4 cases (`file256`, `eight` × `blake`, `sha`) for
  `strict/direct`, `strict/wrapped`, **and** `wrapped/direct` — upper
  bound ≤ `1.05` on **both** wall and CPU costs.
* Keep the `wrapped/direct` parity control even though neither arm can
  use positional workers. Missing evidence, excess cost, or an
  inconclusive guard defers transfer and retains the original 0.1.1
  verification surface.

## Compared lanes and sealed archive

Source commit `adc62778b9b23ad865ef7c91c057a6a35a022d5b`, workflow wrapper
`5e467d95a2c0f4d8e4e6e8f3c6a3b0f5b5d8b8c5`, GitHub Actions run
[52772927022](https://github.com/definitely-stable/ChunkShift/actions/runs/52772927022).
Each host ran `360` fresh processes per TFM (`2,160` total):

| NNN (.NET 10 / .NET 8) | RID | Processes |
| --- | --- | ---: |
| 830 / 840 | linux-x64 | 360 / 360 |
| 830 / 840 | linux-arm64 | 360 / 360 |
| 830 / 840 | win-x64 | 360 / 360 |

* [Sealed archive](core012/verify-seq-hosted.zip) SHA-256:
  `e864326a7226cff368de3e08e1de7b4973a4a4ac169c187081314f6bd177692c`.
* [Host ledger](core012/verify-seq-hosted.json) records job IDs,
  artifact IDs/digests, run IDs, and staged contract summaries.

Replay verification:

```bash
python3.14 -B benchmarks/core012/evidence.py docs/research/results/core012/verify-seq-hosted.zip --repeat
```

## Contract checks

All four jobs (`qualify` × 3 RIDs + `compare`) succeeded:

* 36-case pilots matched on all three hosts and both TFMs.
* Staged Patching tests: `1,635` passed per host.
* Independent differential checks per host: `14,755` CSM cases,
  `8,419` CSP cases, and `50,000` zstd frames (`0` mismatches).
* Cross-version `compare` diff matched across all three hosts and Linux
  x64/ARM64 `large.txt` (`4,294,967,296` bytes, `MemoryMax=128M`,
  `MemorySwapMax=0`, `manifest-id=187f449fd0d314f77ee954911dde0977b8977acbd589eb5682331f986dc0d525`).
* P6 delayed buffered-close check on both Linux hosts: `56/56` leaks on
  0.1.1; `0/56` on the candidate.

## Results

### Primary and `strict/*` guards — 48 / 48 PASS

All 6 primary cells (`file256 blake strict/direct`) passed strongly, and
all 24 `strict/direct` and 24 `strict/wrapped` rows passed both wall and
CPU guards with large margin:

| TFM | RID | Case | Suite | `strict/direct` speed [95% CI] | Wall [95% CI] | CPU [95% CI] |
| --- | --- | --- | --- | ---: | ---: | ---: |
| net10.0 | linux-arm64 | file256 | blake | 1.388 [1.387, 1.407] | 0.720 [0.711, 0.721] | 0.551 [0.547, 0.557] |
| net8.0 | linux-arm64 | file256 | blake | 1.108 [1.101, 1.115] | 0.902 [0.897, 0.908] | 0.661 [0.657, 0.663] |
| net10.0 | linux-x64 | file256 | blake | 2.282 [2.269, 2.321] | 0.438 [0.431, 0.441] | 0.245 [0.241, 0.249] |
| net8.0 | linux-x64 | file256 | blake | 2.604 [2.546, 2.629] | 0.384 [0.380, 0.393] | 0.228 [0.224, 0.233] |
| net10.0 | win-x64 | file256 | blake | 2.113 [2.047, 2.174] | 0.473 [0.460, 0.489] | 0.343 [0.329, 0.371] |
| net8.0 | win-x64 | file256 | blake | 2.341 [2.207, 2.440] | 0.427 [0.410, 0.453] | 0.317 [0.310, 0.341] |
| net10.0 | linux-arm64 | file256 | sha | 1.758 [1.739, 1.793] | 0.569 [0.558, 0.575] | 0.398 [0.387, 0.413] |
| net8.0 | linux-arm64 | file256 | sha | 1.855 [1.804, 1.874] | 0.539 [0.534, 0.554] | 0.316 [0.305, 0.325] |
| net10.0 | linux-x64 | file256 | sha | 1.670 [1.665, 1.677] | 0.599 [0.596, 0.601] | 0.423 [0.417, 0.429] |
| net8.0 | linux-x64 | file256 | sha | 1.785 [1.777, 1.804] | 0.560 [0.554, 0.563] | 0.374 [0.367, 0.381] |
| net10.0 | win-x64 | file256 | sha | 1.626 [1.619, 1.633] | 0.615 [0.612, 0.618] | 0.557 [0.542, 0.581] |
| net8.0 | win-x64 | file256 | sha | 1.665 [1.633, 1.692] | 0.600 [0.591, 0.612] | 0.547 [0.527, 0.588] |
| net10.0 | linux-arm64 | eight | blake | 1.592 [1.497, 1.635] | 0.628 [0.612, 0.668] | 0.635 [0.621, 0.647] |
| net8.0 | linux-arm64 | eight | blake | 1.076 [1.066, 1.107] | 0.930 [0.903, 0.938] | 0.895 [0.887, 0.906] |
| net10.0 | linux-x64 | eight | blake | 2.169 [2.085, 2.216] | 0.461 [0.451, 0.480] | 0.456 [0.436, 0.463] |
| net8.0 | linux-x64 | eight | blake | 2.332 [2.269, 2.401] | 0.429 [0.416, 0.441] | 0.413 [0.400, 0.424] |
| net10.0 | win-x64 | eight | blake | 2.235 [2.100, 2.349] | 0.447 [0.426, 0.476] | 0.444 [0.432, 0.506] |
| net8.0 | win-x64 | eight | blake | 2.434 [2.296, 2.592] | 0.411 [0.386, 0.436] | 0.419 [0.400, 0.434] |
| net10.0 | linux-arm64 | eight | sha | 1.955 [1.898, 1.993] | 0.512 [0.502, 0.527] | 0.523 [0.515, 0.530] |
| net8.0 | linux-arm64 | eight | sha | 1.930 [1.870, 2.023] | 0.518 [0.495, 0.535] | 0.516 [0.493, 0.532] |
| net10.0 | linux-x64 | eight | sha | 1.582 [1.552, 1.617] | 0.632 [0.618, 0.644] | 0.628 [0.625, 0.632] |
| net8.0 | linux-x64 | eight | sha | 1.652 [1.637, 1.689] | 0.605 [0.592, 0.611] | 0.600 [0.598, 0.601] |
| net10.0 | win-x64 | eight | sha | 1.779 [1.738, 1.855] | 0.562 [0.539, 0.575] | 0.555 [0.549, 0.591] |
| net8.0 | win-x64 | eight | sha | 1.876 [1.814, 1.957] | 0.533 [0.511, 0.551] | 0.531 [0.520, 0.551] |

All 24 `strict/wrapped` rows likewise passed (see `verify-seq-hosted.zip`).

### `wrapped/direct` parity control — 19 / 24 PASS, 5 / 24 FAIL

Five `wrapped/direct` rows exceeded the frozen `1.05` upper cost bound:

| TFM | RID | Case | Suite | Wall [95% CI] | CPU [95% CI] | Failure |
| --- | --- | --- | --- | ---: | ---: | --- |
| net8.0 | linux-x64 | eight | blake | 1.008 [0.975, 1.052] | 1.000 [0.983, 1.034] | Wall hi 1.0516 |
| net10.0 | win-x64 | eight | blake | 1.013 [0.933, 1.061] | 1.062 [1.000, 1.092] | Wall hi 1.0612, CPU hi 1.0922 |
| net8.0 | win-x64 | file256 | blake | 1.000 [0.975, 1.070] | 1.036 [1.000, 1.080] | Wall hi 1.0698, CPU hi 1.0801 |
| net10.0 | win-x64 | file256 | sha | 0.999 [0.998, 1.006] | **1.083 [1.041, 1.106]** | CPU hi 1.1060 |
| net8.0 | win-x64 | file256 | sha | 0.995 [0.989, 1.010] | **1.061 [1.045, 1.089]** | CPU hi 1.0889 |

Diagnostic inspection of `samples.jsonl` on `win-x64 file256 sha` (`n=30`
paired blocks):

* **net10.0:** median wall difference `direct - wrapped = -0.26 ms`
  (`0.3280 s` vs `0.3277 s`), allocation `-103,536 B` (`direct` avoids
  the wrapper), yet `direct` used `+1` to `+2` more Windows `15.625 ms`
  CPU ticks (`21/30` blocks positive; CPU median `0.3906 s` vs `0.3594 s`).
* **net8.0:** median wall difference `-1.76 ms` (`0.3356 s` vs `0.3359 s`),
  allocation `-103,176 B`, yet `23/30` blocks positive (`+1` to `+2` CPU
  ticks; median `0.3750 s` vs `0.3594 s`).

This indicates a genuine Windows `FileStream` vs subclass async/CPU
accounting difference rather than purely random jitter, so the frozen
parity control caught an observable runtime asymmetry.

## Decision

* **DEFER** sequential-only `VerifyContentIntegrityAsync` for 0.1.2
  transfer under the frozen `CORE012-SEQUENTIAL-VERIFY.md` rule
  (`67/72` guards pass; `5/24` `wrapped/direct` parity rows exceed `1.05`).
* Retain the original 0.1.1 verification surface in the 0.1.2 transfer
  set. Do not relax thresholds post hoc.
* Note for future work (0.1.3): the sequential API achieved `1.108–2.604×`
  speedup and `0.228–0.661×` CPU vs strict `VerifyAsync` on every hosted
  platform and runtime. Investigating the Windows concrete `FileStream`
  vs subclass CPU difference (and re-registering an updated parity
  definition before sampling) is a strong follow-up.
