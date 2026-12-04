# R1-C.3c.4b.5b — bounded Pack appearance

Status: ACCEPTED / INTEGRATED_PACK_APPEARANCE_ONLY (#566).
Refs #10 #133 #144. #565 accepted at ee5e9ab9d790eba63f634d5e207f18d3f113722e.
Three modes per suite and hosted architecture (12 observations):
absent control, exact valid Pack appearance, foreign valid PackId appearance.
Keep prepared Anchor/Ledger binding fixed. Independently set owner inode
to zero (no admitted owner, as in previous absence matrix) before first
snapshot; never assign ownership retroactively from appeared inode.
Reuse writable ext4, shared checkpoint and instability harness. First
snapshot must see exact ENOENT, no Pack fd or verifier; exact marker with
only Anchor/Ledger bytes, digest, inode and null verifier. Continuous
directory lease, no member FD, matching mount, exact pipes and checkpoint
after failed first open before second listing. Explicitly noncooperating
test-only supervisor creates exclusive staged file, fsync, rename into
private directory and sync directories; check staged inode and bytes.
Capture physical before/changed/after, unchanged history, exact expected
appearance and no unexpected names. Cold pages, fresh second actual verifier,
all seven successful pread64, retained 65536/314/EOF, checked closes.
Independent second snapshot diagnostic must report owned=false and expected
owner inode zero. Absent control has no verifier either phase, exact ENOENT
twice and PREPARED_PACK_MISSING; exact seven output files. Both appearances
must fail specifically at stability comparison with no normal result or
snapshot export; no fallback or adoption. Changed-to-after equality,
cleanup and acquired final contender. Existing gates remain unchanged by
default. Synthetic wrong absence, ownership, marker/pipe and inventory
controls; exact-head CI and independent original ZIP audit mandatory.
Out of scope within-verification mutations, ABA, arbitrary external writers,
power loss and recovery/publication. No production changes. Production DEFER.

Accepted #566 at cedcb2f7c8d93579beff03c652b31053b3cdd7f7, qualified tree
edd54c4cc70ff614d8cd18fe5c6b871fc39fdb80; 39 applicable workflows PASS,
independent audit and final acceptance 7388570321.
Next same-inode retained Pack instability. Production DEFER.
