# R1-C.3c.2c.2c — native anchor post-fsync, pre-ACK cuts

Status: ACCEPTED / PREACK_PROCESS_ONLY (#548).
Refs #10 #133 #144. #547 accepted at f1c1a4d9c5dfd9eafe07f29396e08793c1992fad,
exact qualified tree deb414498857a3e329de7b83f23e6a3ce0846b06; 22 applicable
workflows PASS. Native run 46880740085, original independent audit in
#547 comment 7345648486 (56 hashes, four cases, eight images, 12 child
receipts). Pre-install #546 and inherited lease #533 already accepted.

## Locked boundary

Same trusted cooperative private ext4 namespace, hosted Linux x64 and ARM64.
Use real Session install, parent fsync success, current anchor and ledger
readback, and checked operation-parent close. Park at optional before-ack
hook after all these steps, at RETURN_ACK BEFORE model ACK and in-memory
session advancement. Hook receives None rather than a stale parent fd;
shared writer lease remains. Guard actual model acknowledgement false
inside Session before invoking hook. No extra target filesystem operations
at the cut. Prior acknowledged bootstrap is allowed only for advance;
target is never acknowledged. Existing pre-install and pre-fsync hooks
and C# worker unchanged. Preserve exact inode witness before rename and
post-exit installed inode, prior identity and bytes.

| Case | Current anchor | Temporary anchor | Ledger |
| --- | --- | --- | --- |
| Bootstrap before ACK | genesis (160 B) | absent | empty |
| Advance before ACK | count 1 (160 B) | absent | frame 1 (192 B) |

Exact marker sequence includes FLUSH_PARENT, VERIFY_CURRENT, VERIFY_LEDGER,
CLOSE_PARENT, excludes RETURN_ACK from completed steps. Prior history
count 0/1, stopped true, live ledger receipt, target model ACK false.
Require shared flock and CLOEXEC, independent blocked contender, actual
pidfd SIGKILL controller and idle EOF worker exit zero, reap both, contender
acquired. Read-only post-exit exact images and inventory, no extra names,
reallocation rejected, strict no-child checks. Archive original marker,
fdinfo, contender, child receipts, actual images and hashes.
Four cases, four SIGKILL and four EOF exits planned. Negative oracles
reject omitted/reordered barriers, premature ACK, wrong identity, authority
or file inventory. Fresh pre-install, post-install and lease regressions,
all applicable gates and independent original audit required.

The images can be identical to #547 even though the observed source path
has completed a successful directory fsync. This is a process-only lost-ACK
boundary, not a power-loss proof. Source hook/receipts, not independent
syscall tracing. No reopen/resume/repair, recovery or publication authority,
antirollback or production adoption. Native anchor error matrix follows.
Production DEFER.

Final qualification: exact 3e29417a4b48df5f55a9cd733c554c9e9acee2bf, 23 applicable workflows PASS, native run 46883554819; independent audit #548 comment 7345998773, 56 hashes, four cases, eight images, 12 child receipts. Squash 02e669bc213b7238307f1c572186f2d8f7fb4db5 exact tree 43930449cb27f1f086c1a7fedc27466c1d8f1ff7. Production DEFER.
