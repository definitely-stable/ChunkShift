# Verified local range IO on .NET 10

**REPO-REMOTE-001/EVIDENCE-20270101-001** · 2027-01-01 · DEFER production selection

Refs [#148 E1](https://github.com/definitely-stable/ChunkShift/issues/148) ·
[frozen protocol](../../../tools/repository-local-ranges/README.md) ·
[manifest](data/REPO-REMOTE-001-20270101-001/manifest.json) ·
[all 50 lanes](data/REPO-REMOTE-001-20270101-001/matrix.tsv).

## Question and decision rule

Do scatter reads reduce calls at identical verified physical coverage? Can gather writes
avoid an explicit reorder copy without extra data calls? Do independent offset writes change
that trade-off? Reject any mismatched output, range union, frame verdict or byte count.
The protocol requires reproducible tails and medians on representative Windows and Linux storage,
native call counts, equal resource budgets and recovery checks before changing a default.
This calibration can establish call patterns and correctness on Linux.

## Retained runs

Clean commit `cb3b59a5568790e686b817728cef3adf84880855`, based on `48e8cb5`.
Definition SHA-256 `8389eaf91d68eb80ee864e792e9d2ad397cdebedc85446e2fb1c0b00f81b84fb`.
SDK 11.0.101, .NET 10.0.16 Release JIT with tiering disabled, AMD EPYC 9V74, Debian 13
x64, Linux 6.18.64, shared overlayfs. Each worker used one logical CPU pinned to CPU 4.
The manifest records UTC timestamps, binaries, corpus hashes and per-run evidence.

| RunId within REPO-REMOTE-001 | Command | Scope |
|---|---|---|
| [RUN-20270101-001-cb3b59a-linux-x64](data/REPO-REMOTE-001-20270101-001/check.json) | check | All lanes and 38 controls |
| [RUN-20270101-002-cb3b59a-linux-x64](data/REPO-REMOTE-001-20270101-001/sample.json) | sample | Two warmups, 21 rotated and reversed rounds per lane |
| [RUN-20270101-003-cb3b59a-linux-x64](data/REPO-REMOTE-001-20270101-001/trace.json) | trace | One separate strace 6.13 pass per lane |

No observations were removed. Setup, planning, handle creation, independent checks and
readback fall outside timing. Only the sample run reports times. Both the worker's byte
oracle and the independent Python reconstruction passed. The controls include real short reads
followed by EOF, a bad CRC in the trimmed part of a requested frame, a valid CRC with the
wrong logical key, invalid coverage, stale length and pre-cancelled reads and writes.

## Physical coverage and data calls

One 425,356-byte Fixed24 pack contains 55 Raw SHA-256 frames. A full rebuild and catalog
validation precede direct-A BatchLocate and range selection. Each plan resolves 24 distinct
8 KiB frames for 26 shuffled occurrences with two partial endpoints. Each output is 212,766
bytes. Gapped and islands return identical logical bytes. Every transferred byte, including
gaps, is compared to the source outside timing. During timed input the worker snapshots all
range bytes and verifies the entire selected frames before producing views of the private
bytes. No per-read authentication of discarded gaps or whole-pack admission is inferred.

| Plan | Extents | Transfer B | Gap B | Contiguous pread64 | Individual pread64 | Scatter preadv | Explicit copies, contiguous / split |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dense | 1 | 196,608 | 0 | 1 | 24 | 1 | 1 / 24 |
| Gapped | 1 | 225,280 | 28,672 | 1 | 31 | 1 | 1 / 31 |
| Islands | 8 | 196,608 | 0 | 8 | 24 | 8 | 8 / 24 |

Each preadv starts at **one file offset**. Scatter matches the contiguous call count and
reduces calls versus separate destinations. Bridging seven gaps costs 14.58% extra transfer
and seven additional destination buffers for split inputs. Skipping those gaps requires eight
independent contiguous offsets. Snapshot copy bytes equal transfer bytes in every lane.

| Output | Target order | Data calls | Explicit payload copy |
|---|---|---|---:|
| Ordered, unbuffered FileStream | Increasing | 26 pwrite64 | 0 |
| Offset, RandomAccess | Physical frame order | 26 pwrite64 | 0 |
| Gather, RandomAccess | Ordered vector | 1 pwritev | 0 |
| Assemble, FileStream | One contiguous array | 1 pwrite64 | 212,766 B |

The [trace counts](data/REPO-REMOTE-001-20270101-001/syscalls.json) measure data syscalls.
For all 695 [retained calls](data/REPO-REMOTE-001-20270101-001/native.tsv.gz), sorting
successful return spans by offset and merging adjacent spans reproduces each plan or output
exactly. Offset writes occurred out of target order. Ordered writes remained sequential.
The final TSV column is scalar request length or vector element count. Runtime, kernel and
device copies are unobserved. File length checks and other metadata operations are excluded.

## Short warm-file samples

The table gives nearest-rank p50 / p95 in µs and synchronous median allocation in
bytes. Input includes private snapshots and verification. Output begins from verified
slices of the gapped case. The full matrix also includes the other output cases, CPU and
allocation distributions across async modes, queue peaks and wall extrema. A dash means
there is only one operation or ordered submission is required. Sample-process peak working
set was 59.6 MiB.

| Stage | Wall sync | Wall async 1 | Wall async 4 | CPU sync | Alloc B |
|---|---:|---:|---:|---:|---:|
| dense · Contiguous | 340.6 / 767.7 | 377.8 / 685.1 | — | 343.0 / 1201.0 | 397,784 |
| dense · Individual | 314.8 / 680.2 | 404.8 / 710.2 | 445.6 / 728.5 | 317.0 / 684.0 | 400,568 |
| dense · Vector | 356.8 / 738.1 | 385.7 / 818.9 | — | 359.0 / 682.0 | 399,744 |
| gapped · Contiguous | 318.0 / 937.8 | 418.3 / 1263.3 | — | 321.0 / 903.0 | 455,128 |
| gapped · Individual | 390.9 / 623.6 | 437.6 / 764.3 | 443.4 / 907.7 | 393.0 / 626.0 | 458,192 |
| gapped · Vector | 419.1 / 824.7 | 384.1 / 915.5 | — | 421.0 / 716.0 | 457,648 |
| islands · Contiguous | 374.8 / 3724.5 | 392.5 / 3741.0 | 430.4 / 1915.3 | 367.0 / 3626.0 | 398,792 |
| islands · Individual | 328.1 / 1026.6 | 522.2 / 4085.3 | 438.1 / 4041.3 | 330.0 / 1036.0 | 401,016 |
| islands · Vector | 366.6 / 3757.4 | 409.7 / 2797.0 | 399.2 / 2048.8 | 369.0 / 3698.0 | 400,456 |
| output · Ordered | 148.7 / 311.5 | 175.6 / 484.2 | — | 150.0 / 314.0 | 64 |
| output · Offset | 151.2 / 396.1 | 185.3 / 280.9 | 210.8 / 400.8 | 152.0 / 399.0 | 160 |
| output · Gather | 79.1 / 131.1 | 90.8 / 116.7 | — | 81.0 / 133.0 | 1,648 |
| output · Assemble | 124.2 / 249.5 | 115.5 / 164.0 | — | 125.0 / 251.0 | 212,888 |

## Decision and next steps

Scatter reduced individual data calls but retained the contiguous transfer volume and private
copy. Its median moved in both directions. For gapped reads, synchronous scatter took
419.1 µs versus 318.0 µs for contiguous. The single-outstanding async medians were
384.1 and 418.3 µs respectively. All depth-four lanes reached four outstanding managed
calls. No depth or input strategy won consistently.

Gather deserves a separate bounded output trial. Across all six matched sync/async output
pairs its median was lower than explicit assembly, with 1,648 B versus 212,888 B allocated
per synchronous window. It still requires fully verified slices and their backing arrays
to remain alive until completion. The tail reversed on asynchronous islands, with p95
2,245.3 µs versus 266.7 µs and a gather maximum of 38,967.2 µs. Ordered and offset
writes both generated one data call per occurrence. Reducing the application's queueing or
copying does not establish a durable latency advantage.

Retain the contiguous input reference. Before any adoption, test gather across larger
verified windows, bounded retained backing memory, failures mid-write and private-stage
discard. Measure allocator and page-cache effects under comparable cold and warm budgets.

The shared worker used small warm files, OS caching, private stages and no fsync. Peak
working set covers the entire sample process. Queue depth counts outstanding application
calls and does not establish device concurrency. The lab bounds each window but leaves
managed allocation, GC and scheduler effects visible. Windows native call counts and
representative cold storage remain unmeasured here. A Windows CI smoke run can test the
same byte and coverage oracles. It cannot replace native IO tracing and isolated storage
trials. No change to production dispatch, direct A, Fixed24 or public API follows.
