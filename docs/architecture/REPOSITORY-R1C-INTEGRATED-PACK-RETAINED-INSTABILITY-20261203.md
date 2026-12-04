# R1-C.3c.4b.5c — same-inode retained Pack instability

Status: ACCEPTED / INTEGRATED_PACK_RETAINED_INSTABILITY_ONLY (#567).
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

## First exact-head CI correction

Initial head 0511bc902304fbcfabef38696a10c969e0129aa1: all six jobs of
retained instability (47177452470), appearance (47177451928) and prior
instability (47177451783) failed at import, not physical execution. The
nested sorted generator used an assignment expression inside the iterable
expression of a comprehension, prohibited by Python's compiler. No new
physical evidence was produced. Replace nested comprehensions with explicit
loops, exact Decimal timestamp ordering and exactly one header before the
first retained read. Require the complete 4096-byte strace prefix (confirmed
in both original #566 archives), not merely 64 bytes. Add tests for reversed
trace map order, missing/duplicate/late header, truncated and corrupt prefix.
Compile all crash-lab Python sources without execution in the new workflow.
Prior strict gates and physical semantics are unchanged. Requalification
on fresh exact head required; no acceptance of the initial head.

Accepted #567 at 5f6c856f62080c495d843df8e8ad60e7dea1b3bc, qualified tree
924e7708b1e73b4a965acdc07dc8c213b2975a2d; 40 applicable workflows PASS,
independent archive audit and final acceptance 7398104736. Next retained
namespace detachment. Production DEFER.
