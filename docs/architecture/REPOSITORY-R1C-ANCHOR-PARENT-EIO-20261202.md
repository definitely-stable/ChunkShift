# R1-C.3c.2c.3b — native anchor parent directory fsync journal EIO

Status: ACCEPTED / PARENT_JOURNAL_EIO_ONLY (#550).
Refs #10 #133 #144. #549 ACCEPTED at df501eefb716515bcd807bc8ee8aa5da6bd1b741; exact tree 24af363e6de94a480856bd9226ad58305e95bfc3.
Original qualification run 46890774450, 24 applicable workflows PASS;
independent evidence audit #549 comment 7347302979.

## Contract

Reuse the accepted isolated hosted-only journal EIO fixture, shared controller
and strict trace oracle. Separate workflow, manifest and acceptance record.
No changes to Session, ledger worker, public API, formats or production code.

Advance from acknowledged genesis, obtain live ledger append receipt,
complete temporary write/fsync/close/readback and current recheck. Park at
the existing before-install hook with stage REPLACE_CURRENT, before the
rename. Observe exact prior/current, temporary and ledger bytes and distinct
prior/temporary inode identities under the shared lease. The fault is limited
to the existing internal-journal test fixture. A later fault boundary after
rename is not used because normal filesystem-locking suspend can flush the
rename metadata and invalidate the target experiment.

Control: successful install, directory fsync, exact final readbacks and ACK.
Fault: actual successful temp fsync and rename; exactly one directory fsync
returns EIO on the operation parent fd; checked closes, no later readback
within Session, no ACK, no retry, poisoned session reuse rejected.
Post-operation observation only: current is proposed count-1 record with
the former temporary inode, no temporary name, exact 192-byte ledger.
Archive original prior/temp/current/ledger images, inode and lease receipts,
controller trace, journal images, and exact-head hashes. Require no unknown
children, checked cleanup, no remount/replay/repair of the failed image.

Earlier failure, EROFS, unexpectedly successful parent barrier or ambiguous
cleanup are FAIL, not evidence of this boundary. A fault result with visible
new anchor does not imply a durable commit. Production DEFER. No recovery,
antirollback, power-loss or publication authority. Fresh Linux x64 and ARM64
native qualification, all applicable regression gates including #549, and
independent artifact audit required before acceptance.

## Acceptance (2026-12-02)

Accepted at 6d2ae9d7fc65423d5d06c0452edf426641dde76a, exact qualified head e0a90a9ac26fdaaecb73e76c60517e4aaffe4bd1.
25 applicable workflows PASS. Independent original evidence audit #550 comment
7348124104. Production DEFER. Next integrated read-only observation model;
remaining native fault gates and concrete recovery authority are separate.
