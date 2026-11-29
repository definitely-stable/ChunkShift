# R1-C.2b.5d.1 — native directory fsync EIO capability

Status: ACCEPTED / DIRECTORY_SYSCALL_ONLY (#521). See integrated follow-up for exact-head evidence.
Refs #133 #144. #520 accepted at 9dd6dd9fb4fb7d804ea02e3576ff7bbc587e3243,
tree ebe0de3e7691e74919a5f88452b677d02b31383c equals qualified
b8691afc70ed91407780510c8bd0819a25b41b28. Twelve applicable workflows
PASS; integrated file fsync EIO 46164259810, 4/4.

## Rationale

A file fsync error is not a directory fsync error. On journaled ext4,
directory fsync can require a JBD2 transaction commit, so a failed
ordinary file payload block does not establish this boundary. This
first gate qualifies the actual NativeDirectoryBarrier on a disposable
journal-fault filesystem, before the full integrated preparation path.
No simulated native operations and no strace fault injection.

One new private 16 MiB loop image and UUID-bound mapper per hosted
Linux x64/ARM64 lane. Format only the proven owned mapping as ext4 with
4096-byte blocks, 4 MiB internal journal, fast_commit disabled,
initialized inode tables/journal, errors=remount-ro (never panic),
and mount with commit=600. Run positive exclusive empty file create
and real directory barrier, then clean unmount. Read only the unmounted
backing image with dumpe2fs/debugfs; require journal inode 8, exact
4 MiB size and up to four ordinary inline allocated extents with full
logical coverage and nonoverlapping bounded physical ranges, check raw
JBD2 magic at logical block zero. No guessing journal block IDs or
assuming arbitrary filesystem layouts. Record header and inode output.

Remount with linear mapping, confirm same private directory, then
normal filesystem-locking suspend/load/resume to an error target
covering only the identified internal journal. No noflush/nolockfs,
no raw mounted I/O, no modification of host storage. Long commit interval
reduces unrelated periodic commits but is not proof of causal ordering.
New exclusive entry must succeed; only subsequent directory fsync may
fail with errno 5. EROFS, early create/open failure or fsync success are
failed gates, not alternative PASS outcomes.

## Mount-policy preflight correction

Original #521 run 46196719287 failed on both ABIs before either syscall
experiment: findmnt did not satisfy the literal error/commit option check,
then cleanup reported an ambiguous mount. The original logs do not retain
the observed options. Linux ext4 _ext4_show_options suppresses an error
policy equal to the superblock default in normal mount listings; its
ext4_seq_options_show proc entry instead requests all effective options.
See https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/79c168e2aa957ed0054c93db17caba653b95e377/fs/ext4/super.c

Require explicit effective errors=remount-ro and commit=600 from the
device-bound /proc/fs/ext4/<kernel-block-name>/options, with no conflicting
visible options, and retain both observations separately for each mount.
Missing or conflicting effective policy, read-only/emergency/shutdown
state and wrong device identity fail closed. Archive initial superblock
offline. A successful mount command is recorded before policy checks;
cleanup independently verifies mapper UUID and mounted device before
ordinary unmount. An ambiguous command outcome remains quarantined.
No change to the fault model, actual syscall or managed lifecycle oracle.
New policy tests cover omitted defaults, conflicting/missing options,
unsafe error modes and read-only states.

## Exact-head hosted findings and extent correction

Run 46271096953 at 97b92d005464872346bfd9baa3b6f5497bdf611c passed
policy validation and positive native directory fsync on both ABIs;
both then rejected the actual journal layout before fault activation.
Original ZIPs 15313518828 (x64 SHA256
17ca69af21ddee77a91348dfeb0365a41257416294a8972752ee24c541202f02)
and 15313769790 (ARM64 SHA256
3854f7a0a145e30447e73652fc3c791e5b70397eac707be6628bef43e7171db0):
outer digest, ZIP CRC and all 17 internal SHA entries per archive verified.
Both list rw,nosuid,nodev,noexec,noatime,commit=600 and separately
effective errors=remount-ro, confirming the original diagnosis.
Both report journal inode 8, 4 MiB and exactly
(0-9):9-18, (10-24):20-34, (25-1023):292-1290.
The single-extent assumption was wrong; the actual inline geometry is
valid. Require at most four ordinary extents, exact ordered logical
coverage, equal lengths, nonoverlapping in-range physical blocks;
reject extent-tree metadata, unwritten extent markers and malformed
or incomplete maps. Map only validated physical journal sectors to
error targets, leaving all intervening sectors linear. Reassemble
archived journal bytes in logical order. Regression tests include the
observed map, physical order independence and adjacent coalescing.
No new syscall acceptance rule; requalification pending.

## Independent syscall and lifecycle oracle

Trace actual openat, close, fsync, fdatasync with strace -ff -ttt -yy.
Require exact path, successful O_CREAT|O_EXCL entry open and close,
O_DIRECTORY|O_RDONLY directory open, one fsync returning -1 EIO on
same directory fd and checked close. Positive control requires fsync 0.
No retries, unexpected target calls or ambiguous event order. Default
NativeDirectoryBarrier must report NativeDirectoryBarrierException
(operation fsync, domain errno, NativeError 5), FailedAfterOpenAttempt,
LastAttempted Flush, LastCompleted ValidateDirectory, ownership and
close attempted/confirmed. BarrierObserved forbidden on fault.

After child settles, observe rw/ro mount mode and unmount while fault
is still active. Restore linear only after checked unmount. Preserve
journal before/after bytes and image hashes; do not claim byte equality
or transaction causality from image hashes. Do not remount/replay/repair
aborted journal. Remove only UUID-bound mapper and owned loop; no
force/lazy cleanup, retain private fixture on ambiguous state.
Evidence includes exact HEAD, SDK/kernel/ABI, geometry, original syscall
traces, managed logs, journal bytes and SHA-256 manifest, 90-day retention.
Four negative oracle groups check geometry, ordering, errno and lifecycle.
Two intended native failures and two positive controls across ABIs.

## Scope and next gate

This is standalone NativeDirectoryBarrier on a synthetic journal fault,
not an integrated Pack preparation fault or proof of all journal
failure modes. Journal abort may cause early EROFS or cleanup failure;
require the specified witness and report failure honestly if different.
No claims of physical power loss, durable publication, or recovery.
Next if qualified: arm a directory/journal fault at the integrated
FlushParentDirectory boundary, preserve complete Pack witness, require
ReconciliationRequired with LastCompleted VerifyClosedObject and no
prepared receipt, and independently witness directory syscall.
If that requires additional metadata mutation or a test seam, document
its scope and do not infer ordinary fresh-file behavior. After focused
native gates, proceed to model-only durable intent/commit ledger rather
than indefinitely extending experiments. Production DEFER.

References:
- https://man7.org/linux/man-pages/man8/debugfs.8.html
- https://man7.org/linux/man-pages/man2/fsync.2.html
- https://docs.kernel.org/filesystems/ext4/journal.html
- https://man7.org/linux/man-pages/man8/dmsetup.8.html
