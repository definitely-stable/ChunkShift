# R1-C.3c.6c.9b.3a — native SQLite database sync EIO

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #600 accepted at 4e0b7ab9196edf26948f1ebda07c11cef6fe3e42;
71 applicable exact-head workflows PASS, original dual ZIP audit 7709716309.
Main push CI 49361532263, CodeQL 49361532188, R0 49361532284 all PASS.
Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_DATABASE_SYNC_EIO_ONLY.

SQLite 9b.2 observed page-zero writes in the actual small publication
transaction on both Linux ABIs. This gate asks whether a real kernel
writeback/sync EIO is surfaced by the unchanged DELETE/FULL protected-ref
backend as UNKNOWN. SQLITE_IOERR_FSYNC is an extended VFS synchronization
error, not a proof of rollback or noncommit. See sqlite.org/rescode.html,
sqlite.org/lang_transaction.html, sqlite.org/atomiccommit.html.
No synthetic SQLite/VFS error, strace injection, application retry or
production code change. Keep 9b.1 and 9b.2 exact-head gates.

Two fresh disposable 16 MiB ext4 loop/UUID-bound mapper fixtures per host
(Linux x64/ARM64): control and fault. Reuse accepted ownership checks,
normal filesystem-locking mapper transitions, mount policy and cleanup
from #521/#528. Only the test-owned mapper is formatted; no host-device
selection, no noflush/nolockfs, no global cache manipulation. Ext4 block
and SQLite page size 4096, initialized journal/inodes, errors=remount-ro,
commit=600, no fast_commit. Setup activates A and prepares gA; first
publication binds opA to g0/revision 0 and gA. Verify initial SQL state
and archive exact before DB. Independently validate FIEMAP covering offset
zero, ordinary allocated aligned extent (may cover several pages), and
physical page in the cleanly unmounted linear image. Remount linear
fixture and recheck initial state. No raw mounted access.

Trace real backend using existing before-commit hook; single worker
parks after ref/record update in memory. Confirm tracee/tracer identity,
exact worker argv, prefix markers, no DB writes/syncs yet, current
allocated extent, file/device and mapper ownership. Arm selective error
mapping on exactly the chosen 4 KiB block using normal live switch before
releasing worker; paired control stays linear. Confirm same extent again.
Ordinary suspend may flush journal data; no claim of journal fault timing.

Require journal sync before first DB write, successful complete DB
pwrite64 of selected page on same open DB fd, followed by first DB
fsync/fdatasync returning actual EIO. All earlier target I/O successful;
no missed or earlier error qualifies. SQLite must return exactly
SQLITE_IOERR_FSYNC / commit / UNKNOWN, no after-commit marker or application
retry. Preserve later internal rollback/cleanup calls without interpreting
them as evidence of recovery. Positive control must commit, unlink
journal in order, and match independent expected state. Full target trace
and park prefix, descriptor lifetimes, markers, reply, initial/parked/armed
FIEMAP bytes, mount context, tables, exact command and state verified.
After successful checked unmount archive full 16 MiB image per case and
verify chosen physical page equals initial bytes for fault, or positive
after DB bytes for control. No DB read under active fault, no remount after
fault, no recovery, repair or adoption. Restore table only unmounted.
Fail closed/quarantine on ambiguous transitions, mount or cleanup.
Physical image is post-unmount evidence, not a power-cut image.

Expected 4 native cases, 2 real EIO, 2 controls, 4 full backing images,
2 initial/parked/armed extent triples per ABI. Independent artifact
replay checks canonical manifest, identity, raw trace, geometry/table,
physical page, successful snapshots and strict nonclaims. Negative tests
cover wrong first failure, missing or short page write, missing journal
sync, wrong fd/errno, early mutation, missing marker, close, extent and
physical mismatch. Mandatory independent original dual ZIP audit and all
previous applicable workflows before merge. No power loss, media damage,
device persistence, journal/directory EIO, post-fault recovery, native
lease, authenticated owner, independent rollback or production authority.
Next: targeted journal failure and separately restored isolated recovery
experiments only after this capability gate is accepted and post-merge
CI PASS. Authority NONE / ACK UNKNOWN / Production DEFER.

## Checkpoint and cleanup review

Preserve complete strace lines at the park boundary; a blocking stdin read
may leave an unfinished non-target line. Require the complete successful
marker and replay the identical parsed prefix in the final trace. Admit
explicit ordinary SQLite descriptor-lock/flag operations only; reject FD
duplication and unknown descriptor controls. Archive the unmounted fault
image also on a failed experiment if the fault mapping remains active and
ownership/unmount are unambiguous. Never archive raw mounted storage.
