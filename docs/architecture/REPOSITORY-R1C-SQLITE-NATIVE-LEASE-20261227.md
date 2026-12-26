# R1-C.3c.6c.9b.4 — SQLite native directory lease composition

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #607 accepted at 281a13bd279912004cf08554b60602d84be199f0;
76 applicable exact-head workflow IDs PASS, original dual ZIP audit
8105819627. Main CI 52022611743, CodeQL 52022611739, R0 52022611655
all PASS. Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_NATIVE_LEASE_COMPOSITION_ONLY.

Prior slices qualified the physical SQLite protected-ref baseline
(9b.1), `FULL`/`EXTRA` syscall ordering (9b.2), selective DB-page sync
EIO (9b.3a), preflushed rollback-journal header sync EIO (9b.3b),
restored file-set reconciliation (9b.3c.1), clean-image remount
(9b.3c.2), and ext4 internal-journal barrier EIO (9b.3d). This gate
qualifies composition of the unchanged `protected_ref_sqlite.py`
(`DELETE/FULL`) backend with a cooperative native Linux directory lease
(`flock(LOCK_EX|LOCK_NB)` / `flock(LOCK_SH|LOCK_NB)`) on GitHub-hosted
Linux x64 and ARM64. No production source, API, backend, prior runner,
prior oracle, or prior workflow changes.

Run all five scenarios on fresh isolated `private-*` directories inside
one disposable 16 MiB ext4 loop/UUID-bound linear mapper fixture
(`-b 4096 -m 0 -J size=4 -O ^fast_commit -e remount-ro
-E lazy_itable_init=0,lazy_journal_init=0`), verifying effective mount
policy (`barrier`, `data=ordered`, `errors=remount-ro`, `commit=600`,
no `discard`/`nobarrier`) and calling `assert_no_children` after every
scenario:

1. `leased-publish`: continuous `LOCK_EX|LOCK_NB` directory lease on a
   directory descriptor opened `O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC`
   enclosing `opA` (`g0 -> gA`, `MODEL_COMMITTED`). Verify at
   `CS_MARK:before-commit` via `/proc/<pid>/fd` and
   `/proc/<pid>/fdinfo` (`FLOCK ADVISORY WRITE`), plus blocked
   independent `ex` and `sh` contenders (`EAGAIN`, `opened_db=false`).
   Release worker, verify positive commit ordering and `lease_fd` close
   after `returned`, confirm post-exit `ex` contender succeeds, then run
   traced `reconcile-exact` (`HISTORICAL_COMMIT`) and `reconcile-changed`
   (`BINDING_CONFLICT`) under `LOCK_SH|LOCK_NB` with zero mutations.
2. `lease-busy`: controller holds `LOCK_EX` on `private-*`. Traced
   leased writer fails closed at `flock(LOCK_EX|LOCK_NB) = -1 EAGAIN`,
   returns `UNKNOWN / lease / EAGAIN`, never opens `resource.db` or
   `resource.db-journal`, and leaves DB bytes identical before/after.
3. `unleased-stale-fenced`: after leased `activate B` (epoch 2), an
   unleased stale writer (`owner=A, epoch=1, opA`, zero `flock` calls)
   is rejected by SQLite resource fencing with `STALE`, zero writes, and
   unchanged DB bytes.
4. `lease-gap-fenced`: owner `A` (epoch 1) acquires lease, runs
   `prepare gA`, releases lease; owner `B` acquires lease, runs
   `activate B` (epoch 2), releases lease; owner `A` acquires a fresh
   valid `LOCK_EX|LOCK_NB` lease and attempts `opA` (`epoch=1`). Holding
   a fresh OS `flock` never grants stale-epoch authority: SQLite rejects
   with `STALE`, zero writes, and unchanged DB bytes.
5. `leased-kill-before-commit`: owner `A` (epoch 1) acquires
   `LOCK_EX|LOCK_NB`, parks at `before-commit` (`/proc`
   `FLOCK ADVISORY WRITE`, `ex` and `sh` contenders blocked with
   `EAGAIN`, zero DB writes). Supervisor sends `SIGKILL` to the worker
   PID (`+++ killed by SIGKILL +++`), confirms zero orphan children,
   post-kill `ex` contender acquires `LOCK_EX|LOCK_NB`, `after-kill.db`
   equals `before.db`, isolated read-only copy reconciliation returns
   `UNKNOWN` (`sqlite_error=None`) without mutating the copy, and
   subsequent leased `activate B` succeeds (epoch 2, `operations=[]`).

Advisory local `flock` only; not distributed consensus, mandatory
kernel locking, authenticated principal, immutable Pack/Catalog
publication composition, dirty filesystem replay, power loss, device
persistence, or production authority. Require exact-head hosted CI and
independent original dual ZIP audit before acceptance.
Authority NONE / ACK UNKNOWN / Production DEFER.
