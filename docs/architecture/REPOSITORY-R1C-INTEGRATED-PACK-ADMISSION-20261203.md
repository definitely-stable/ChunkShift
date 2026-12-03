# R1-C.3c.4b.3 — physical Pack admission

Status: ACCEPTED / INTEGRATED_PACK_ADMISSION_ONLY (#561).
Refs #10 #133 #144. #560 accepted at 9a82d04ebcfeaeacb2c1d2f66c8fef40219b6dc8,
qualified tree 515e40a64c9b38635f69e91341ab445714f07709. Preserve its 34
applicable gates and both physical matrices.

Separate hosted disposable ext4 Linux x64 and ARM64, SHA-256 and BLAKE3.
Each suite: one exact positive control via the existing qualified runner,
seven refusals: symlink to valid peer, dangling symlink, hardlink to valid
peer, FIFO, empty directory, zero-byte file, 4MiB+1 file. Anchor/Ledger
coherent count-2 history with actual valid Pack binding; object admission
must fail before RawPackReader and cannot treat dangling symlink as absence.
No normal observer/reader/model change. Separate bounded supervisor capture
never follows links or opens FIFOs; records directory entries and external
peer metadata/bytes, preserves all originals. Refusal must be exit 1,
exact ELOOP or admission error, no result/snapshot/verifier or Pack read.
Extend common strict trace proof with separate admission phase: one lease
from initial open through checked release, one directory listing, exact
dirfd-relative O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC Pack open, ELOOP
or one successful fstat/newfstatat(AT_EMPTY_PATH) of retained FD and one
checked close, no reopen/alias/transfer or extra process. Independent
stat type/device/inode/nlink/extent binding to supervisor evidence; stat
argument expansion only for stat calls (not execve environment). Require
unchanged fixtures, no children, final acquired contender. Prior success
and structural refusal modes and old defaults retained. Unit negatives
cover wrong errno, I/O, stat, close, alias, reopen, wrong exit and result.
Exact-head all CI and original ZIP review mandatory.

Out of scope: cross-mount/same-device bind mounts, permission failures,
native EIO, unstable snapshots, hostile external namespace, multi-candidate
inventory, recovery/publication and power loss. Production DEFER.

Accepted at e72ef41ae2af8195bcc4b75318564adc25ec37f1; qualified tree
48594a909d427699570d98b3a018fb589b44eb75, 34 applicable workflows PASS,
original independent archive audit comment 7378873615. Next native Pack
read EIO. Production DEFER.
