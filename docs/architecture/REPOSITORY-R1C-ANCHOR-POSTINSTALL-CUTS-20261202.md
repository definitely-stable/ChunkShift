# R1-C.3c.2c.2b — native anchor post-install, pre-parent-flush cuts

Status: ACCEPTED / POSTINSTALL_PROCESS_ONLY (#547).
Refs #10 #133 #144. Depends on pre-install #546 exact head
05155a94a4444702a9a6d84e949f37ce94e4d300, native run 46863885053: original independent audit
58 hashes, 12 child receipts, 4 cases, 10 actual images.
#546 ACCEPTED at 325b35f3b294e3473cccb5c778d30a1a48ca98d7; exact qualified tree 9944d8b1c3670a4d67a85bae9a771dc03ed6f153, 21 applicable workflows PASS. Ready for fresh exact-head hosted qualification.

## Contract

Same trusted cooperative private ext4 namespace, hosted Linux x64 and ARM64.
Use real Session install, then park at new optional before-parent-flush
hook after successful rename and model install ACK, before parent fsync.
Target transaction ACK is not returned; earlier bootstrap ACK is allowed
only for advance. Existing hooks and C# worker unchanged. Capture temp
inode before rename, prior current inode from live Session; no extra target
filesystem observation between rename and parent-flush hook. Read-only
post-exit observer requires installed current inode equals pre-rename temp
and differs from prior for advance. No temporary name or extra files.

| Case | Current anchor | Temporary anchor | Ledger |
| --- | --- | --- | --- |
| Bootstrap before parent fsync | genesis (160 B) | absent | empty |
| Advance before parent fsync | count 1 (160 B) | absent | frame 1 (192 B) |

Exact marker sequence includes INSTALL_EXCLUSIVE / REPLACE_CURRENT, but
not FLUSH_PARENT; live ledger receipt, target ACK false, stopped true.
Strict shared lease fdinfo and CLOEXEC, independent blocked contender,
pidfd SIGKILL controller and idle EOF worker exit zero, reap both, contender
acquired, exact read-only images and inventory, reallocation rejected.
Archive original marker, inode receipts, fdinfo, contender, child receipts,
images and hashes. Four cases, four SIGKILL, four EOF exits planned.
Negative oracles reject wrong boundary, identity, ACK or authority.
Run pre-install and lease regressions on exact new head. Independent original
artifact audit required. No syscall trace in this slice: boundary is
witnessed by the actual source hook and installed inode/bytes.

Visible rename after process death is NOT durable rename after power loss;
no target ACK, no recovery/repair/reopen, no antirollback, no publication
authority. Next after-parent-flush/before-ACK cuts, then native EIO.
Production DEFER.

Final qualification: exact a85c10f147958eec73161b7c8462a0c1d9d4dc0d; 22 applicable workflows PASS, native run 46880740085, pre-install regression 46880739755, lease regression 46880739948. Original independent audit in #547 comment 7345648486: 56 inner hashes, four cases, eight images, 12 child receipts, installed inode identity exact. Squash f1c1a4d9c5dfd9eafe07f29396e08793c1992fad exact tree deb414498857a3e329de7b83f23e6a3ce0846b06. Production DEFER.
