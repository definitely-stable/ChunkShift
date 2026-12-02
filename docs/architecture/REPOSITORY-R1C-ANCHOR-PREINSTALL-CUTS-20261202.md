# R1-C.3c.2c.2a — native anchor pre-install process cuts

Status: ACCEPTED / PREINSTALL_PROCESS_ONLY (#546).
Refs #10 #133 #144. #533 accepted 0dd22474350729995ea88bbff013b16311251b03; exact qualified head
b98e241a51499c6f98b55cc80a495e16ca2bf612, 20 applicable workflows PASS.
Original run 46857218952 independently audited both ZIPs, 84 inner hashes,
16 no-child boundary receipts, six scenarios, 12 actual images, ten SIGKILL
and two idle EOF exits. Tree f4216e1ba6d9a3663e3dde590448d82fe4c9616e.

## Scope

Qualify the first anchor-specific native process cut at the existing
before-install hook, AFTER live ledger receipt, temp write/fsync/close,
exact readback and current recheck, BEFORE renameat2 NOREPLACE or renameat.
Do not add production code or modify Session/worker/hook semantics.
Existing mount/build/subreaper harness shared with unchanged lease matrix;
fresh regression qualification required. Linux x64 and ARM64 hosted only.

| Case | Current anchor | Temporary anchor | Ledger |
| --- | --- | --- | --- |
| Bootstrap before install | absent | genesis (160 B) | empty |
| First advance before install | genesis (160 B) | count 1 (160 B) | frame 1 (192 B) |

Fresh virgin namespace each case; advance establishes genesis with live ACK
first. Validate locked ordered completed stages and exact ledger receipt;
controller parks before native install, not after, with no target ACK.
Observe inherited lease and CLOEXEC, independent contender blocked, kill
controller via pidfd, worker exits zero on EOF, reap both, contender acquires.
Exact read-only post-exit images and file inventory, no extra names; reject
reallocation, strict no-child checks, no mutating reopen, no repair.
Archive original marker, fdinfo, contender receipts, child boundaries, exact
binary images and hashes. Four cases total, four SIGKILL and four EOF exits,
three oracle methods per ABI. Independent artifact audit before acceptance.

This is NOT a power-loss proof, recovery authority, restart/commit, or
antirollback. Temp validity is not authorization to install it. Next
after-install/before-parent-flush and after-parent-flush/before-ACK cuts
require separate qualification, then targeted real EIO and reconciliation.
Production DEFER.

Final qualification: exact 05155a94a4444702a9a6d84e949f37ce94e4d300; 21 applicable workflows PASS, original native run 46863885053 and lease regression 46863884836 PASS. Original artifacts independently audited in #546 comment 7342974381; final acceptance comment 7345247822. Squash 325b35f3b294e3473cccb5c778d30a1a48ca98d7 exact tree 9944d8b1c3670a4d67a85bae9a771dc03ed6f153. Production DEFER.
