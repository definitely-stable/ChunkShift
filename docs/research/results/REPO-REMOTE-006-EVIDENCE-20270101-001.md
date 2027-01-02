# Verified publication and restore across two local S3 implementations

**REPO-REMOTE-006/EVIDENCE-20270101-001** · 2027-01-01 · **ADOPT for local regression tests**

Refs [#13](https://github.com/definitely-stable/ChunkShift/issues/13) and
[#148](https://github.com/definitely-stable/ChunkShift/issues/148) ·
[protocol](../../../tools/repository-remote-lab/README.md) ·
[decision run](data/REPO-REMOTE-006-20270101-001/local-commit.json) ·
[development pilot](data/REPO-REMOTE-006-20270101-001/pilot-64k.json)

## Scope and predeclared rule

Can the internal publisher, verified metadata cache and single-range reader
preserve an old pin and deliver exactly the requested bytes through both
[qualified local fixtures](REPO-REMOTE-005-EVIDENCE-20270101-001.md)?
Can an endpoint cap smaller than the planner request size split transfers
without changing coverage?

The [rule at the measured revision](../../../tools/repository-remote-lab/README.md#hypothesis-and-frozen-decision-rule)
requires both fixtures to pass publication, competing update, cache reuse,
range coverage and independent output checks. Compare every semantic
counter across fixtures. Exclude only time and observed concurrency from
equality. **ADOPT** both for local regression tests on success, **DEFER**
an incomplete trial and **REJECT** a fixture with a reproducible correctness
failure. There is no speed threshold or hosted service decision.

## Included run

`REPO-REMOTE-006/RUN-20270101-002-1d215ef-linux-x64` started 20:43:43 UTC.
Clean source `1d215ef86f7feaea2f7c022fa3d4d71e405abc68`.
Definition SHA-256 `1fcbbba957fe061c692cf4e7084d4ddcc3d96443e5634308133e41e748972436`.
Raw JSON SHA-256 `b2940eb83ab07b191df6c05e6b29671aa2ac60eb33739364c5afaef240d1f606`.
The record includes individual assembly and provider digests, lane times
and the two source content digests. The local service definition matches
REPO-REMOTE-005. The complete run took 20.411 seconds.

One disposable server group and .NET worker per lane. SeaweedFS mini 4.60
first, then Miniflare 5.20261217.1 with workerd 1.20261217.1 and its local
R2 S3 binding. Linux x64, Debian 13, AMD EPYC 9V74, CPUs 0–3, four CPU
quota and 32 GiB cgroup memory. SDK 11.0.101, .NET 10.0.16 Release JIT,
two logical processors, CPython 3.12.14, botocore 1.45.11 and Node.js
24.22.3. All object traffic used literal loopback. The runner suppressed
service and child diagnostics and retained only fixed-schema results.

`local-remote-commit-v2` generated deterministic SHA-256 counter bytes
with a shared 512 KiB prefix. G1 has a BIDX manifest, six raw frames and
one 524,893-byte pack. G2 adds a forward-read manifest and a 455,349-byte
pack. G2 uses five frames of the original pack through logical byte
462,773, then seven new frames. Direct GlobalIndex A and Pack Fixed24
are unchanged.

## Publication and metadata

Each fixture produced the counts below. Every publisher in the table
observed the mutable ref twice. The injected loser checked all immutable objects before G2
won the conditional update against G1. The losing conditional replacement
then reported a conflict. A second stale attempt stopped at its first
ref observation. The stale head was rejected on fresh pin attempts using
both the old and current transport validators.

| Publication | Immutable PUT attempts | Full immutable GETs | Verified body B | Ref write |
|---|---:|---:|---:|---|
| G1 | 6 | 6 | 526,735 | Create |
| Replay G1 | 0 | 6 | 526,735 | None |
| Losing child | 6 | 6 | 526,735 | Conflict |
| G2 | 9 | 9 | 983,780 | Replace |

G1 and G2 each created six immutable objects. Full body checks account
for 2,563,985 B, including replay. The losing row uses its local closure
length and the six successful verification steps before its ref request.
Separately, [pre-send validation](../../../src/ChunkShift.Repository/Remote/RemoteGrant.cs)
hashes 2,037,250 logical local bytes on the already open file handles
after signing the 21 immutable attempts. This derived volume excludes
initial inventory, local scrub, physical disk caching and any upload bytes
the server declines to read. A losing writer may leave immutable objects.

| Pin | Hits | Immutable GETs | Index B | Ref GETs | Total body B |
|---|---:|---:|---:|---:|---:|
| G1 cold | 0 | 5 | 752 | 2 | 2,098 |
| G1 reopen | 5 | 0 | 0 | 2 | 256 |
| G2 with G1 pinned | 2 | 5 | 926 | 2 | 2,604 |
| G2 reopen | 7 | 0 | 0 | 2 | 256 |

[Metadata admission](../../architecture/REPOSITORY-REMOTE-METADATA-13.md)
revalidated each hit. Two live pins shared an 8 MiB, 16-file cache.
The first manifest and original index segment were reused on G2. Both
reopens still required two independent 128-byte ref responses. The four
successful pins transferred 5,214 B. Python independently reconciled the
ten immutable metadata files on disk, including all four index objects.
No local pack was present in the cache. Both publication trees were
removed before the old and new full-file restores.

## Physical coverage and visibility

Each restore used one window and complete raw frames, without alternate,
seed, local data hit or outboard. Both restored the same output bytes.
C# checked the union of physical extents against independently retained
ingest locations, rejected overlaps and verified output equality. The
[Python oracle](../../../tools/repository-remote-lab/audit.py) regenerated
the input bytes, compared every full file and stream slice, and audited
counts. Full-file installation also passed CSM verification.

| Restore | Output B | Frames | Packs / intervals | GETs | Body B | Body / output |
|---|---:|---:|---:|---:|---:|---:|
| G1 stream, offset 13,003 | 121,003 | 1 | 1 / 1 | 1 | 151,071 | 1.248× |
| G1 file from held pin | 524,365 | 6 | 1 / 1 | 1 | 524,365 | 1.000× |
| G2 file, 4 MiB endpoint | 917,535 | 12 | 2 / 2 | 2 | 917,535 | 1.000× |
| G2 file, 64 KiB endpoint | 917,535 | 12 | 2 / 2 | 15 | 917,535 | 1.000× |
| G2 stream, offset 412,761 | 159,734 | 5 | 2 / 2 | 2 | 314,176 | 1.967× |

The planner limit stayed at 4 MiB. On the same pinned G2 the smaller
endpoint needed eight and seven calls for the two intervals, a 7.5×
increase in requests with unchanged bytes. Separate one-byte probes
acquired a validator for each pack. Reusing the wrong pack validator
returned 412 and left no file or staging output. The 82 signing grants
include both probes. The 21 successful restore sends and one rejected
send reused pack grants. There were no application retries. Counts
exclude bucket setup, framing and any replay before response headers.

G1 sampled one active transfer, and G2 sampled up to two on both services.
The table reports logical MiB divided by the total restore duration in
seconds. It excludes publication and pin acquisition.

| Restore | SeaweedFS first ms | Total ms | MiB/s | Local R2 first ms | Total ms | MiB/s |
|---|---:|---:|---:|---:|---:|---:|
| G1 stream | 210.90 | 218.58 | 0.53 | 253.88 | 270.04 | 0.43 |
| G1 file | — | 151.12 | 3.31 | — | 47.34 | 10.56 |
| G2 file, 4 MiB | — | 135.56 | 6.45 | — | 51.63 | 16.95 |
| G2 file, 64 KiB | — | 237.79 | 3.68 | — | 65.51 | 13.36 |
| G2 stream | 22.73 | 23.07 | 6.60 | 15.49 | 15.61 | 9.76 |

Stream first-write time starts before resolution and ends at entry to
the first verified output write. Full files become visible only after
final verification and install. The raw record retains per-attempt active
slot samples in completion order. These are isolated observations on a
shared host. One sample per cell cannot establish percentiles or a speed
ranking. Publication timings overlap because the losing ref callback
runs the winner synchronously.

## Exclusion, reproduction and consequences

`REPO-REMOTE-006/RUN-20270101-001-d4d1c61-linux-x64` ran at 20:29:02 UTC
from dirty `d4d1c61a42c27e497a6e443df0da661c9c91f70a`. It used the same
build mode and launch procedure with `--development --sequence 1`.
This exploratory `local-remote-commit-v1` used a 64 KiB planner limit
and lacked the endpoint comparison. Both lanes completed. The collector
omitted its RunId and hashed tracked paths only. The archived registration
assigns the ID retrospectively, retains the original payload and definition
digests, and binds the full definition to the ten changed files committed
unchanged as `0c31f28a6d9f24746d7d2693e80af69e896265bb`. The expanded
41-file definition is reproducible from this source snapshot. Restore the
original collector fields by setting `run_id` to null, copying
`registration.collected_definition_sha256` to `definition_sha256`, then
removing `development_only` and `registration`. Use sorted Python JSON
with two-space indentation and a final line feed to verify the original
digest.

Registered JSON SHA-256 `aff8f7b3ccf80eed0085efde3f4be9b4b6e18e9ce87b7ff5ae80f63d169844b5`.
It contributes no decision data. No decision attempts were excluded.

Follow [the build and launch protocol](../../../tools/repository-remote-lab/README.md#reproduce)
at the measured source with a new result path. The retained sequence was
`2`. The seven independent runner controls and nine existing provider
controls passed without either service. From the evidence revision recheck the archived decision with

```sh
python3 -B tools/repository-remote-lab/audit.py docs/research/results/data/REPO-REMOTE-006-20270101-001/local-commit.json
```

**ADOPT** these local tests for the pinned publication and single-range
profile. Require an authenticated expected head and separate retained
history. The experiment provides no distributed lease, remote cleanup
proof, power-loss durability, credential renewal, replication or cloud
consistency result. NativeAOT, memory and allocation scaling, WAN, cost and CDN
behavior remain unmeasured. Keep the existing defaults. Hosted provider
qualification and broader recovery tests remain under #13 and #148.
