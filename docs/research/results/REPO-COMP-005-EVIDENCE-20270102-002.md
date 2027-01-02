# A2.4d holdout read ratios on three hosted runners

**REPO-COMP-005/EVIDENCE-20270102-002** · 2027-01-02 · Refs #138, #144, #10 · PR #683

[Protocol](../../../tools/repository-a24d-pair/PROTOCOL.md) ·
[Hosted run 53216941835](https://github.com/definitely-stable/ChunkShift/actions/runs/53216941835) ·
[Local control](REPO-COMP-005-EVIDENCE-20270101-001.md) ·
[Original A2.4d](REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md) ·
[Decision gates](REPO-COMP-138-DECISION-20261227-001.md#5-remaining-open-gates-before-production-default-promotion)

**DEFER any default change.** The hosted read comparison requested in #138
now covers both suites and all four original synthetic holdouts on all three
target platforms. Whenever the holdout actually used compressed frames,
`Z1-L3` incurred higher random p95 latency (**1.634–3.603×** C0H) and lower
sequential throughput (**0.361–0.669×** C0H). Every one of the 90 measured
block pairs in those 18 comparisons showed both directions. The same
three holdouts saved 22.149–93.070% of physical bytes. Whether the storage
savings justify the extra read cost depends on the workload.

This completes the focused historical measurement. It does not establish a
production speed threshold, repeat the full matrix, or freeze the #144 format.

## Question and rule

How does the original independent per-chunk zstd level 3 reader compare with
the original hardware-verified raw reader under the same ordered queries?
The preregistered rule requires all samples and negative controls, matching
logical identities, byte ledgers, ordering and per-host hardware CRC32C,
complete image audits, consistent deterministic outputs and a two-minute
budget per trial. Reject incomplete evidence. No speed threshold. Include
slower outcomes, with no excluded observations or retries.

## Source and artifacts

The first attempt of the [workflow](../../../.github/workflows/repository-a24d-pair.yml)
measured clean PR merge `ea4fb115c5d1ecddc0c254d76d82970434cee219`.
Its parents were base `cb61e88ca8632156a1073993ba5f25c437912044` and
head `e4501255db5e7e36335bf28af4dc649a4ac41837`. The tested tree
`ff8358eaffd245be74f0d2d2793d96dc0c982108` equals the head tree.
The historical source is `73dae5419327e337089e3d747ecf3c2faa52cad5`
(#626), including Core, P0, CSCLAB03, Blake3 3.1.0 and ZstdSharp.Port 0.9.1.
Restaging those sources reproduced the input and generated-driver digests.
Protocol, staging, capture and replay bytes gave definition SHA-256
`316499b2ea7f4f371d6dc5eb7781fc2898f420a53b1c59fc130b5cfd421cf039`,
the same as the local control.

| Original RunId and retained capture | UTC start | Artifact ID | Worker / trial s |
| --- | --- | ---: | ---: |
| [REPO-COMP-005/RUN-20270102-101-ea4fb11-linux-x64](data/REPO-COMP-005-20270102-002/linux-x64.json.gz) | Jan 2 00:00:27 | 18433167958 | 15.19 / 25.33 |
| [REPO-COMP-005/RUN-20270102-101-ea4fb11-linux-arm64](data/REPO-COMP-005-20270102-002/linux-arm64.json.gz) | Jan 2 00:00:57 | 18432579691 | 15.70 / 26.27 |
| [REPO-COMP-005/RUN-20270101-101-ea4fb11-win-x64](data/REPO-COMP-005-20270102-002/win-x64.json.gz) | Jan 1 23:52:11 | 18433171912 | 22.94 / 39.90 |

Trial time includes the .NET worker, independent Python audit and cleanup.
Setup and compilation are separate. The original RunIds span UTC midnight.
Each of the three exact gzip members embeds its own host metadata. The
[artifact receipts](data/REPO-COMP-005-20270102-002/receipts.json) retain
ZIP sizes and SHA-256 values matched against the workflow artifact records,
member digests, commit identities and source pins. Every ZIP contained only
`host.json` and `results.json.gz`. Re-serializing the embedded host object
reproduced the exact original host bytes, including CRLF on Windows.

All runners used .NET 10.0.16 Release JIT with SDK 11.0.101 and one processor
exposed to the worker. Both readers used the indicated hardware CRC32C.
The P0 writer retained portable CRC, so encode cost is asymmetric.

| Platform | Reported CPU and OS | CRC32C | CPython / libzstd |
| --- | --- | --- | --- |
| Linux x64 | Intel Xeon 6973P-C, Ubuntu 24.04.5 | `sse42-x64` | 3.14.10 / 1.5.5 |
| Linux ARM64 | ARM implementer 0x41, part 0xd84, Ubuntu 24.04.5 | `arm64-crc` | 3.14.11 / 1.5.5 |
| Windows x64 | AuthenticAMD family 25, model 1, Windows Server 2025 build 26100 | `sse42-x64` | 3.14.11 / 1.6.0 |

The two Linux worker assembly hashes matched. The Windows assembly hash
differed. All three are recorded individually. The protocol checks the
source definition and deterministic outputs across hosts.

## Logical identity and storage

All 48 measured cells passed, covering 144 builds and 288 complete read
observations including 48 warmups. Each suite scanned six 4 MiB versions
per family with the shipping CDC profile. Versions 4–6 yielded 470 unique
chunks and 37,477,358 bytes per suite after excluding keys from versions 1–3.
The matrix kept a zstd payload only when strictly smaller. This historical
0 bps rule is distinct from the separate 500 bps sweep and the production
Fixed24 net savings calculation.

| Holdout | Raw B | Z1-L3 payload B | Raw groups | Physical savings | Random / sequential fetch ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| code-text | 12,582,912 | 856,963 | 0/156 | 93.070% | 0.0683 / 0.0681 |
| managed-binary | 12,582,912 | 6,207,583 | 0/177 | 50.572% | 0.4918 / 0.4933 |
| game-asset-mixed | 6,892,642 | 5,362,561 | 27/71 | 22.149% | 0.7675 / 0.7780 |
| incompressible-ctrl | 5,418,892 | 5,418,892 | 66/66 | −0.040% | 1.0000 / 1.0000 |

Ratios count payload bytes fetched per logical byte. Every random and
sequential decode amplification was 1.0. Actual size savings include CSCLAB03
metadata of `200 + 100N` versus P0 `168 + 68N`. The 2,144-byte difference
on the all-raw control comes entirely from metadata. The historical
`packv1_equiv` column models P0 metadata and cannot predict Fixed24 size.

Independent Python decoders checked 24 P0 and 24 CSCLAB03 images at capture.
Each host rejected corruption of a P0 payload and a resealed CSCLAB03 payload.
The ordered keys, lengths, logical and seeded output digests, payload digests,
fallback and CSCLAB03 file hashes matched the corresponding suite and corpus
in 001. P0 file hashes vary with random PackIds. Both C# readers checked
ChunkIds. Python independently hashed SHA-256 keys and checked BLAKE3 key
agreement between formats, CRC32C and full logical SHA-256. It did not compute
BLAKE3 independently.

## Read results

One warmup, then five measured blocks with 256 seeded uncached queries and
a full sequential restore each. Random cells show median block p50 / median
block p95 in µs, followed by the block p95 range. Ratios divide unrounded
five-block medians of Z1-L3 by C0H. Lower latency ratios and higher throughput
ratios favor Z1-L3. Random timing excludes aggregation of the output SHA-256,
which is included in sequential time.

| Platform | Suite | Holdout | C0H random µs | Z1-L3 random µs | p95 ratio | Sequential MiB/s C0H / Z1-L3 | Rate ratio |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| linux-x64 | blake3 | code-text | 61.8 / 118.4 (104.9–163.2) | 151.1 / 306.3 (256.2–313.0) | 2.586 | 606.6 / 357.2 | 0.589 |
| linux-x64 | blake3 | managed-binary | 53.7 / 98.1 (94.6–112.3) | 176.9 / 349.6 (339.4–362.7) | 3.562 | 746.8 / 314.0 | 0.420 |
| linux-x64 | blake3 | game-asset-mixed | 51.6 / 98.6 (93.7–129.9) | 165.6 / 342.9 (342.3–347.9) | 3.480 | 877.2 / 454.6 | 0.518 |
| linux-x64 | blake3 | incompressible-ctrl | 60.6 / 90.4 (80.2–96.9) | 44.2 / 72.5 (67.7–76.6) | 0.802 | 755.5 / 884.5 | 1.171 |
| linux-x64 | sha256 | code-text | 75.1 / 162.7 (156.6–189.1) | 163.0 / 345.6 (336.3–379.2) | 2.124 | 587.9 / 353.5 | 0.601 |
| linux-x64 | sha256 | managed-binary | 72.0 / 164.0 (143.8–171.5) | 197.6 / 435.1 (410.0–451.6) | 2.653 | 612.7 / 275.7 | 0.450 |
| linux-x64 | sha256 | game-asset-mixed | 82.9 / 179.1 (166.8–195.7) | 183.6 / 409.5 (406.6–411.7) | 2.286 | 650.1 / 388.6 | 0.598 |
| linux-x64 | sha256 | incompressible-ctrl | 87.6 / 145.5 (134.6–152.9) | 73.1 / 128.7 (127.5–130.1) | 0.884 | 589.6 / 657.2 | 1.115 |
| linux-arm64 | blake3 | code-text | 84.8 / 192.3 (190.3–227.2) | 173.8 / 372.0 (370.0–386.8) | 1.934 | 552.9 / 337.1 | 0.610 |
| linux-arm64 | blake3 | managed-binary | 80.4 / 176.3 (172.5–180.8) | 246.4 / 503.2 (501.7–520.3) | 2.854 | 554.4 / 238.3 | 0.430 |
| linux-arm64 | blake3 | game-asset-mixed | 99.0 / 196.7 (193.1–225.3) | 216.3 / 479.1 (477.2–480.0) | 2.436 | 593.5 / 351.4 | 0.592 |
| linux-arm64 | blake3 | incompressible-ctrl | 91.0 / 156.9 (151.9–161.6) | 87.3 / 149.9 (146.9–150.8) | 0.955 | 560.1 / 589.5 | 1.052 |
| linux-arm64 | sha256 | code-text | 50.5 / 123.4 (121.0–125.3) | 133.4 / 284.7 (281.5–319.2) | 2.307 | 776.1 / 423.6 | 0.546 |
| linux-arm64 | sha256 | managed-binary | 50.8 / 116.0 (113.9–119.1) | 207.4 / 417.8 (415.6–424.8) | 3.603 | 771.1 / 278.4 | 0.361 |
| linux-arm64 | sha256 | game-asset-mixed | 61.5 / 135.5 (132.2–159.4) | 194.1 / 433.3 (412.5–442.2) | 3.197 | 784.7 / 401.5 | 0.512 |
| linux-arm64 | sha256 | incompressible-ctrl | 57.0 / 101.3 (99.3–111.3) | 51.7 / 94.5 (92.6–97.0) | 0.932 | 736.6 / 810.1 | 1.100 |
| win-x64 | blake3 | code-text | 127.1 / 232.5 (226.6–244.0) | 234.5 / 459.7 (445.7–647.4) | 1.977 | 392.2 / 256.4 | 0.654 |
| win-x64 | blake3 | managed-binary | 124.5 / 224.6 (203.4–233.8) | 339.4 / 633.4 (595.8–681.8) | 2.820 | 348.7 / 172.9 | 0.496 |
| win-x64 | blake3 | game-asset-mixed | 152.2 / 284.2 (247.9–305.4) | 263.6 / 577.9 (568.6–610.9) | 2.033 | 419.9 / 281.1 | 0.669 |
| win-x64 | blake3 | incompressible-ctrl | 155.4 / 249.8 (236.7–265.1) | 84.4 / 149.6 (140.0–152.1) | 0.599 | 371.9 / 500.2 | 1.345 |
| win-x64 | sha256 | code-text | 137.1 / 443.9 (280.6–623.5) | 279.7 / 725.3 (478.7–1063.7) | 1.634 | 314.1 / 172.5 | 0.549 |
| win-x64 | sha256 | managed-binary | 126.3 / 239.7 (223.7–256.2) | 326.5 / 634.6 (623.7–694.6) | 2.647 | 389.4 / 181.5 | 0.466 |
| win-x64 | sha256 | game-asset-mixed | 153.7 / 293.4 (282.8–334.6) | 298.8 / 633.5 (606.6–646.8) | 2.159 | 405.5 / 270.7 | 0.668 |
| win-x64 | sha256 | incompressible-ctrl | 109.4 / 215.9 (188.6–260.2) | 77.2 / 148.7 (145.8–193.0) | 0.689 | 471.4 / 522.0 | 1.107 |

On ARM64, managed-binary SHA-256 had a **higher ratio** than BLAKE3
(3.603 vs 2.854), even though its absolute Z1-L3 p95 was **lower**
(417.8 vs 503.2 µs). The SHA-256 C0H baseline was 116.0 µs versus
176.3 µs. Linux x64 showed the opposite ratio ordering (2.653 vs 3.562).
This is a reason to keep suites separate. CPU models, OS, process history
and query distributions also vary, precluding a causal architecture claim.

The original Windows workstation reported BLAKE3 code-text p95 of 0.82×
C0H. The hosted Windows result was 1.977×, and both Linux results also
exceeded 1×. The earlier speed advantage did not reproduce here. Retaining
the underlying methods while reducing the matrix changes JIT and GC history.
The original [full matrix](REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md)
and this comparison address different execution contexts.

### Order and dispersion

The worker ran BLAKE3 then SHA-256 and the holdouts in table order. It
built each C0H three times then each Z1-L3 three times. The warmup ran
Z1-L3 first. Blocks 0, 2 and 4 started with C0H and blocks 1 and 3 started
with Z1-L3. Order was paired and alternating, with three versus two
positions. For a descriptive sensitivity check, count directions in matched
blocks instead of treating five blocks on one host as independent runs.

| Holdout type | First reader | Pairs | Z1-L3 p95 higher | Z1-L3 throughput lower |
| --- | --- | ---: | ---: | ---: |
| Some compressed frames | C0H | 54 | 54 | 54 |
| Some compressed frames | Z1-L3 | 36 | 36 | 36 |
| All raw | C0H | 18 | 0 | 2 |
| All raw | Z1-L3 | 12 | 0 | 1 |

Restricting each comparison to C0H-first or Z1-L3-first blocks preserved
both directions for all 18 comparisons with compressed frames. Across
these comparisons, the two order-specific p95 ratio ranges were
1.634–3.640 and 1.894–3.594, respectively. All-raw controls had full
five-block medians of 0.599–0.955× p95 and 1.052–1.345× throughput.
They invoked no decoder. Different P0 and CSCLAB03 read paths can affect
the baseline, so this control cannot demonstrate a benefit from decompression.

### Resource and profiling limits

| Platform | Verify wall ms | Sequential CPU ms | Median process peak B |
| --- | ---: | ---: | ---: |
| Linux x64 | 6.028–40.098 | 5.85–44.15 | 298,520,576–342,540,288 |
| Linux ARM64 | 6.521–47.678 | 6.39–50.43 | 283,136,000 |
| Windows x64 | 9.598–65.606 | 15.62–78.12 | 204,488,704 |

These are ranges of cell medians. Median allocation was 18,669,936–24,501,656 B
per random block and 5,440,256–12,711,056 B per sequential pass. Z1-L3
payload scratch ranged from 160,209 to 438,082 B. The process peak includes
fixture materialization and earlier cells. It cannot establish a production
memory bound. CPU clocks on Windows have coarse resolution. The 12 separate
code-text and managed-binary profiles attributed 57.89–78.22% of instrumented
stage time to decode and 0.20–7.17% to CRC32C. These shares are outside the
p95 samples. This comparison has no portable-CRC read control.

## Verification and next decision

Run from the repository root with Python 3.14. Both commands operate offline.

```sh
data=docs/research/results/data/REPO-COMP-005-20270102-002
python3.14 -I -S -B "$data/verify.py"
python3.14 -I -S -B tools/repository-a24d-pair/check.py "$data"/linux-x64.json.gz "$data"/linux-arm64.json.gz "$data"/win-x64.json.gz
```

The [independent replay](data/REPO-COMP-005-20270102-002/verify.py) checks
receipt and member digests, RunIds, host metadata, build and block order,
seeded byte counts, storage geometry and read ratios. Its local semantic
fingerprint uses the [001 capture](data/REPO-COMP-005-20270101-001/linux-x64.json.gz),
removing only the random C0H file hash from each ordered audit row. The
original replay also checks sample summaries and counters. Temporary packs
and individual per-query latencies were never archived. Replays can check
the stored block percentiles and their aggregation. Independent decoding
of new images requires a [fresh capture](../../../tools/repository-a24d-pair/README.md).

The #138 hosted comparison establishes the read cost under these warm-cache
queries. Choose future policies using production Fixed24 storage, CPU,
transfer and restore budgets. The focused run excludes network delay,
cold disks, real binary cross-checks, other levels, dictionary trials, guard
sweeps and repacking. Those remain separate evidence.
No production encoding policy, acceleration default, identity or wire change
follows from these measurements. The #144 freeze decision stays separate.
