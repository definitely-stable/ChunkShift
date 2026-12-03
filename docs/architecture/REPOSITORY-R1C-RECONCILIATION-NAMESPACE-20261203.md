# R1-C.3c.3b.6 — namespace membership instability

Status: ACCEPTED / NAMESPACE_INSTABILITY_ONLY (#557).
Refs #10 #133 #144. #556 accepted at 0e71275d7484143081e22d1838523249862068d6; qualified tree 5d36abb135e9d65790b29f866221d3f8004a6664.
30 applicable workflows PASS; independent original audit #556 comment 7364915145.

Hosted-only disposable ext4 x64/ARM64. Start from the exact count-1
anchor/ledger pair. Same observer and deterministic first-snapshot
checkpoint. Control unchanged; three controlled negatives: remove the
anchor, remove the ledger, add the valid count-2 anchor-1.tmp. Test
supervisor deliberately bypasses the cooperative lease only in this
isolated fixture; never a legitimate concurrent writer. All surviving
members unchanged in bytes, inode and metadata. Exact relative open
ENOENT for missing members in second snapshot, not EIO and not retry;
exact bytes/EOF/close for present objects, including the new temporary
file. Same lease and supervisor-owned IPC, post-mutation cache receipts
for all present objects, checked closes, final acquired contender, no
orphan. Require refusal at unstable snapshot comparison, no output,
export or third snapshot. Archive before/changed/after membership,
metadata and exact bytes; after equals changed, not original. Old
first/second EIO and content/inode instability workflows remain intact.
Unknown names, multiple temps during the transition, directory rename
or ABA not in scope; no adversarial concurrency or recovery authority.
Exact-head CI and independent original ZIP audit required. Production DEFER.

Accepted at e278891c911ab3c417ae61970f00c9c74aeb5a97; 31 applicable workflows PASS; original audit #557 comment 7365888958. Next R1-C.3c.4a integrated Pack observation model.
