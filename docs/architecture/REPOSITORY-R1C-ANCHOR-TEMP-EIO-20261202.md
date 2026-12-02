# R1-C.3c.2c.3a — native anchor temporary file fsync journal EIO

Status: IMPLEMENTED / QUALIFICATION PENDING / TEMP_JOURNAL_EIO_ONLY.
Refs #10 #133 #144. #548 accepted 02e669bc213b7238307f1c572186f2d8f7fb4db5; 23 applicable workflows
PASS, original independent audit in #548 comment 7345998773.

New exclusive temporary file has delayed allocation on qualified ext4;
a stable pre-fsync data extent cannot be assumed. Normal dm suspend may
flush dirty pages. Do NOT preallocate/overwrite or sync the new temp merely
to manufacture a selective data-block failure. First qualify a narrower
internal-journal fault using existing qualified journal mapping and normal
filesystem-locking suspend. No claim of data-block selective EIO.

Control and fault per hosted Linux x64/ARM64; fresh virgin namespaces,
actual genesis ACK then count-1 live ledger append receipt. Park at
CREATE_TEMP before open (after CHECK_CURRENT), prove current genesis
and 192-byte ledger, lease identity and blocked contender.
Fault only journal sectors identified by offline debugfs/dumpe2fs; arm
after ledger receipt, before create, no dirty temp during suspend.
Real O_EXCL create and successful 160-byte write must precede native
fsync returning EIO on same writer fd. strace controller PID, exact
fd identity, checked close, no retry, no rename/parent barrier/ACK.
Reject EROFS, earlier failure, unexpected success or ambiguous cleanup.
Faulted Session stays poisoned; same-session reuse rejected without ledger
command; worker closes and lease released. Actual prior/current anchor and
ledger images read-only; fault temp metadata only, not fault temp bytes.
Retain journal before/after, exact mapping, receipts and traces; unmount
under fault before restoring mapping; no remount, replay or repair.
Control must complete first advance normally. No recovery, antirollback,
power loss or publication authority. Fresh exact-head qualification and
independent artifact audit required. Native fault may differ by kernel;
fail closed if exact EIO at FLUSH_TEMP cannot be reproduced.
Production DEFER.
