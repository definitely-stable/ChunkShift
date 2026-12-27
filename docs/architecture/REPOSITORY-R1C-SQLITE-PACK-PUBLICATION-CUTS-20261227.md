# R1-C.3c.6c.9b.6 — SQLite immutable Pack publication process cuts

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #609 accepted at 0c4e347109105d63f061a4aaf7c4841a3bd1e079;
78 applicable exact-head workflow runs PASS (1 skipped, 79 total;
171 job checks SUCCESS, 4 skipped, 175 total), original dual ZIP audit
8107499730. Main post-merge runs started on
0c4e347109105d63f061a4aaf7c4841a3bd1e079 (CI 52031576728,
CodeQL 52031576721, Repository R0 model 52031576733).
Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_PACK_PUBLICATION_CUTS_ONLY.

Prior slice 9b.5 (#609) qualified steady-state composition of real .NET
`ExperimentalFilePreparation` and `RawPackReader` immutable Packs
(`blake3` and `sha256`) with unchanged `protected_ref_sqlite.py`
(`DELETE/FULL`) and cooperative Linux `flock` directory leases on
GitHub-hosted Linux x64 and ARM64. This gate qualifies real `SIGKILL`
process cuts across that composed publication path, including unknown
post-commit ACK and fenced stale-owner retry after takeover. No changes
to `src/`, CrashLab C# probes, `protected_ref_sqlite.py`, prior runners,
prior oracles, or prior workflows.

Run four scenarios × two HashSuites (`blake3`, `sha256`) = 8 isolated
cases per host (16 combined) on a fresh disposable 16 MiB ext4
loop/UUID-bound linear fixture using unchanged
`ChunkShift.Repository.CrashLab` (`integrated-fixture`,
`integrated-build`, `integrated-inspect`), `protected_ref_sqlite.py`,
and `flock` directory leases:

1. `cut-before-prepare-commit`: Pack staged via real .NET
   `ExperimentalFilePreparation` and `gA.meta.json` fsynced; under
   `LOCK_EX|LOCK_NB` lease the worker verifies the Pack via real .NET
   `RawPackReader` (`integrated-inspect`), enters `prepare gA`, and
   parks at `before-commit` holding the exclusive lease (verified via
   `/proc/<pid>/fdinfo/<fd>`, `contend-ex-during=False`, and
   `contend-sh-during=False`). Supervisor sends real `SIGKILL` to the
   traced worker PID. Post-kill: `assert_no_children`,
   `contend-ex-after=True` (kernel released `flock`),
   `after.db == before.db` (`after_activate_a`), no `-journal`, RO
   `reconcile(opA) == UNKNOWN`, and orphan Pack remains untouched
   (`orphan-pack.json`) and valid via `RawPackReader`
   (`post-inspect.json`).
2. `cut-before-publish-commit`: after leased `prepare gA`
   (`after_setup`), worker acquires `LOCK_EX|LOCK_NB`, verifies the
   Pack via `RawPackReader`, executes `publish opA` past `after-ref`
   and `after-record`, and parks at `before-commit` holding the lease.
   Lock verified, `SIGKILL`. Post-kill: `contend-ex-after=True`,
   `after.db == before.db` (`after_setup`), no `-journal`, RO
   `reconcile(opA) == UNKNOWN`, and staged Pack remains untouched and
   valid via `RawPackReader`.
3. `cut-after-publish-before-ack`: after leased `prepare gA`, worker
   executes `publish opA` through `COMMIT` (`write` db, `sync` db, and
   `unlink` journal = 0) and parks at `after-commit` BEFORE emitting
   `publish-returned`, `lease-released`, or any JSON reply. Lock
   verified, `SIGKILL`. Worker stdout has NO ACK/reply (real unknown
   outcome). Post-kill: `contend-ex-after=True`, `after.db` matches
   `after_publish` (`ref=gA, revision=1`), no `-journal`, independent
   `LOCK_SH|LOCK_NB` `pinned-read` worker reads active `ref=gA` and
   re-verifies the Pack via `RawPackReader` (`O_RDONLY`, zero DB
   mutation), RO `reconcile-exact == HISTORICAL_COMMIT`,
   `reconcile-changed == BINDING_CONFLICT`, DB unchanged.
4. `takeover-fences-killed-owner-retry`: worker `(A, epoch=1)` is
   killed at `before-commit` of `publish opA` holding the lease;
   `contend-ex-after=True`; leased `ACTIVATE_B` takes over
   (`epoch=2, owner=B`, `after-takeover.db` == `after_gap_setup`); a
   fresh `stale-retry` worker claiming `(A, epoch=1)` acquires
   `LOCK_EX|LOCK_NB`, verifies the Pack (`retry/inspect.json`
   `accepted=true`), and is fenced by SQLite with `STALE` and zero DB
   mutation. `after.db == after-takeover.db`, RO
   `reconcile(opA) == UNKNOWN`, orphan Pack untouched and valid via
   `RawPackReader`.

Single-process `strace -qq -yy -s 256` (without `-ff`) traces only the
worker PID, keeping child `dotnet` syscalls outside the worker trace.
`enable_subreaper()` is activated only after `dotnet build`, fixture
generation, `mkfs.ext4`, mount, and `chown`. `assert_no_children` runs
after every killed and retry worker.

Bounded local process-cut composition only; not GlobalIndex/Catalog
rebuild, GC/repack retirement, multi-pack ingestion, dirty ext4 replay,
device persistence, power loss, distributed witness/consensus,
authenticated principal, or production authority. Require exact-head
hosted CI and independent original dual ZIP audit before acceptance.
Authority NONE / ACK UNKNOWN / Production DEFER.
