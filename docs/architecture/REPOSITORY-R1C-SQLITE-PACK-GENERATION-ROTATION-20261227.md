# R1-C.3c.6c.9b.7 — SQLite immutable Pack generation rotation

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #610 accepted at fb40269649212edc30bcbf7e2a59a36213110c3d;
79 applicable exact-head workflow runs PASS (1 skipped, 80 total;
173 job checks SUCCESS, 4 skipped, 177 total), original dual ZIP audit
8117431486. Main post-merge runs started on
fb40269649212edc30bcbf7e2a59a36213110c3d (CI 52091251873,
CodeQL 52091251865, Repository R0 model 52091251919).
Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_PACK_GENERATION_ROTATION_ONLY.

Prior slices qualified steady-state immutable Pack publication (9b.5,
#609) and single-generation `SIGKILL` process cuts (9b.6, #610). This
gate qualifies multi-generation immutable Pack rotation (`g0 -> gA -> gB`,
revisions `0 -> 1 -> 2`) using two distinct real .NET Packs (`gA` and
`gB`, distinct opaque 256-bit `PackId` and `PackDigest`) per HashSuite
(`blake3`, `sha256`), unchanged `protected_ref_sqlite.py` (`DELETE/FULL`),
and cooperative Linux `flock` directory leases. No changes to `src/`,
CrashLab C# probes, `protected_ref_sqlite.py`, prior runners, prior
oracles, or prior workflows.

Run four scenarios × two HashSuites (`blake3`, `sha256`) = 8 isolated
cases per host (16 combined) on a fresh disposable 16 MiB ext4
loop/UUID-bound linear fixture using `objects/gA/...` and
`objects/gB/...` layouts:

1. `pinned-reader-blocks-rotation`: after publishing `gA` (`opA`,
   `ref=gA, revision=1`) and staging `gB`, a traced `pinned-read-park`
   worker holds `LOCK_SH|LOCK_NB` (verified via `/proc/<pid>/fdinfo`
   `FLOCK ADVISORY READ`). While parked, a concurrent `LOCK_SH|LOCK_NB`
   contender succeeds (`acquired=true, errno=0`) while a traced
   `blocked-writer` attempting `LOCK_EX|LOCK_NB` fails closed with
   `EAGAIN` without opening or mutating `resource.db`. After the reader
   releases cleanly (`PINNED_OK`), `rotate-gB` acquires
   `LOCK_EX|LOCK_NB`, verifies `gB` via `RawPackReader`, and commits
   `prepare gB` + `publish opB` (`ref=gB, revision=2`). Post-rotation
   RO `pinned-read-gB` verifies `gB`, both `gA` and `gB` Packs remain
   intact and `RawPackReader`-valid, and RO reconciliation confirms
   `opA`/`opB` `HISTORICAL_COMMIT` and changed bindings `BINDING_CONFLICT`.
2. `cross-epoch-rotation-after-takeover`: after owner `A` (`epoch=1`)
   publishes `gA`, owner `B` takes over via leased `ACTIVATE_B`
   (`epoch=2, owner=B`). A traced `stale-A-rotate` worker claiming
   `(A, epoch=1)` verifies `gB` and is fenced with `STALE` and zero DB
   writes before `CONFLICT`/`INCOMPLETE_OR_REUSED` checks. Owner `B`
   then rotates `gB` (`opB`, `ref=gB, revision=2, owner=B, epoch=2`).
   Post-rotation `pinned-read-gB`, RO reconciliation for both epochs,
   and intact `gA`/`gB` Packs are verified.
3. `conflict-and-reuse-guards`: with `gA` active and `gB` prepared,
   three traced `LOCK_EX|LOCK_NB` guard workers verify Packs and are
   rejected with zero DB writes: `guard-conflict` (`CONFLICT`),
   `guard-reuse` (`INCOMPLETE_OR_REUSED`), and
   `guard-reconcile-required` (`RECONCILE_REQUIRED`).
4. `cut-during-gB-rotation-preserves-gA`: with `gA` active and `gB`
   prepared, a traced `cut-before-gB-commit` worker holding
   `LOCK_EX|LOCK_NB` is killed with real `SIGKILL` at `before-commit`
   of `publish opB`. Post-kill: `assert_no_children`,
   `contend-ex-after=True`, `after.db == after-prep.db` (`ref=gA,
   revision=1`), `pinned-read-gA` reads and verifies active `gA`
   cleanly (`PINNED_OK`), RO `reconcile(opA) == HISTORICAL_COMMIT`,
   `reconcile(opB) == UNKNOWN`, and both `gA` and orphan `gB` Packs
   remain intact and `RawPackReader`-valid.

Bounded local multi-generation rotation composition only; not
GlobalIndex/Catalog rebuild, GC/repack deletion, dirty ext4 replay,
device persistence, power loss, distributed witness/consensus,
authenticated principal, or production authority. Require exact-head
hosted CI and independent original dual ZIP audit before acceptance.
Authority NONE / ACK UNKNOWN / Production DEFER.
