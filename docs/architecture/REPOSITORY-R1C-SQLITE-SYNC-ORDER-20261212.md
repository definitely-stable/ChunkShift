# R1-C.3c.6c.9b.2 — SQLite FULL/EXTRA I/O ordering

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry: #599 accepted at 6510c88d898c4b9640a54385c516275e97f0d408;
70 applicable exact-head workflow IDs PASS, original three ZIP audit
7648941796 / final guard 7649298795; main CI, CodeQL, R0 model 3/3 PASS.
Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope: SQLITE_FULL_EXTRA_IO_ORDERING_ONLY.

Use the actual #599 disposable protected-ref backend. The only candidate
change is an explicit keyword-only FULL/EXTRA connection setting with
strict allowlist and effective PRAGMA check; existing default FULL and
initialization unchanged. No production source, API, persisted format
or dependencies. SQLite is not Repository truth or selected backend.

SQLite documents EXTRA as FULL plus parent directory synchronization
after DELETE-mode rollback journal unlink. This is separate from any
earlier directory sync for creation of the rollback journal. Observe
actual Linux syscalls, not merely requested mode or simulated VFS calls.
References: https://www.sqlite.org/pragma.html#pragmasynchronous ,
https://www.sqlite.org/atomiccommit.html . Reuse the native observation
approach of #521/#522, but no fault injection, mount manipulation or
device access. Linux x64 and ARM64; Windows baseline #599 retained;
Windows native ordering is a separate question.

Fourteen paired fresh fixtures per host, 28 single traced workers,
12 commits and 16 nonmutating observations. Six commit scenarios:
first/same-owner/other-owner activation, preparation, first publication,
second publication in same epoch. Eight noncommit cases: stale epoch,
wrong ref, wrong revision, wrong candidate parent, duplicate op ID,
exact historical record, conflicting binding, absent record. Setup
outside trace in FULL; target operations use FULL/EXTRA, fresh copies
of equivalent logical states. Compare complete before/after state and
exact typed request against 9a plain-data oracle and independent SQL
snapshot projection. Noncommit snapshots must also be byte identical.
Both modes require DELETE, expected synchronous value and all prior
configuration checks.

Observe raw strace -ff -qq -yy with file/descriptor operations and
worker markers around actual backend BEGIN and COMMIT; one tracee per
case. Bind the initial successful execve to the exact worker path,
requested mode and command; reject additional execs. Verify target path and descriptor lifetimes, successful complete
writes, syncs and unlink, no ambiguous target operation or missing
marker. Last journal write precedes a journal sync before the first DB
write; last DB write precedes a DB sync before journal unlink; small
fixtures admit no cache spill before before-commit. Require exactly one
post-unlink directory sync for EXTRA before after-commit; none for FULL.
Earlier directory sync is recorded, not conflated with post-unlink sync.
Noncommit cases must not open a journal, write, sync or unlink targets.
Strict negative mutation tests cover missing sync, reordered sync,
wrong descriptor/path, failed sync/unlink, short write, unclosed FD,
missing marker, unexpected FULL extra sync and noncommit mutation.
Unsupported trace syntax or ordering fails closed, not alternate PASS.

Archive original single-worker trace, stdout/stderr, standalone raw
before/after DB images per case, full normalized events and counts,
SQLite source ID, runtime/strace identity, filesystem context, exact
HEAD and complete SHA-256 manifest. Replay raw evidence separately;
require independent audit of both original hosted ZIPs, all applicable
previous workflows unchanged and final exact base/head guard. Expected
two-host population: 56 observations, 112 DB images, 28 pairs,
24 commits and 12 post-unlink directory syncs in EXTRA.

Bounded successful syscall ordering only. Neither kernel/device
persistence nor power loss, native I/O error handling, independent
rollback, native lease lifetime, authenticated owner or complete
immutable generation verification is qualified. Next native I/O fault
qualification only after acceptance and post-merge gates; do not
assume EXTRA protects against arbitrary storage faults.
Authority NONE / ACK UNKNOWN / Production DEFER.

## Hosted failure correction (run 48961130053)

Exact HEAD 01f83946f8c0fe7462fa032a43c8cf8e2fc1ccf0 failed both lanes.
Original ZIPs retained: x64 artifact 16611880655, SHA256
18b4c09593a6f51ee53dfe8e9622163e28e64ac3ba0a9701b95bfc63c9084d68;
ARM64 artifact 16612001106, SHA256
1d150646eddc887940cf7f84cdee5f1a1871ad77d72f37cae57a27e289548387.
Outer digests and ZIP CRC verified. x64 completed all 28 target operations;
all 142 internal manifest digests match, but producer used pathlib component
order whereas auditor requires lexical relative POSIX names (cases.jsonl
must precede cases/). Fix producer only; retain exact byte manifest gate.
ARM64 stopped at first activation because real unlinkat used annotated
AT_FDCWD</home/runner/work/ChunkShift/ChunkShift>. Admit only the observed
absolute-path sentinel form and existing unannotated form, exact target
journal, flags zero and successful return. Reject other dirfds, relative
annotations, mismatched syscall signatures, wrong paths/flags and errors.
No change to the experiment population, transaction implementation or
sync ordering acceptance. Regression tests cover both defects. The x64
runner mount reported ext4 with nobarrier and data=writeback; this is
additional reason to retain device-persistence/power-loss nonclaims.
Fresh exact-head hosted qualification required; failed artifacts are not
acceptance evidence.
