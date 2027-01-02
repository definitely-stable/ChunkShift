# Full admission after integrating range-scoped reads

**REPO-REMOTE-007/EVIDENCE-20270101-002** · 2027-01-01 · Refs #13, #148 · **ADOPT the local interoperability test**

[Frozen protocol](../../../tools/repository-remote-lab/COLD.md) ·
[006 control](REPO-REMOTE-006-EVIDENCE-20270101-001.md) ·
[007 initial decision and failed startup](REPO-REMOTE-007-EVIDENCE-20270101-001.md)

## Question and decision rule

Do both local providers still support the verified publication and fresh G2 restore
after separating full and range-scoped metadata admission? Repeat the unchanged
007 test on the integrated implementation. Require every control from 006, equality
of the nonvolatile counters, exact output bytes and complete physical coverage at
both endpoint caps. Elapsed and first-write times, sampled peak concurrency and
overlap masks are excluded from cross-run equality. Adopt only the local test when
all checks pass on both providers. Incomplete evidence defers the decision. A
reproducible correctness failure rejects that profile. No speed threshold applies.

## Input and execution

One clean Release JIT run, no exclusions or retries.
[REPO-REMOTE-007/RUN-20270101-003-ffc639a-linux-x64](data/REPO-REMOTE-007-20270101-002/cold-readers.json)
started at 22:34:04.172688 UTC and took 23.638 s. SeaweedFS mini 4.60 ran first,
then Miniflare 5.20261217.1 with workerd 1.20261217.1. Each disposable service
ran on literal loopback with ephemeral local credentials. A control worker and
two fresh readers ran in separate processes with separate private directories.
The publisher and all its local state were gone before the first reader started.

| Input | Value |
|---|---|
| Measured merge | `ffc639a12767752162c082fad3812bc2b0fc33d9` |
| Git tree | `bb78761afde53197237144f26cdd528d8667355e` |
| Parents | `be7b2ff58b2844807ddcb2c389920af6bc72eded` and `cf52ee5397237f62e993236b0bf004494bd56c7f` |
| Definition SHA-256 | `36390e188fbe122f6adb1f01e078e04eb5c658cbb3d79d3c6be58c90c12d356e` |
| Raw JSON SHA-256 | `b16366a79e089edad9a505734dc6862ff1455be61e709d528f56008d8f34b0c4` |
| 006 control SHA-256 | `b2940eb83ab07b191df6c05e6b29671aa2ac60eb33739364c5afaef240d1f606` |
| Provider definition SHA-256 | `996e11ea4046b04254a014218fa4eef446fd9f114a94a65b1498bd9953c3fe63` |

The [definition](../../../tools/repository-remote-lab/README.md#reproduce) now covers
49 files. Since RUN-002, eight production files changed and
[RemoteRangeAdmission.cs](../../../src/ChunkShift.Repository/Remote/RemoteRangeAdmission.cs)
was added. All 25 tracked lab files, including all 11 provider files, match RUN-002.
The record pins the synthetic `local-cold-read-v1` workload, both content digests,
three measured .NET assemblies and both service binaries.

Reproduce with the [existing commands](../../../tools/repository-remote-lab/COLD.md#reproduction),
a fresh sequence, unused output path, pinned tools and clean rebuild. This run used
SDK 11.0.101, runtime 10.0.16, Python 3.12.14, botocore 1.45.11 and Node.js 24.22.3
on Linux 6.18.64 x64, Debian 13, AMD EPYC 9V74. Offline package restore and build
used one MSBuild worker on CPU 1. The application pair used affinity 3,4 and two
logical CPUs per worker. The [offline oracle](../../../tools/repository-remote-lab/cold_audit.py)
checks the retained file against the original 006 decision.

## Results

On each provider, all 21 control rows and grant counts matched 006 and RUN-002.
Replaying G1 verified 526,735 immutable bytes and issued zero writes.
The competing writer lost the conditional update to G2. G1 remained readable.
A wrong pack version produced HTTP 412 and no body. Each fresh reader matched all
six rows and grant totals of its RUN-002 counterpart. Python independently
regenerated and checked the installed files and control streams byte for byte.

| G2 admission | Hits / immutable downloads | Ref GETs | Index bytes | Total body bytes |
|---|---:|---:|---:|---:|
| Incremental after G1 | 2 / 5 | 2 | 926 | 2,604 |
| Empty cache | 0 / 7 | 2 | 1,470 | 3,794 |
| Reopened | 7 / 0 | 2 | 0 | 256 |

Both remote restores transferred exactly 917,535 bytes each. The two Raw intervals
of 462,774 and 454,761 bytes required two GETs at 4 MiB or 8 + 7 GETs at 64 KiB.
The reader needed no extra pack-version probe. Each verified existing-output input
supplied all 12 keys with zero pack requests. Every reader issued four ref grants
and seven immutable metadata grants. The reported immutable GET totals include
both restores' pack grants, four at 4 MiB or 30 at 64 KiB.

## Limits and consequences

Retain the full admission test with direct A and Fixed24 unchanged. The
[fresh client](../../../tools/repository-remote-lab/ColdReader.cs) uses `PinAsync`
with an independently trusted head. The receipt-bound `PinRangeAsync` entry point
requires separate coverage. This run establishes compatibility of the complete
admission path after the shared implementation changed. One shared-host observation
per cell with uncontrolled service caches and fixed order cannot rank speed.
No conclusion covers hosted S3 or R2, WAN, CDN, long-term retention, authorization
renewal, durability, other architectures, NativeAOT or production defaults.
