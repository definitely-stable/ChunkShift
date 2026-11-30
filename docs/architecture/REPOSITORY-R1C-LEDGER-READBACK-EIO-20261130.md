# R1-C.3c.1b.2 — same-block native ledger readback EIO

Status: ACCEPTED / SAME_BLOCK_LEDGER_READBACK_ONLY (#529). Exact-head 6a09148fc140c12b01f78a65dd5247b21b1c7508; all 17 applicable workflows PASS; 46505790293 two real EIO and two paired controls, original artifact audit.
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

## Qualification correction

Initial exact head e35b91fc222964871c474f6a8baca4e295754a9e: 6/17 applicable
workflows PASS, 11 FAIL. Original x64 artifact 15404887392 from run
46475496571 independently verified outer SHA256
d6103836cae61e1c4881a20537e6b9b04816b26ed4d4caf4c2203071fe271158,
ZIP CRC, manifest exact head and all three internal hashes. Build log:
CS0128 duplicate readbackParent in Program.cs dispatcher, CS0165 and two
CS8604 derivative errors. Specialized native experiment did not execute.
Crash-lab outside ChunkShift.slnx was not covered by normal CI build.
Fix command-specific variable names and build the non-packable crash-lab
explicitly in ordinary hosted Linux and Windows CI. Also emit failed build
log in the readback workflow before rethrow; keep original artifact.
No runtime behavior/acceptance criterion changed, no partial acceptance.
Require fresh exact-head all-workflow qualification before next slice.
