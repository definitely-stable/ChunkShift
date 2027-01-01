# REPO-PACK-001 · Rebuild of small objects

**REPO-PACK-001/EVIDENCE-20261230-003** · Refs #144 · EVIDENCE_READY

**DEFER platform and freeze decisions.** Keep the local candidate change.
The earlier [full runs](REPO-PACK-001-EVIDENCE-20261230-002.md) diagnosed
two costs, a read per frame and sorting all locations. This short follow-up
tests whether batching adjacent frames and sorting only pack descriptors
remove the dense slowdown. Fixed24, the writer, hash suites and the
isolated read path's exact interval are unchanged.

## Measurements

The [decision rule and protocol](data/REPO-PACK-001-20261230-003/protocol.md)
preceded these samples. Each row gives the median of four warm rebuilds
and the wall time range. Two serial process blocks ran in opposite order.
Each cell had one warmup and two timed passes per block. No outliers
were removed. Development pilots, fixture setup, validation and the
separate trace are excluded. Both methods rebuild from filenames alone.
P0 retains input order. The v1 result is ordered by PackId then ordinal.

| Input | Implementation | Wall ms [min, max] | CPU ms | Allocated MiB |
|---|---|---:|---:|---:|
| Dense BLAKE3 | P0 | 307.55 [217.05, 348.06] | 308.64 | 62.49 |
| Dense BLAKE3 | v1 before | 1,009.92 [878.61, 1,385.72] | 1,780.86 | 68.80 |
| Dense BLAKE3 | v1 after | 184.23 [164.09, 275.02] | 190.97 | 25.89 |
| Dense SHA-256 | P0 | 451.97 [281.38, 516.61] | 468.43 | 66.93 |
| Dense SHA-256 | v1 before | 1,129.04 [781.30, 1,692.13] | 2,049.20 | 73.31 |
| Dense SHA-256 | v1 after | 231.84 [200.89, 265.68] | 238.15 | 30.39 |
| FastCDC BLAKE3 L3 | v1 before | 3.87 [3.18, 10.72] | 4.80 | 0.28 |
| FastCDC BLAKE3 L3 | v1 after | 2.20 [1.70, 3.88] | 2.35 | 0.27 |

For dense, ratios of the old and new v1 wall medians were 5.48 and 4.87.
Every paired dense time improved over the previous v1. The new medians
were below P0 in both suites. The BLAKE3 range overlaps P0. The sample
is small, the machine shared and the two changes were timed together.
Process CPU includes all threads. The allocation counter is cumulative.
Peak RSS and cold-device latency were not measured.

The [separate trace](data/REPO-PACK-001-20261230-003/reads.log) on the
two BLAKE3 v1 files returned 4,456,852 bytes in 15 positional calls.
Nine covered payload, six covered metadata, and there were 26 file
status calls. Run 007 on the prior implementation reported 65,543 reads
and 131,082 status calls on equivalent geometry. The trace is an I/O
count only. No timing comparison uses run 007.

## Correctness and trade-offs

The measured DLL passed all 95 Pack v1 tests. They cover short reads,
zero lengths, an oversized frame between batches, a three-byte ceiling,
a length change, a bad middle CRC and a wrong key despite correct CRC.
A separate Python projection of the exact fixture headers, file digests,
directories and lookup tables matched both ordered v1 rebuild results
for every pass, including all 65,537 physical locations per dense suite.
The control contained 16 zstd frames and one Raw frame.

One stored buffer fits the largest frame or a batch of at most 64 KiB,
whichever is larger, capped by validated payload size and MaxStoredBytes.
Each frame still has independent CRC and logical validation. The grouped
frame arrays and returned array overlap during result assembly. Each has
L entries in total. Ordering work is O(P log P + L) for P packs and L
locations. See [accounting](../../architecture/PACK-V1-CANDIDATE.md#71-accounting-and-complexity).

## Execution record

All IDs below have prefix `REPO-PACK-001/`. Release, Linux x64, Debian
13, AMD EPYC 9V74, four-CPU quota, 32 GiB, overlayfs, SDK 10.0.204,
.NET 10.0.8 JIT, tiering off, Blake3 3.1.0, ZstdSharp.Port 0.9.1.
Both Repository assemblies came from clean revisions. Only the Repository
DLL varies between probe directories.

| RunId | Start UTC on 2026-12-30 | Revision |
|---|---|---|
| RUN-20261230-008-7914cc8-linux-x64 | 16:17:42 | `7914cc8f095a17fd8b028f3e4ff95632ea953bf6` |
| RUN-20261230-009-9e0d48b-linux-x64 | 16:17:47 | `9e0d48b044f40971fc98953c03d12beb351fd665` |

The untimed trace at the end of 009 used strace 6.13. Full comparison
including tracing completed at 16:18:14 UTC. [Definition](data/REPO-PACK-001-20261230-003/definition.sha256)
SHA-256 `bb11cae75c6a9382b73b815c69dd48735c1c0a00cec69c994cf2b37e78dec74b`.
[Input files and binaries](data/REPO-PACK-001-20261230-003/inputs.sha256)
are identified by digest. Dense payload is the
[locked sequence](../../../tools/repository-pack-v1-bench/corpus-lock.json)
of 524,296 bytes. The one-byte-final CDC input was 3,960,846 bytes,
SHA-256 `f93910983c135d30262f49299ac1fad17db45eb2828c0b91178464be29fdd24c`.

[Raw rows](data/REPO-PACK-001-20261230-003/results.tsv) are whitespace
separated, in order of execution. Fields are block, process start,
assembly, fixture, pass (0 warmup), ticks, frequency, CPU in 100 ns units,
allocated bytes, count and result digest. Run `python3.14 -B summarize.py`
in [the data directory](data/REPO-PACK-001-20261230-003/) to check rows
and reproduce the summary. See [replay instructions](data/REPO-PACK-001-20261230-003/README.md).

**Next steps.** Check many packs and representative CDC workloads on
target storage, including peak live memory. Repeat the wider JIT and
NativeAOT campaign on Windows x64, Linux x64 and Linux ARM64 before a
freeze decision. The earlier full qualification only applies to its
recorded revision. No change to production defaults is inferred.
