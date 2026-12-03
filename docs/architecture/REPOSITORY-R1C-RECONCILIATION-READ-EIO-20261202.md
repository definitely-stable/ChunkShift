# R1-C.3c.3b.3 — native observer data-block read EIO

Status: ACCEPTED / OBSERVER_READ_EIO_ONLY (#554).
Refs #10 #133 #144. #553 accepted at da23bc09c1417f8b00be30b240cd0ab34df83c4f; qualified tree 85d8626120a1b0e2d02e4d63f7cd0e113bce0134.
27 applicable workflows PASS; independent original audit #553 comment 7351821477.

Separate clean disposable ext4 images for anchor and ledger on Linux x64 and
ARM64. One positive control and one native fault for each target. Prepare
exact count-1 pair, fsync both files and directories, FIEMAP distinct allocated
blocks, clean unmount and independently check raw payload blocks. Mount
read-only noatime/noload, evict and require mincore nonresident pages before
observer. Control must read both files twice and classify EXACT_OBSERVED_ONLY.
Unmount, switch only target data sectors to dm-error while unmounted, mount
the freshly prepared clean filesystem read-only/noload. Never use a previous
failed journal image. No replay. Require exact first snapshot read EIO on
target fd (anchor: no ledger read; ledger: completed anchor read), no retry,
checked target and lease close, no result or exported image. Raw trace and
stderr retained, final contender acquired. Unmount under fault before
restoring mapping, compare complete backing digest and both raw blocks,
no remount after fault or repair. Ambiguous cleanup fails closed.
Oracle negative tests remove/reorder events and reject wrong fd/errno/retry.
All prior gates and observer unchanged. Original ZIP audit plus applicable
exact-head CI required. No second-snapshot error, unstable observation,
recovery, antirollback, publication, durability or production authority.
Production DEFER.

## Review hardening before first qualification

Successful target reads (including anchor preceding ledger EIO) must carry
exact fixture bytes in strace -x; no count-only witness, malformed or
abbreviated payload, returned bytes on EIO, or aliased lease/stdio fd.
Preserve raw 88-byte FIEMAP request/response per object at prepared,
control and fault stages. Preserve three complete bounded synthetic 16 MiB
backing images per target (before, after control, after fault) and digests
at all four boundaries, including after mapping restore. Independent ZIP
audit must recompute complete backing equality and physical block mapping.
No extra mutation or fault boundary; all previous gates remain unchanged.

## First exact-head native failure and correction

Head 08a1497751115fa73e471951107e0247a280d652, run 46927652922, both x64/ARM64 jobs passed 7 oracle
methods, then failed at positive-control receipt validation before native
fault. Original artifacts 15631299909 (x64) and 15631741027 (ARM64)
independently verified ZIP SHA256/CRC, all 52 inner hashes, actual control
receipts, exact read payloads and prepared/control FIEMAP geometry. Both
control observations were EXACT_OBSERVED_ONLY; cases.jsonl was empty.
Cause: supervisor FIEMAP binary names collided with the observer's reserved
label-*.bin output namespace. Separate geometry-* prefix; write FIEMAP
receipts exclusively, reject any pre-existing observer output, keep exact
two-image control and zero-image fault requirements. Regression exercises
old colliding names, missing expected output, surplus temp/unknown output,
and fault output rejection. No authority or native fault acceptance claimed.

Accepted at 03eb62529fb9d25d804ec567802402bd8d9cd1f6; 28 applicable workflows PASS; independent audit #554 comment 7354265906. Next R1-C.3c.3b.4 second-snapshot native EIO.
