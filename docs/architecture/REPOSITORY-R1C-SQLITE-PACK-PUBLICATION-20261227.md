# R1-C.3c.6c.9b.5 — SQLite immutable Pack publication composition

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #608 accepted at 87655ce6ededbed3e3f8a5f82125f96ff7a18ad9;
77 applicable exact-head workflow IDs PASS, original dual ZIP audit
8106687535. Main CI 52027100305, CodeQL 52027100286, R0 52027100249
all PASS. Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_IMMUTABLE_PACK_PUBLICATION_ONLY.

Prior slices qualified the physical SQLite protected-ref baseline
(9b.1), `FULL`/`EXTRA` ordering (9b.2), selective DB-page sync EIO
(9b.3a), preflushed rollback-journal header sync EIO (9b.3b), restored
file-set reconciliation (9b.3c.1), clean-image remount (9b.3c.2), ext4
internal-journal barrier EIO (9b.3d), and cooperative native Linux
directory leases (9b.4). This gate composes real .NET
`ExperimentalFilePreparation` and `RawPackReader` immutable Packs
(`blake3` and `sha256`) with unchanged `protected_ref_sqlite.py`
(`DELETE/FULL`) and cooperative `flock` directory leases on
GitHub-hosted Linux x64 and ARM64. No changes to `src/`, CrashLab C#
probes, prior runners, prior oracles, or prior workflows.

Run five scenarios × two HashSuites (`blake3`, `sha256`) = 10 isolated
cases per host (20 combined) on a fresh disposable 16 MiB ext4
loop/UUID-bound linear fixture using unchanged
`ChunkShift.Repository.CrashLab` (`integrated-fixture`,
`integrated-build`, `integrated-inspect`), `protected_ref_sqlite.py`,
and `flock` directory leases:

1. `publish-verified`: stage Pack via real .NET
   `ExperimentalFilePreparation` (`integrated-build ... none`), write
   and `fsync` canonical `gA.meta.json` plus `fsync(objects/)`; under
   `LOCK_EX|LOCK_NB` lease verify Pack via real .NET `RawPackReader`
   (`integrated-inspect`), execute `prepare gA` (`PREPARED`) and
   `publish opA` (`MODEL_COMMITTED`, `ref=gA, revision=1`), and release
   the lease. An independent `LOCK_SH|LOCK_NB` reader reads active
   `ref=gA`, re-verifies the Pack via `RawPackReader` (`accepted=true`,
   exact `pack_digest`), and verifies RO `reconcile-exact`
   (`HISTORICAL_COMMIT`) and `reconcile-changed` (`BINDING_CONFLICT`)
   with zero mutations.
2. `reject-missing-pack`: `gA.meta.json` present without Pack file.
   Leased worker fails closed (`REJECTED_PACK_MISSING`) before opening
   or mutating `resource.db`; `before.db == after.db`,
   `ref=g0, revision=0, prepared=[], operations=[]`.
3. `reject-corrupt-pack`: one payload byte flipped inside the staged
   Pack (`65850` B preserved). Real .NET `RawPackReader` returns
   `accepted=false`; leased worker fails closed
   (`REJECTED_PACK_INVALID`) before opening or mutating `resource.db`;
   `before.db == after.db`.
4. `reject-digest-mismatch`: valid staged Pack (`RawPackReader` returns
   `accepted=true`) paired with a 1-hex-char altered `pack_digest` in
   `gA.meta.json`. Leased worker fails closed
   (`REJECTED_BINDING_MISMATCH`) before opening or mutating
   `resource.db`; `before.db == after.db`.
5. `stale-owner-after-pack-verified`: valid staged and verified Pack,
   leased `prepare gA` at epoch 1, then leased `activate B` (epoch 2).
   Stale owner `A` (`epoch=1`) acquires a fresh `LOCK_EX|LOCK_NB`
   lease, passes `RawPackReader` verification, and is still rejected by
   SQLite resource fencing with `STALE`; `before.db == after.db`,
   `epoch=2, owner=B, ref=g0, operations=[]`, and the orphan Pack stays
   preserved byte-for-byte (never auto-deleted).

Single-process `strace -qq -yy -s 256` (without `-ff`) tracks worker
target syscalls while keeping child `dotnet` syscalls outside the
worker trace. `assert_no_children` runs after every scenario.

Bounded local composition only; not GlobalIndex/Catalog rebuild,
GC/repack retirement, multi-pack ingestion, dirty ext4 replay, device
persistence, power loss, distributed witness/consensus, authenticated
principal, or production authority. Require exact-head hosted CI and
independent original dual ZIP audit before acceptance.
Authority NONE / ACK UNKNOWN / Production DEFER.
