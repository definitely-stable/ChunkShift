# Linux publication of verified sparse output

**REPO-REMOTE-003/EVIDENCE-20270101-001** · 2027-01-01 · **DEFER automatic selection**

Refs [#148 E3](https://github.com/definitely-stable/ChunkShift/issues/148).
On this Linux overlay filesystem all four real clone requests returned
`EOPNOTSUPP` (95, also named `ENOTSUP`). The dense fallback produced the
correct result every time. Fresh sparse output saved 524,288 allocated
bytes and increased the observed extent count from one to six.

## Question and rule

Can verified changed extents and zeros reduce writes while keeping the
base immutable and publishing only complete bytes? The [protocol frozen
before execution](../../../tools/repository-sparse-lab/README.md) rejects
incorrect bytes, stale publication, damaged bases, unsafe fallback or
missed interruption boundaries. Claim clone capability only on actual
success. Require observed holes and reduced allocation for sparse savings.
A single platform can justify further tests. Automatic selection needs
broader filesystem, integration and failure evidence. There is no timing
threshold.

## Run and identity

[REPO-REMOTE-003/RUN-20270101-001-1d7e620-linux-x64](data/REPO-REMOTE-003-20270101-001/record.json)
is the only run. All 16 samples and 34 controls are retained. Nothing was
excluded. The record pins each source and managed binary, the corpus,
generation, physical object, proof root, runtime inventory and rows.

* Clean commit `1d7e620618899ce295feea4465240cac4f7a67bd`. Repository
  dependency sources are unchanged from `48e8cb5`. The worker was rebuilt
  at the recorded commit with the existing dependencies.
* Definition SHA-256 `16bd1eaba2fdb624c1f64d21c46d722951b03e25946a4417123d5b387cee3886`.
  Record SHA-256 `21e95c1dda7d853ab814357eb9b83c086433df79a85b603a95319a431ea296e4`.
* Debian 13, Linux 6.18.64 x86-64, overlayfs, 4,096-byte allocation unit,
  AMD EPYC 9V74, CPUs 0–3. SDK 11.0.101, .NET 10.0.16 Release JIT,
  `DOTNET_PROCESSOR_COUNT=2`, CPython 3.14.10. Shared host. No network.
* The [worker](../../../tools/repository-sparse-lab/Program.cs) restored
  a 2,097,409-byte base and a same-size target using pinned direct A,
  Fixed24, mandatory verified block coverage and the production range reader.
  It compared both to the generated source. The second restore had 19
  distinct verified seed hits. Authenticated local pack reads totaled
  2,162,688 and 133,360 bytes respectively. These different requests
  establish the fixture and are outside the sink timing.
* Base SHA-256 `55b47fe8a3c304d952ce95bb1d09f48753ea94a2e2ca9a714803697e71ab185c`.
  Target SHA-256 `98f8fe15722fcc534f7af3b817219604c050b0823737cc886fa6f0b26a6da19e`.
  All modes compared every staged byte with the verified target before
  replacement and checked the visible result and unchanged base again.

## Space and writes

Every sample began with a separate old output. The sink always created a
new private file. The last row first populated it with a full ordinary
copy to test clearing old data through `PUNCH_HOLE | KEEP_SIZE`. It charged
that copy, reused 1,310,720 unchanged bytes and wrote 262,144 changed
nonzero bytes. The 524,545 zero bytes included an unaligned 257-byte tail.

| Path | User writes B | Linux write_bytes median B | Blocks × 512 B | Allocated B | Observed holes B | FIEMAP extents |
|---|---:|---:|---:|---:|---:|---:|
| Dense | 2,097,409 | 2,101,248 | 4,104 | 2,101,248 | 0 | 1 |
| Fresh sparse | 1,572,864 | 1,572,864 | 3,080 | 1,576,960 | 524,545 | 6 |
| Clone request → dense | 2,097,409 | 2,101,248 | 4,104 | 2,101,248 | 0 | 1 |
| Full copy + punch | 2,359,553 | 2,101,248 | 3,088 | 1,581,056 | 524,288 | 6 |

`st_blocks` and FIEMAP counts were constant within each path. The
SEEK_DATA runs equaled the extent counts. FIEMAP reported no shared or
uncertain extents. Punching cleared the final 257 bytes while retaining
one more 4 KiB block than the fresh sparse file. Never skip a zero write
on an existing nonzero extent without successfully clearing it.

Linux process `write_bytes` varied by one 4 KiB block in the first two
modes. All `cancelled_write_bytes` deltas were zero. These counters and
synchronized block allocation measure different effects. Device write
traffic is unknown. The Python parent process peaked at 23,844 KiB RSS
across the experiment, including the two complete fixture buffers.

## Costs

Four rotations put each mode in each position once, without warmup. The
interval covers validation, writing, fsync, atomic replacement and parent
directory sync. It excludes verified input generation, old-output setup
and the post-publication observer. Values are milliseconds. The
nearest-rank p95 is the maximum of four observations.

| Path | Wall min | Wall median | Wall p95 | CPU median | CPU p95 |
|---|---:|---:|---:|---:|---:|
| Dense | 17.26 | 21.83 | 53.77 | 4.71 | 18.60 |
| Fresh sparse | 9.64 | 18.01 | 35.34 | 5.76 | 7.28 |
| Clone request → dense | 10.95 | 16.70 | 24.76 | 4.31 | 4.95 |
| Full copy + punch | 15.67 | 16.66 | 24.34 | 4.34 | 11.65 |

The rejected clone attempts cost 27.662–35.122 µs, median 30.316 µs,
including Python call and error handling. Successful clone cost and
copy-on-write amplification remain unmeasured. Variation between the
two dense paths precludes a speed ranking from this screen.

## Failure boundaries and next gate

All 21 SIGKILL checks passed across three modes. For each, the old output
survived interruption after creation, preparation, partial writes, final
writes and verification. The private file remained until disposal of that
isolated trial. Killing after rename or after directory sync exposed the
exact new bytes and no pending name. All locks could be reacquired.
The clone cases exercised the actual fallback. These are process-death
observations on the running host, without a power-loss claim.

The other 13 checks include two forced fallbacks, three cooperative
cancellations, stale and mutated seed copies, bad staged bytes, replacement
of the observed output and private inode, lock contention, private-name
collision and an injected I/O error. Unrecognized errors prevented
publication. The study assumes a trusted private parent and cooperating
writers through the final replacement. It provides no system-wide CAS
against arbitrary namespace changes.

[Replay the ledger](../../../tools/repository-sparse-lab/audit.py)
with `python3.14 -B tools/repository-sparse-lab/audit.py docs/research/results/data/REPO-REMOTE-003-20270101-001/record.json`
from the repository root. Next in #148, repeat on a known clone-capable
filesystem, measure subsequent writes to shared extents, include
unaligned interior zero runs and test larger streamed verified windows.
Keep ordinary dense reconstruction available. This result changes no
production path, logical identity, pack or index format.
