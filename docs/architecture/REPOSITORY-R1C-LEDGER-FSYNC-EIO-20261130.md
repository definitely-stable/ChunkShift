# R1-C.3c.1b.1 — native ledger same-block file fsync EIO

Status: ACCEPTED / SAME_BLOCK_LEDGER_FSYNC_ONLY (#528). Exact-head 743e53683855ca3b6fe07cb7f1b65718f9a1788d; all 16 applicable workflows PASS; 46437529358 two real EIO and two paired controls, independent original artifact audit.
Refs #10 #133 #144. #527 accepted at 42b41b6f50503e4a85975d09b249196eb6f85cec, exact tree
ef765887b6c6df120b3bf2695fb3dcda635200b6 equals qualified
49493a37d1632f0daaa9481d0c1ab4ae9ef97b88. All 15 applicable workflows PASS.
Run 46435582574 seven cases per ABI. Independent original audit of artifacts
15386843870 and 15386523892 (outer SHA256, ZIP CRC, 36+36 internal hashes,
16 actual image files, independent framing, 48 ordered native events).
Heavy 46435582301 and CI 46435582151 PASS.

## Locked experiment

Use the real PrivateLedgerSession, no replaced file operations. Create
empty ledger with directory barrier and first append with successful
file fsync/close/readback. Park second append at existing VerifyPrefix
completion checkpoint, before the next pwrite. Verify exact prior Intent,
same private mount, FIEMAP logical block zero single 4KiB allocated extent.
Normal filesystem-locking mapper suspend/load/resume, error only on that
physical block. No noflush/nolockfs. Release worker; require actual
pwrite64 192 at offset 192, same-fd fsync returns EIO, checked native close
and parent close; no second reader, no successful barrier or retries.
Managed IOException HResult 5, attempted FlushFile/completed AppendFrame,
observed_bytes remains 192, ReconciliationRequired, poisoned session.
Paired control on separate fresh disposable ext4 with same checkpoint,
successful full sequence and actual exact 384-byte image.

Both records intentionally share a 4KiB block: after checked unmount
under active error mapping, archive the underlying physical block,
require previous 192-byte Intent unchanged and failed Prepared bytes
not equal to expected. Positive physical control must equal both records.
No raw mounted I/O, post-fault ledger read, remount, journal replay, repair,
adoption, trusted anchor or durability inference. Restore only unmounted.
This demonstrates one selected geometry/failure, NOT preservation of every
prefix under general media faults or on-disk file size after error.
Fresh UUID-bound fixture, fail closed on ambiguous cleanup. Artifact
manifest/checksums/raw traces/actual prefix and physical bytes. Hosted
x64/ARM64 only. Negative oracle tests for wrong errno/fd/sequence and
FIEMAP/physical mismatch. No production code or dependency changes.

Next after exact-head qualification: native ledger readback/write or
process termination cuts, then concrete anchor persistence under explicit
support tier. Production DEFER.
