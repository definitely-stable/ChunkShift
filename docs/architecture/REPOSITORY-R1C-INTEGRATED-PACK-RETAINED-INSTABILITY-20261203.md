# R1-C.3c.4b.5c — same-inode retained Pack instability

Status: IMPLEMENTED / QUALIFICATION PENDING / INTEGRATED_PACK_RETAINED_INSTABILITY_ONLY.
Refs #10 #133 #144. #566 accepted at cedcb2f7c8d93579beff03c652b31053b3cdd7f7.
Three modes per suite and hosted architecture (12 observations): no change,
valid PackId byte flip in place, metadata-only mtime change by exactly
minus one second with unchanged bytes. Same inode/size/mode/nlink.
Use existing writable ext4, retained checkpoint, shared mutation runner
and strict FD lifecycle. Park after successful original verifier has
closed inherited FD and exited, before observer retained seek/reread.
Only test-owned noncooperating supervisor mutates; keep original
Anchor/Ledger binding, lease and original retained Pack FD. Fsync mutation
and directory, capture before/changed/after, exact transition and cold
cache. No alias, original Pack FD remains live at checkpoint and release.
Full seven successful verifier reads; original verifier receipt matches
original bytes, actual first traced header and retained buffer prefix
match before and after respectively. Retained read 65536/314/EOF and
checked close, exact Pack changed during verification refusal before
second listing/reader; no result, no snapshot export. Positive control
completes both original snapshots. Changed-to-after equality, final
acquired contender and no surviving child. Metadata-only case isolates
stamp guard from digest mismatch; in-place case exercises both changed
bytes and stamp, not independent digest-comparator qualification.
Synthetic wrong stamp, inode, read, pipe, exit, buffer and refusal controls.
No replacement/unlink of open fd in this slice (separate deleted-dentry
trace identity contract needed). No ABA/power-loss claim, no production
changes. All earlier CI gates and original archive audit mandatory.
Production DEFER.
