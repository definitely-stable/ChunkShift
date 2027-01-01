# REPO-REMOTE-003 · Linux clone and sparse sink

Refs [#148 E3](https://github.com/definitely-stable/ChunkShift/issues/148).
This small, destructive local experiment operates only inside disposable
private directories it creates. It requires a Linux x86-64 ABI, a trusted
local scratch parent and exclusively cooperating writers. The Python sink
owns the namespace under test. Never supply an existing repository, real
user data or an output used by another process.

## Frozen protocol and decision rule

Can a private clone plus verified changes, or a fresh sparse file, reduce
writes while preserving exactly the full output through interruption?

* Any wrong output byte, mutation of the original base, invalid fallback,
  missed control or torn publication rejects that path. Retain every run
  with its original status. A failed trial supplies no performance claim.
* Record clone support only after a real successful `FICLONE` and complete
  comparison of the resulting bytes. Unsupported operations must fall back
  in the same trial. Never count the separate dense seed copy as a clone.
  Require observed holes and fewer allocated blocks than the dense control
  to claim sparse savings on the tested filesystem. Report inconclusive
  extent information as unavailable.
* This single-filesystem screen can qualify a candidate for more tests.
  Defer automatic selection until additional filesystems, crash conditions,
  runtime integration and representative workloads confirm both correctness
  and resource savings. No timing threshold or format decision follows.

## Reproduction

Use a clean checkout of the recorded source commit. Set `parent` to an
absolute path of a private existing scratch parent outside the checkout.
Use a fresh three-digit sequence for each execution. The driver creates
its own run directory without overwriting an earlier result.

```sh
export DOTNET_PROCESSOR_COUNT=2 PYTHONDONTWRITEBYTECODE=1
cd tools/repository-sparse-lab
taskset -c 0-3 dotnet restore SparseLab.csproj --source "$NUGET_PACKAGES" \
    -p:NuGetAudit=false -m:2 -p:UseSharedCompilation=false --disable-build-servers
taskset -c 0-3 dotnet build SparseLab.csproj -c Release --no-restore \
    -m:2 -p:UseSharedCompilation=false --disable-build-servers
taskset -c 0-3 python3.14 -B run.py "$parent" 001
taskset -c 0-3 python3.14 -B audit.py "$parent"/RUN-*-001-*/record.json
```

The offline build uses a populated local NuGet cache. The standalone
project reuses the existing VerificationLab friend assembly name in its
own output directory. It does not enter the solution. A clean process
calls the actual [verified range reader](../../docs/architecture/REPOSITORY-VERIFIED-RANGES-20270101.md)
with a published generation, direct A, Fixed24, SHA-256, local range
endpoints and mandatory 64 KiB authenticated blocks. The fixture contains
35 full 64 KiB frames, with data from .NET Random(148) and one zero frame.
Both the seed and desired outputs have 32 full extent occurrences and
a final 257-byte slice. Seed lookup uses the reader's occurrence map.
The target reuses two extents at different offsets, includes two new
nonzero frames and replaces eight previously nonzero extents and the
tail with verified zero bytes. The worker compares every output byte to
the source, then Python checks the digests and change positions. This is
a sink test after verification. Both buffers are held in memory at the
fixed fixture size. It measures no network or upstream synthesis savings.

| Mode | Operation |
|---|---|
| dense | Fill all fresh file bytes, including zeros. |
| fresh-sparse | Extend a fresh file to the exact length and skip only verified all-zero extents. |
| clone | Clone the base into a new private inode. Recheck all bytes. Reuse equal extents, overwrite differences and punch verified zeros. If clone is unsupported, reset to length zero and perform a full dense write. |
| copy-punch | Populate the private inode with an ordinary full copy first. Exercise changed writes and punching even where clone is unavailable. Charge the copy. |

Punch uses `PUNCH_HOLE | KEEP_SIZE`. Unsupported requests write explicit
zeros over old bytes. The fallback set comprises unsupported operation,
unknown ioctl, cross-device, unimplemented syscall and invalid argument
for these fixed requests. Log the actual errno. Other I/O errors stop
before publication. The zero criterion is direct byte comparison against
the complete verified interval. Neither a key, a length nor an old
directory entry suffices.

Each trial uses an existing old output plus a separate read-only base.
A cooperative advisory lock spans pin validation through publication.
Create an exclusive private inode, write it, fsync, compare all bytes and
recheck the base, observed destination, private name and handles. Replace
the destination atomically on the same filesystem and fsync its parent.
Cancellation is cooperative before replacement. Reconcile an unknown
outcome by checking the named file. No check protects against malicious
concurrent namespace changes after the last validation. No power-loss
guarantee follows from this process test.

Four rounds rotate the four modes through every position. Include every
sample, without warmup. Timing starts before lock and precondition checks,
ends after file and directory synchronization and descriptor closure,
and excludes worker export, fixture reset, final observer and layout
collection. Record CPU and wall nanoseconds and the duration of the
actual clone ioctl attempt. Report successful bytes submitted by this
sink, synchronized allocation as `st_blocks × 512`, Linux per-process
`write_bytes` and `cancelled_write_bytes` deltas where available, FIEMAP
extent counts and shared flags, and SEEK_DATA/SEEK_HOLE logical runs.
Keep these distinct. Device-level physical bytes are unknown. FIEMAP
counts can include shared blocks. Partial-block punching can retain a
physical block. No physical addresses are saved.

The negative controls inject partial unsupported and failed clone
operations, unavailable punching, cancellation, stale input, private
or destination mutation, collision and lock exclusion. Mutations use
disposable shadows. Fresh forked processes die by SIGKILL at seven
boundaries for clone, fresh-sparse and copy-punch. Require exact old or
new contents, expected private-name presence, an unchanged base and
released locks before the harness removes each private trial directory.
The caller's scratch parent and prior runs remain intact.
