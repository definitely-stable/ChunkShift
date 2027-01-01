# CSM-RANGE-001 · Logical ranges in a verified manifest

**CSM-RANGE-001/EVIDENCE-20270101-001** · EVIDENCE_READY ·
[Issue #134](https://github.com/definitely-stable/ChunkShift/issues/134) ·
[Contract](../../architecture/CSM-LOGICAL-RANGES-134.md) ·
[Protocol](../../benchmarks/CSM-RANGE-001-PROTOCOL.md)

## Question and rule

Can repeated BIDX planning decode just the intersecting blocks while
preserving every occurrence? Check each slice against the generator's
ordinal, ID, suite, offset and length formulas. Require full coverage,
valid admission, an identical forward ManifestId and the expected CBLK
counts where both paths run. Report all final observations. The protocol
sets no speed threshold. This is exploratory evidence for the internal
primitive. Release-level performance conclusions remain deferred.

## Runs

The RunId prefix is `CSM-RANGE-001/`. The [execution record](data/CSM-RANGE-001-20270101-001/record.json)
pins the SHA-256 digests of the worker, source, binaries, protocol and raw JSON,
plus sample counts, build state, timestamps, CPU and wall time. Record
SHA-256 `af1936330acbe10f87ee8fd0df0f63bae3e4fac3e59f0337b63dc4d081780e64`. The build started
on a working tree with the measured edits. All runs used the same Core
binary. The record includes the exact worker changes and project used for
the separate admission in 004. The measured source hashes match this
branch after rebasing.

| Run | Chunks | Queries | Wall s | CPU s | Peak process bytes | Raw |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `RUN-20270101-001-17ece08-linux-x64` | 10,000 | 12 | 9.631 | 2.324 | 53,166,080 | [smoke.json](data/CSM-RANGE-001-20270101-001/smoke.json) |
| `RUN-20270101-002-17ece08-linux-x64` | 1,000,000 | 36 | 56.503 | 11.121 | 59,547,648 | [million.json](data/CSM-RANGE-001-20270101-001/million.json) |
| `RUN-20270101-003-17ece08-linux-x64` | 100,000,000 | — | 480.063 | 120.354 | — | Timed out |
| `RUN-20270101-004-a79b8ac-linux-x64` | 100,000,000 | 6 | 91.870 | 60.450 | 64,385,024 | [admission.json](data/CSM-RANGE-001-20270101-001/admission.json) |

Linux x64, SDK 11.0.101, .NET 10.0.16, Release JIT, one reported
processor per worker, tiering disabled. The host ran other builds and
tests concurrently. Wall time and process high-water marks include
warm-up, fixture construction when applicable, verification and queries.
Managed allocation counts below are process-wide cumulative deltas
for one operation. Read figures are bytes delivered by the temporary file
stream, subject to OS caching. They exclude payload, repository opening
and network work.

## Full admission

| Chunks | Bytes | CBLKs | Read calls | Elapsed ms | Allocated B |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 10,000 | 360,540 | 3 | 8 | 21.2567 | 329,800 |
| 1,000,000 | 36,015,060 | 245 | 493 | 2684.4505 | 848,728 |
| 100,000,000 | 3,601,465,260 | 24,415 | 48,927 | 90394.7082 | 53,184,504 |

Preparation reads the complete representation once and verifies the BIDX
against the observed blocks. Include that cost before the first indexed
answer. A one-shot forward caller can avoid preparing a separate session.
For example, the first indexed lookup at one million costs 848,728 B
for preparation plus 148,624 B for the first query. Each full forward
scan in that run allocates 609,616 B.

At 100M the 24,415 offset and digest pairs occupy 1,171,920 B of
entries. With the current geometric growth, 32,768 slots would use
1.5 MiB of backing storage before headers. The 53,184,504 B admission
counter includes temporary allocations that can be reclaimed.

## One million occurrences

Each timing and allocation cell is the median of three calls, reversing
order on round two. F means forward and I means indexed. Each F reads
36,015,060 bytes and decodes all 245 CBLKs. The two work columns describe
I. Each selected block required one successful read.

| Position | Length | I blocks | I bytes | F first ms | I first ms | F total ms | I total ms | F alloc B | I alloc B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| start | 1 B | 1 | 147,500 | 16.9247 | 0.2254 | 2508.3498 | 0.2305 | 609,616 | 1,096 |
| middle | 1 B | 1 | 147,500 | 671.8149 | 0.1672 | 1429.2509 | 0.1710 | 609,616 | 1,096 |
| end | 1 B | 1 | 20,780 | 1528.7674 | 0.0614 | 1528.7869 | 0.0640 | 609,616 | 1,096 |
| start | 8 MiB | 1 | 147,500 | 0.7107 | 0.1542 | 2315.2511 | 0.3443 | 609,616 | 1,096 |
| middle | 8 MiB | 2 | 295,000 | 1870.9435 | 0.2048 | 3563.4516 | 0.7088 | 609,616 | 1,712 |
| end | 8 MiB | 2 | 168,280 | 2000.0752 | 0.2264 | 2000.3958 | 0.3500 | 609,616 | 1,712 |

Full observed query times span 254.0325–5,232.2812 ms for F
and 0.0530–1.9925 ms for I. The first indexed call
allocated 148,624 B including the private block buffer.
Subsequent calls allocated 1,096–1,712 B. The first callback is
provisional. A forward caller still has to verify the unused suffix.
Near EOF the final partially filled CBLK reduces read size for one byte.

## One hundred million occurrences

Run 003 generated a complete 3,601,465,260-byte CSM but exceeded the
480-second wall limit before it emitted any result. It contributed no
admission or query sample. Run 004 opened that same file read-only in a
fresh process, with a 90-second CPU and 360-second wall limit. It verified
the entire CSM from byte zero before any query, checked both digests and
all expected totals, then ran one indexed lookup per cell. Its process
peak excludes the 100M generation. OS caching can carry over across runs.

The protocol's `100000000 1 indexed` invocation generates this exact CSM
and performs the same admission and six lookups in one process. To replay
just the admission with a retained fixture, copy `CsmRangeHarness.cs` to
an empty `replay` directory. The execution record's `replay` object
contains `sourcePatch` for that copy (apply with `patch -p1` in the
directory), `project` for `Replay.csproj` and `entry` for `Program.cs`.
Build with its recorded command and set `CSM_RANGE_INPUT` to the CSM.
Run the command for 004. Six additional forward scans were omitted by design.
There are no measured forward query times at this size.

| Position | Length | Blocks | Bytes | First ms | Total ms | Allocated B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| start | 1 B | 1 | 147,500 | 3.5241 | 3.6177 | 148,624 |
| middle | 1 B | 1 | 147,500 | 0.7102 | 0.9261 | 1,096 |
| end | 1 B | 1 | 9,260 | 0.0490 | 0.1426 | 1,096 |
| start | 8 MiB | 1 | 147,500 | 0.1221 | 0.8079 | 1,096 |
| middle | 8 MiB | 2 | 295,000 | 0.4443 | 1.5591 | 1,712 |
| end | 8 MiB | 2 | 156,760 | 0.1369 | 0.4215 | 1,712 |

## One billion, projection only

For this exact profile and suite, `b = ceil(n / 4096)` CBLKs and
`360 + 36n + 60b` CSM bytes. At one billion occurrences this gives
244,141 CBLKs and 36,014,648,820 bytes. The paired 16-byte and 32-byte
tables would use 11,718,768 bytes of occupied entries, with 12 MiB of
backing capacity at the current cap. Array headers, interim growth,
reader buffers and process overhead are separate. More fragmented
grouping can exceed the BIDX validation limit before one billion.
There is no projection of allocation totals, RSS or latency.

## Limits and consequence

The fixtures use repeated SHA-256 IDs and fixed-length chunks. Separate
reconstruction tests cover both suites, uneven lengths, alternate block
grouping, corruption and short reads. The existing independent CSM fixture
set is unchanged. The 10k run is a smoke check. An earlier scratch-buffer
pilot used a different binary and is excluded from the final table.
No final samples were removed. The shared host and small sample counts
preclude tail-latency, throughput or cross-platform speed claims.

Use the forward path for one-shot or nonseekable inputs and the verified
BIDX session for repeated ranges on stable seekable inputs. **DEFER**
production performance qualification. The repository adapter adds a
separate physical digest pass. Physical source resolution and transport
remain under [#148](https://github.com/definitely-stable/ChunkShift/issues/148)
and [#13](https://github.com/definitely-stable/ChunkShift/issues/13).
