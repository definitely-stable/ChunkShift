# R1-C.3c.6c.9b.3c.1 — restored SQLite file-set reconciliation

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #603 accepted at e1589a458fce95651a37ea227476351204bfdc97;
73 applicable exact-head workflow IDs PASS, original dual ZIP audit 7739552088.
Main CI 49572233006, CodeQL 49572232888, R0 model 49572232894 all PASS.
Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_RESTORED_FILESET_RECONCILIATION_ONLY.

Reproduce #602 and #603 native cases with the unchanged accepted runners
on each Linux ABI. No dependency on expiring Actions artifacts. Both
control/fault cases from each runner retained in full with native audit
replay. Original unmounted images are never mounted, repaired or opened
via SQLite. Extract actual root/private directory, inode and depth-zero
extent data with a narrow read-only parser of the locked ext4 geometry;
verify allocation and namespace, disjoint mapped blocks and exact DB
bytes against before/after snapshots and prior FIEMAP observations.
Compare each file with read-only debugfs dump. No universal ext4 parser
or metadata CRC qualification. Verify retained #602 fault journal's
complete six original pages and nonce checksums; #603 has no journal.
Bind file set to image SHA256, UUID, source label, per-file digest and
extent map. Strict in-process provenance (not authenticated origin).
Reject missing/extra/altered file and wrong origin before SQLite. Never
infer distinguishability of byte-identical copies from content alone.

Fresh separate copies for all read-only probes. Actual backend
reconcile exact opA and changed owner binding on all four sources.
Expected #602 fault SQLITE_READONLY_ROLLBACK / connect / UNKNOWN, both
bindings; #603 fault absent UNKNOWN; controls HISTORICAL_COMMIT for
exact and BINDING_CONFLICT for changed. No immutable=1 bypass.
Read-only copies must have exact byte and namespace equality, no target
writes, sync, truncate, unlink. Separately authorize SQLite writable
engine reopen of a fresh #602 hot-journal file-set copy, using unchanged
backend connection then SELECT and integrity/FK checks, no application
transaction or publication/retry. Require six native rollback page
writes, DB sync and journal unlink, full DB bytes and independent SQL
state equal original. Subsequent exact/changed read-only reconcile on
separate copies of the observed recovered file set must remain UNKNOWN
without storage error. This is bounded file-set observation, not
filesystem remount/replay, general recovery or permission to retry.

Capture raw single-process strace, worker markers, argv, path and FD
lifetimes, complete before/after file-set bytes, reply, source and derived
provenance, physical images, runtime, exact-head and canonical manifest.
Replay native audits and full reopen evidence independently; preserve
all earlier workflow gates. Negative tests for provenance, journal
framing, missing/misordered writes/syncs, FD and read-only mutation.
Per ABI 4 native cases, 6 ext4 images (96 MiB), 11 reopen probes
(8 initial RO, 1 engine reopen, 2 recovered RO), 21 rejection
controls (18 per-source before probes, 3 cross-source). Total 8 native
cases, 12 images, 22 reopen probes, 42 rejection controls. All applicable exact-head CI and independent original dual ZIP
audit required. Unexpected engine behavior fails closed, not alternate
PASS. Native faults only from accepted private fixture helpers; no host
filesystem fault, no raw mounted access, no recovery under error mapping.

References: https://www.sqlite.org/lockingv3.html ;
https://www.sqlite.org/rescode.html ; https://www.sqlite.org/howtocorrupt.html ;
https://man7.org/linux/man-pages/man8/debugfs.8.html .
No device persistence, power loss, arbitrary post-fault recovery,
directory EIO, native lease, authenticated principal or production claim.
Authority NONE / ACK UNKNOWN / Production DEFER.

## Source-review tightening

Require hot-journal sync before the six engine replay page writes.
Bind the 256 visible bytes of every DB rollback pwrite to its exact
original page; full output bytes must independently match. Repeat all
admission rejection controls in the artifact auditor, preserve their
names, and use actual different fixture file sets for three cross-source
controls, including byte-identical DB with different recorded origin.
These are trusted provenance checks, not authentication. Original
source admission is completed before each probe; cross-source controls
never invoke SQLite.
