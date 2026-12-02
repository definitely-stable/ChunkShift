# R1-C.3c.3b.2 — physical observer negative admission

Status: ACCEPTED / OBSERVER_NEGATIVE_ONLY (#553).
Refs #10 #133 #144. #552 accepted at 9a7e9436e74629752e96f0647e3a17ec4fb6ec39; qualified tree 4e4312f131fe46b32bc2c7d4cc7110d7294af672.
26 applicable workflows PASS; independent original audit #552 comment 7348991373.

Separate disposable hosted ext4 matrix on Linux x64 and ARM64, unchanged
observer, Session, worker and all previous gates. Controlled fixtures are
not process-crash or storage-fault simulations. 20 cases per host: one
exact control, ten diagnostic shapes (missing anchor/ledger, residual
temp, corrupt/foreign anchor, corrupt/partial ledger, behind, ahead, tip
conflict), nine physical refusals (unknown name, two temp names, wrong
directory inode, actual held flock, symlink, hardlink, FIFO, oversized
anchor and ledger). Two temps with missing current keep the fixture within
the three-name enumeration bound, isolating ambiguity rejection.

Require precise verdict and bytes/inode receipts for completed observation;
exact exception class/message (native errno for lease and symlink), exit 1,
no stdout or image for physical refusal. Oversize rejected by bounded read
before model classification. Acquire holder lock independently of observer
and verify blocked contender before/after attempt. Final fresh contender
must acquire for all cases. Preserve pre/post bytes and no-follow metadata
(inode, type, link count, ownership, size, mtime, ctime), external peer for
link fixtures, observer images, raw stdout/stderr, hashes, child receipts
and cleanup. Compare full snapshots excluding atime, which reads may alter.
No repair, adoption, deletion or write admission. No syscall-level proof
of absence of transient writes; no hostile concurrent mutation claim.
Stable snapshot, readback EIO, native fault and restart gates remain separate.
Original ZIP audit on both architectures and all applicable exact-head
workflows required before acceptance. Production DEFER; authority NONE.

Accepted at da23bc09c1417f8b00be30b240cd0ab34df83c4f; 27 applicable workflows PASS. Independent original audit #553 comment 7351821477. Next R1-C.3c.3b.3 native observer data-block read EIO.
