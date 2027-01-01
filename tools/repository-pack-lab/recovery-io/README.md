# Local recovery IO controls

These controls complement the [collection](../../../docs/architecture/REPOSITORY-COLLECTION-147.md)
and [managed ingest](../../../docs/architecture/REPOSITORY-MANAGED-INGEST-133.md) process-cut
matrices for #12 and #133. They use the actual PackLab worker, direct A, Fixed24 and private
local file paths. No test accepts a repository path.

## Portable filesystem failures

[RecoveryIoTests](../../../tests/ChunkShift.Repository.Tests/Collection/RecoveryIoTests.cs)
creates temporary two-ref stores. A checkpoint creates the test obstruction. The original
filesystem call then fails without a mocked exception.

* An occupied replacement index directory blocks no-replace installation after two new
  packs have moved. Recovery must return those two unpublished packs, preserve the
  competing directory and keep all selected bytes. A retry publishes successfully. The
  archive still protects every original pack during sweep.
* An occupied receipt path blocks exclusive creation after managed ingest moves a pack.
  The unexpected directory must survive recovery. Removing only that test obstruction
  reveals an unproven move. Repeating recovery and publishing the same keys again must
  preserve that orphan, its evidence and both readable refs.

Run the following command twice, substituting `net11.0` on the second run.

```sh
dotnet test tests/ChunkShift.Repository.Tests -c Release -f net10.0 -m:2 -p:UseSharedCompilation=false --disable-build-servers --filter 'FullyQualifiedName~RecoveryIoTests'
```

## Linux syscall error injection

From the repository root, with the pinned SDK, .NET 10 runtime, Python 3.14 and Linux strace
supporting path-filtered fault injection, run the following commands.

```sh
dotnet build tools/repository-pack-lab -c Release -m:2 -p:UseSharedCompilation=false --disable-build-servers
python3.14 -IB tools/repository-pack-lab/recovery-io/check.py
```

The script uses three fresh temporary directories and starts only the repository's fixed
`gc-probe` and `ingest-probe` commands. Each injection is restricted to a previously
observed exact path beneath that disposable store and a single syscall type in a test child.
It requires the probe's failure status and a matching strace `(INJECTED)` line with the exact
path, syscall and errno. Missing tracing support invalidates the run. There is no root
requirement, process attachment, disk filler, mount, device manipulation or global tuning.

| Operation | Exact target / simulated syscall error | Required observation and retry |
|---|---|---|
| Recover interrupted repack | Active job directory fsync, ENOSPC | Both replacement names returned before failed barrier, old and archive roots intact. Retry removes only this job. |
| Sweep after successful retry | Archive-only retained pack pread64, EIO | Scrub stops before any unlink. |
| Retry sweep | Second sorted victim unlink, EIO | First victim gone, second intact. Fresh sweep deletes one, then zero. |
| Managed orphan recovery | Unspent receipt pread64, EIO | No inventory change or proof consumption. |
| Managed orphan return | Private stage directory fsync, ENOSPC | Spent proof and returned pack agree. Retry reconciles the private source. |
| Separate managed orphan return | Active job directory fsync, ENOSPC | Proof spent but pack still public. Keep both indefinitely for inspection. |

The initial process cuts only establish deterministic pending work. Every recovery and
subsequent attempt opens a new store. The independent Python checks follow both named
refs through pins, generations, exact roots, direct index projections and verified frames.
They compare SHA-256 identities with known one-byte payloads, including multiplicity.
The .NET probes also reopen each selected graph and read every expected key.
The inventory oracle operates only on the tiny fixtures and grants no deletion authority.

The Linux errors are **injected syscall returns**. These checks cover error handling,
reachability and retry rules on a live filesystem. They cannot establish real media fault,
space exhaustion, torn-write, remount or power-loss durability. The occupied-name tests
exercise actual filesystem rejection separately. A surviving unproven pack requires
manual reconciliation and is excluded from automatic reclamation.
