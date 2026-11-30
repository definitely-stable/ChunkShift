# R1-C.3c.1b.2 — same-block native ledger readback EIO

Status: IMPLEMENTED / QUALIFICATION PENDING / SAME_BLOCK_LEDGER_READBACK_ONLY.
Refs #10 #133 #144. #528 accepted 25485532ee19f76beea70e418b2f5de01eb6046d; qualified tree
e7c1074e94ff8cd5e49966eac49d2d7d350d55e8 equals 743e53683855ca3b6fe07cb7f1b65718f9a1788d.
All 16 applicable workflows PASS. Run 46437529358 originals 15387971405
and 15386779988 independently audited: outer digest, CRC, 70 hashes, 92
ordered native events, both physical Intent regions exact and failed second
region zero. No general prefix durability guarantee.

Use actual PrivateLedgerSession and its existing second CloseWriter
completion checkpoint after successful fsync, before reopening reader.
Require exact 384-byte image and allocated logical block zero on private ext4.
Switch one physical block to error via normal locking mapper transition;
control uses unchanged mapping. Evict whole small file with FADV_DONTNEED
and require mincore nonresident (both cases); fail rather than accept cached
success. No faulted read by controller before release. Actual same-reader
pread64 384@0 EIO, no retry, all three file fsyncs and all six native file
closes successful. Control requires full readback. Managed ReconciliationRequired,
attempted VerifyClosedObject, completed CloseWriter, observed_bytes 192,
all owned handles closed, no later completion, poisoned session.
Both physical blocks must preserve full 384 bytes after checked unmount
under active mapping; no remount, replay, repair, adoption or anchor promotion.
Full bytes do not imply successful ACK. Archive original before images, raw
physical blocks, traces, cache vector, mapping and cleanup. Hosted Linux
x64/ARM64, paired control and fault. This is readback error qualification,
not native pwrite error or power-loss durability. Next process termination
cuts and separate assessment of append syscall fault reachability; then
anchor persistence under explicit support tier. Production DEFER.
