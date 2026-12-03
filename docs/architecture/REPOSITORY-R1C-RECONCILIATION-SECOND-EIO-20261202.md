# R1-C.3c.3b.4 — native second-snapshot data read EIO

Status: ACCEPTED / SECOND_SNAPSHOT_EIO_ONLY (#555).
Refs #10 #133 #144. #554 accepted at 03eb62529fb9d25d804ec567802402bd8d9cd1f6; qualified tree 09af85f286f13c6ad241114c7ed01b26a50a8196.
28 applicable workflows PASS; independent original audit #554 comment 7354265906.

New hosted-only entrypoint calls the existing observer with a single
between-snapshots callback. Default observer CLI has no callback. First
snapshot must completely read and close both exact count-1 images, while
holding the same exclusive directory flock. Checkpoint is not a verdict;
its exact stdout pipe write and stdin release read must appear between the
two target syscall sequences in the same tracee. Supervisor checks PID,
TracerPid, process group, file identity, FDINFO, blocked independent
contender before and after the barrier; no inherited lease. Control uses
the same checkpoint, cold-page checks and no mapping change. Fault uses
ordinary filesystem-locking dm suspend/load/resume on the private clean
read-only noatime/noload ext4 mount, no noflush/nolockfs. Verify geometry
before and after transition, evict both pages, require nonresident mincore
before release. No supervisor reads of faulted data. Exact EIO in the
second snapshot on anchor or ledger, all first-snapshot bytes verified,
no retry/fallback/third snapshot, no result or exported image. Checked
reader/lease close and final acquired contender. Unmount under fault,
full backing images before/control/fault byte-identical by SHA256 and
independent audit; restore mapping unmounted, no remount after failure.
Ambiguous transition/cleanup fails closed. All prior gates retained;
default first-snapshot matrix unchanged in scope. Separate x64/ARM64
exact-head qualification and original ZIP audit required. No instability,
recovery, antirollback, publication or durability authority. Production DEFER.

## Checkpoint evidence hardening

Bind stdin/stdout to distinct supervisor-owned pipe inodes and verify
tracee /proc descriptor identity at checkpoint and release. Use one
bounded atomic marker write and one exact 64-byte-limit release read.
Require the exact complete sequence of observer stdout writes: marker
only for fault; marker then final result after lease close for control.
Reject extra output/command reads, wrong pipe or early result. No change
to default first-snapshot path or previous qualification gates.

Accepted at 5d91a9f49ba842e49f25ed1adcf1ccaa7d2f3ca4; 29 applicable workflows PASS, original audit #555 comment 7364599635. Next R1-C.3c.3b.5 unstable observation.
