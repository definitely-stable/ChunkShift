# Verified Fixed24 codec choices on three hosted runners

**REPO-COMP-004/EVIDENCE-20270101-002** · 2027-01-01 · Refs #138, #10, #144 · PR #680

[Protocol](../../../tools/repository-codec-screen/PROTOCOL.md) ·
[Hosted workflow](../../../.github/workflows/repository-codec-screen.yml) ·
[Run 53211767270](https://github.com/definitely-stable/ChunkShift/actions/runs/53211767270) ·
[First local result](REPO-COMP-004-EVIDENCE-20270101-001.md)

**DEFER any default change.** All three platforms produced the same encoded payload
digests, physical sizes, fallback choices and read and codec counts in both suites.
The test exercised hardware CRC32C on each runner. The [pre-Pack decision](REPO-COMP-138-DECISION-20261227-001.md)
still requires a separate A2.4d latency comparison and Pack v1 qualification.

## Question and rule

Does the opt-in Fixed24 writer apply its 500 basis point savings rule to unique
chunks, preserve logical bytes and support copying verified encoded frames without
entering a codec? Reject a result on any policy, descriptor, byte, read, activity
or negative-control mismatch. The same [protocol](../../../tools/repository-codec-screen/PROTOCOL.md#acceptance-and-negative-controls)
governs the local and hosted captures. No speed threshold or default change is
authorized by this experiment. One measured observation per cell, no exclusions.

## Hosted captures

The clean pull-request merge `d99d5b9fe46c224610002a3a2018bb09f6038374` used
base `ebd192f7a7c8013be36024b4f607d491d2349047` and head
`9a1a2db43e2489d0294b8487699eeb54930f1659`. Its tree
`eb88c798e367f86077d9ccc931c6c99449439653` matches that head. Each link gives
the full RunId after `REPO-COMP-004/`. Times span capture and independent
decoding, excluding setup, build and upload.

| RunId | Host | CRC32C | UTC start | Seconds | Peak MiB, BLAKE3 / SHA-256 |
|---|---|---|---|---:|---:|
| [RUN-20270101-001-d99d5b9-linux-x64-gh53211767270](data/REPO-COMP-004-20270101-002/linux-x64/results.json.gz) | [Ubuntu 24.04 x64](data/REPO-COMP-004-20270101-002/linux-x64/host.json), EPYC 9V45 | `sse42-x64` | 22:54:21 | 8.203 | 68.50 / 68.45 |
| [RUN-20270101-001-d99d5b9-linux-arm64-gh53211767270](data/REPO-COMP-004-20270101-002/linux-arm64/results.json.gz) | [Ubuntu 24.04 ARM64](data/REPO-COMP-004-20270101-002/linux-arm64/host.json), implementer 0x41, part 0xd49 | `arm64-crc` | 22:55:49 | 11.686 | 87.61 / 88.34 |
| [RUN-20270101-001-d99d5b9-win-x64-gh53211767270](data/REPO-COMP-004-20270101-002/win-x64/results.json.gz) | [Windows Server 2025 x64](data/REPO-COMP-004-20270101-002/win-x64/host.json), EPYC 7763 | `sse42-x64` | 22:50:10 | 17.513 | 53.45 / 53.13 |

SDK 11.0.101, .NET 10.0.16 Release JIT, tiering disabled, two reported processors,
one process per suite. CPython 3.14.10 on Linux x64 and 3.14.11 elsewhere. The
reported peak is the process high-water working set before final serialization,
including one warm-up per worker. No per-cell peak is inferred. Each 21-cell
worker rotated Raw, L1 and L3 by input family, reversing the sequence for the
second suite. Copy and recode order alternated.

## Identical accounting on every host and suite

The three pinned files were ZstdSharp.Port 0.9.1's net9.0 assembly, the complete
Blake3 3.1.0 package and its PNG member. The archive and PNG are correlated.
Four deterministic proxies covered mixed tiles, pages, repeated data and random
bytes. Each input was divided into explicit 4 KiB objects with its actual final
tail and submitted twice. Across seven independent ingests per policy, 426
occurrences collapsed to 199 distinct objects totaling 810,214 raw bytes.
Compression attempted exactly those 199 unique objects for each opt-in policy.
Raw attempted none.

| Policy | Compressed / Raw fallback | Payload B | Complete packs B | Saved vs Raw | Point read B / decoded B | Sequential read B / restored B |
|---|---:|---:|---:|---:|---:|---:|
| Raw | 0 / 0 | 810,214 | 823,330 | 0% | 810,214 / 810,214 | 1,735,116 / 1,735,116 |
| L1 | 127 / 72 | 495,924 | 509,040 | 38.17% | 495,924 / 810,214 | 992,408 / 1,735,116 |
| L3 | 128 / 71 | 490,855 | 503,971 | 38.79% | 490,855 / 810,214 | 982,270 / 1,735,116 |

Complete sizes include 13,116 bytes of metadata, 60 per frame plus 168 per pack.
At this exact mix, physical bytes per GiB of unique content are 1,091,123,896,
674,608,854 and 667,891,126 respectively. The assembly and archive account for
all 5,069 bytes saved by L3 relative to L1. Both policies stored every PNG and
random object Raw, while mixed tiles fell back on eight of 16 objects.

The point pass reads each unique frame once in shuffled order after opening the
index. Assembly ordinal 80 fetched 4,096 / 1,644 / 1,600 bytes for the same
4,096 decoded bytes. The separate index open read 6,048 bytes for that pack.
The sequential pass restores both original copies. Point decoder calls were
0 / 127 / 128, sequential calls 0 / 282 / 284, including decoder setup.
These are seekable-stream counters. HTTP, device I/O and network requests are
outside the experiment.

The [worker](../../../tools/repository-codec-screen/Program.cs) tested the exact
threshold and one basis point above it on every host, suite and level. A 1,940-byte
input produced 19 stored bytes. Saving 1,921 out of 2,000 bytes including the
60-byte row met 9,605 bps exactly. The writer kept Zstd at equality and fell
back to Raw at 9,606 bps in all 12 threshold pairs. The ordinary screen used
500 bps. The writer also exercised a wrong physical digest and a one-byte-short
decoded budget during warm-up. The [independent verifier](../../../tools/repository-codec-screen/screen.py)
checked the inequality on compressed frames and rejected a changed compressed
payload by CRC32C for each mixed-input compressed cell.

All 126 measured cells produced three independently decoded packs each. All
378 PackIds and PackDigests were distinct. The exact-copy stage moved 3,582
frames, 10,781,958 stored bytes across all hosts, suites and policies, with zero
encoder or decoder calls. It preserved frame metadata and payload bytes in the
capture-time verifier. The separate destination verification still decoded and
checked logical identities. Recode produced matching sizes and correct bytes.
Its compressed payload identity is not a contract.

## Diagnostic timings

Milliseconds summed across seven inputs for each host and suite, shown in
Raw / L1 / L3 order. Encode is the separate unique-object pass. Verify reads
the full source. Points exclude opening the index. Copy and recode include
destination finalization and exclude the separately recorded destination check.

| Host | Suite | Encode | Verify | Points | Restore | Copy | Recode |
|---|---|---:|---:|---:|---:|---:|---:|
| linux-x64 | BLAKE3 | 1.80 / 4.51 / 5.25 | 3.38 / 4.24 / 4.13 | 2.74 / 4.46 / 4.97 | 7.33 / 11.10 / 11.72 | 5.10 / 3.10 / 3.21 | 5.71 / 10.04 / 11.03 |
| linux-x64 | SHA-256 | 1.42 / 3.98 / 5.32 | 3.34 / 3.50 / 3.99 | 3.46 / 4.25 / 4.17 | 5.87 / 10.14 / 10.40 | 3.38 / 3.08 / 3.21 | 4.70 / 8.89 / 12.65 |
| linux-arm64 | BLAKE3 | 3.00 / 6.51 / 8.41 | 6.46 / 6.74 / 7.52 | 5.90 / 7.41 / 9.17 | 15.46 / 20.48 / 23.64 | 9.96 / 7.11 / 6.88 | 10.58 / 19.79 / 21.20 |
| linux-arm64 | SHA-256 | 2.58 / 7.12 / 8.66 | 5.21 / 6.63 / 6.53 | 4.84 / 9.25 / 9.04 | 15.63 / 26.45 / 26.34 | 7.79 / 7.07 / 7.12 | 9.86 / 20.92 / 23.81 |
| win-x64 | BLAKE3 | 3.28 / 8.97 / 10.23 | 7.50 / 8.07 / 8.33 | 4.99 / 8.81 / 10.49 | 24.30 / 36.80 / 49.25 | 27.10 / 16.35 / 50.80 | 29.35 / 42.36 / 35.11 |
| win-x64 | SHA-256 | 5.94 / 8.72 / 10.36 | 9.46 / 7.22 / 7.45 | 6.96 / 8.30 / 9.20 | 36.82 / 40.93 / 42.94 | 27.76 / 56.55 / 24.31 | 33.71 / 29.39 / 39.42 |

Process CPU samples on Windows were all multiples of 15.625 ms, with 355 zero
samples out of 420. A zero here cannot establish zero work. The Linux hosts
each had zero such samples. Among the 12 compressed-policy totals, managed
allocation during copy ranged from 848,744 to 858,752 bytes, versus 2,601,120
to 2,642,296 bytes for recode. These cumulative allocations exclude destination
verification. Individual CPU, allocation and elapsed observations are in the
reports. Even in this tiny set Windows BLAKE3 L3 and Windows SHA-256 L1 recorded
a longer copy time than recode. No observations were discarded. One sample per
cell cannot establish speed rankings, percentiles or architectural effects.

## Recheck without hosted artifacts

Run the [standalone comparison](data/REPO-COMP-004-20270101-002/check.py) from a
checkout or keep the data directory together. It needs only standard-library
Python and the six neighboring files.

```sh
data=docs/research/results/data/REPO-COMP-004-20270101-002
python3 -I -S -B "$data/check.py"
```

The three original ZIP digests matched the GitHub artifact receipts. Each retained
gzip file is byte-identical to the member checked against its bundled SHA256SUMS.
Only line endings in Windows `host.json` are stored as LF for Git. The checker
reconstructs CRLF for its original SHA-256. It also checks the exact Linux host
files, three compressed reports, run identities, CRC backends and threshold pairs.

| Platform | Artifact ID | Original ZIP SHA-256 |
|---|---:|---|
| Linux x64 | 18431300260 | `1a765d623d74ecdfd0a009ee181f5d28ed4caba3ed547819bbabac17e3c8a6f4` |
| Linux ARM64 | 18430613419 | `aa1d228a37e192ac137fb4b8c5d893650533219242863a06448a461496ec177e` |
| Windows x64 | 18430597592 | `c0734b08d785c71ce026e8b8640edd4189277cc0918c88213b13068ccd3efb70` |

All nine source pins agree with the measured tree. Their hosted definition
SHA-256 is `1a9fbfd97b401142f8206ba685b9f5876ad0edac887e2dcf12df583f70706014`.
The protocol pin is unchanged from 001. Both Linux hosts recorded identical
hashes for all five managed assemblies. Windows matched both external libraries
and differed on all three project DLLs. Each record retains all five digests.

The 42 ordered cell records match the original local result after retaining
only byte counts in output descriptors and only reads and codec calls in stage
measurements. All remaining cell fields, including unique-content and encoded
source-payload SHA-256, participate in the comparison. The checker hashes these
two ordered arrays using compact JSON with sorted keys. The reference digest is
`750d93d97099bd3ee628d45a0fc23de944cc88f87910ca5d9614cc59aa5103de`.
The [original offline check](../../../tools/repository-codec-screen/README.md)
also passed on all three saved pairs. Only the original capture verified the
private pack and restored bytes. Replay checks the retained reports.

## Consequences for #138 and #144

Keep Raw as the current writer default. Keep L3 as the recommended compressed
policy and L1 as the fast option when compression is enabled. Keep the hardware
CRC32C choice explicit. The checksum guards stored bytes and the logical hash
remains mandatory after decoding. The tested mechanism supports independent
Fixed24 frames and verified copy-through. Grouping and explicit dictionaries
remain deferred and implicit pack-local dictionaries remain rejected.

The [A2.4d experiment](REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md)
uses a different format, representative CDC corpora and repeated runs. Its
[main comparison](../../../tools/repository-compression-lab/CompressionA24d.cs)
passes zero minimum savings. Its separate [guard sweep](../../../tools/repository-compression-lab/A24dPackFormat.cs)
uses payload length alone. At 500 bps, a 4,096-byte object needs 205 bytes saved
in that sweep and 208 bytes with the [Fixed24 rule](../../../src/ChunkShift.Repository/Packs/PackEncoder.cs).
The required hosted `Z1-L3` versus `C0H` latency comparison remains a separate
decision. This screen establishes neither that comparison nor a wire freeze,
a package or public API decision, portable acceleration equivalence, NativeAOT
coverage, typical CDC behavior or performance at repository scale.
