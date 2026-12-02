# R1-C.3c.3b.1 — fresh read-only process observation

Status: ACCEPTED / PROCESS_OBSERVATION_ONLY (#552).
Refs #10 #133 #144. #551 accepted at d668894e2a626faa64b5c7e8d60d72ca67dce71c; qualified tree 7d2583aad88fec1a484c86db5d34147c33115e37.
17 applicable workflows PASS; original R0 run 46900064936 59/59 per OS.

Separate hosted Linux x64/ARM64 matrix reuses all six existing bootstrap
and first-advance process cuts; unchanged Session, worker, cut supervision,
oracle and original image checks. After both processes exit and previous
lease releases, execute a fresh process with no inherited lease. Acquire
nonblocking exclusive flock on the same existing directory inode, witness
CLOEXEC and an independent blocked contender; no allocation or reopen for
writing. Read bounded regular single-link same-device objects relative to
the held directory, enumerate at most three known names, reject unknown
or multiple temp names. Repeat exact snapshot including inode, compare
stable directory identity, classify without trusting observed anchor, save
actual images and compare to original cut images. Checked close and fresh
contender acquisition; no unexpected children. No mutation of namespace
by observer; incidental filesystem atime is not a byte-level persistence
claim. Existing harness cleanup unchanged. No remount or power-loss claim.

Expected bootstrap/advance preinstall MISSING_ANCHOR/RESIDUAL_TEMP;
four later cuts EXACT_OBSERVED_ONLY with no target ACK. Independent receipt
oracle tests reject wrong verdict, authority, inode, image, lease or prior
cut outcome. Archive all original and fresh images, receipts and hashes,
both hosts exact-head gate and independent original ZIP audit before ACCEPT.
No production, recovery, repair, adoption, publication, antirollback,
native readback-error qualification or authority. Production DEFER.
Next: expand physical observer negatives and native readback separately.

Accepted at 9a7e9436e74629752e96f0647e3a17ec4fb6ec39; 26 applicable workflows PASS. Independent original audit #552 comment 7348991373. Next R1-C.3c.3b.2 physical observer negative admission.
