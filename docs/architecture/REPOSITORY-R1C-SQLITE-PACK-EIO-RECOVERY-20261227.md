# R1-C.3c.6c.9b.8 — SQLite immutable Pack publication EIO and recovery

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #611 accepted at 181c09e7f395f5b3af41d6e49c0e7e68446ae71a;
80 applicable exact-head workflow runs PASS (1 skipped, 81 total;
175 job checks SUCCESS, 4 skipped, 179 total), original dual ZIP audit
8118374841. Main post-merge runs started on
181c09e7f395f5b3af41d6e49c0e7e68446ae71a (CI 52096827312,
CodeQL 52096827272, Repository R0 model 52096827306).
Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_PACK_PUBLICATION_EIO_RECOVERY_ONLY.

Prior slices qualified steady-state immutable Pack composition (9b.5,
#609), `SIGKILL` process cuts (9b.6, #610), and multi-generation
rotation (9b.7, #611). This final physical R1-C composition gate joins
real .NET `ExperimentalFilePreparation` and `RawPackReader` Packs
(`blake3`, `sha256`), cooperative Linux `flock` directory leases,
unchanged `protected_ref_sqlite.py` (`DELETE/FULL`), real kernel
`dm-error` EIO on the database page-0 sync during `publish opA`, clean
checked unmount, and isolated byte-exact clone remount with SQLite
hot-journal rollback and post-recovery `RawPackReader` verification.
No changes to `src/`, CrashLab C# probes, `protected_ref_sqlite.py`,
prior runners, prior oracles, or prior workflows.

Run two HashSuites (`blake3`, `sha256`) × two lanes (`control`,
`fault`) = 4 isolated 16 MiB ext4 cases per host (8 combined):

1. Native EIO phase: stage real .NET Pack `gA` and `gA.meta.json`,
   initialize `resource.db`, run leased `activate A` + `prepare gA`
   (`after_setup`), verify via kernel `FIEMAP` (multi-extent for Pack
   and meta) that DB page 0 (`target`) is strictly disjoint from every
   Pack and `gA.meta.json` extent, cleanly unmount, verify raw physical
   page 0, remount linear, park leased `publish opA` worker holding
   `LOCK_EX|LOCK_NB` at `before-commit`, run symmetric `switch_live`
   (`control`: linear-to-linear; `fault`: `dm-error` on DB page 0's 8
   sectors only), and release. `control` commits (`MODEL_COMMITTED`)
   and passes `pinned-read` (`LOCK_SH|LOCK_NB`). `fault` hits real
   kernel `fdatasync`/`fsync(db_fd) = -1 EIO` as the FIRST target
   error, returns `UNKNOWN / SQLITE_IOERR_FSYNC / commit`, releases
   `flock`, leaves hot `-journal`, and is cleanly unmounted before
   restoring the linear table.
2. Isolated clean-image clone remount (never mount original
   `unmounted.img`):
   - `control`: `initial-ro` (`losetup --read-only`, `ro,noload`):
     traced RO `reconcile(exact) == HISTORICAL_COMMIT`,
     `reconcile(changed) == BINDING_CONFLICT`, `RawPackReader` verifies
     mounted Pack, `clone.img` unchanged.
   - `fault`:
     - `initial-ro` (`losetup --read-only`, `ro,noload`): traced RO
       `reconcile(exact)` and `reconcile(changed)` both return
       `UNKNOWN / SQLITE_READONLY_ROLLBACK / connect` (RO journal
       inspection allowed, zero mutations), `RawPackReader` verifies
       mounted Pack, `clone.img` unchanged.
     - `engine-rw` (`rw`, normal barrier/ordered policy, no `dm-error`):
       traced leased (`LOCK_EX|LOCK_NB`) SQLite hot-journal rollback
       via unchanged `backend.connect(readonly=False)` + `SELECT` +
       `PRAGMA integrity_check` + `PRAGMA foreign_key_check` (1 journal
       sync, 6 DB 4 KiB page writes, 1 DB sync, 1 journal unlink),
       zero application mutation/retry; DB restored byte-for-byte to
       `before.db`; Pack and `gA.meta.json` unchanged and verified.
     - `final-ro` (`losetup --read-only`, `ro,noload`): traced RO
       `reconcile(exact)` and `reconcile(changed)` both return
       `UNKNOWN` with `sqlite_error=None`, `RawPackReader` verifies
       mounted Pack, `clone.img` unchanged.

Bounded local EIO and clean-image recovery composition only; not dirty
ext4 crash-journal replay, device persistence, power loss, GlobalIndex,
GC/repack deletion, distributed witness/consensus, authenticated
principal, or production authority. Require exact-head hosted CI and
independent original dual ZIP audit before acceptance.
Authority NONE / ACK UNKNOWN / Production DEFER.
