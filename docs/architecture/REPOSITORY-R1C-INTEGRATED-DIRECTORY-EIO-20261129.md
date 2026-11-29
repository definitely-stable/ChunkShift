# R1-C.2b.5d.2 — integrated directory fsync EIO

Status: ACCEPTED / INTEGRATED_DIRECTORY_WITH_MARKER_ONLY (#522). See R1-C.3a for exact-head evidence.
Refs #133 #144. #521 accepted at 33d85db9ad9a4809554fe45cbe0ca76a87f104e3, exact tree
2eef2f4cefdc63e67d3fac305ef4ed518d662b0d equals qualified aa7ed6b3783ff15a9aecaffbed384049892ded1a.
All 13 applicable workflows passed, native capability 46271405731: both ABIs
exclusive create, actual fsync EIO, checked close; positive controls.
Original artifact 15314411611 SHA256 79a786ad6c0cd11abff5eec2bf8b6b0924352d45f2b078509fdfb8b6fd291ef8;
15313994045 SHA256 73b563f8eb19a7bcf11d391e9be57ad40c235c83f40a15e17170912e3e2a03aa.
Independent outer hash, ZIP CRC, exact inventory and 32 internal checksums per ABI,
actual syscall traces inspected. Journal bytes equal before/after in each lane;
not a proof of power loss, journal causality or recovery.

## Experiment and limits

Both HashSuites on GitHub-hosted Linux x64 and ARM64, one disposable ext4 loop/UUID
mapper per suite, proven #521 policy/geometry and selective journal EIO.
Use real ExperimentalFilePreparation.PreparePackWithDirectoryBarrierAsync, only
Checkpoint seam at FlushParentDirectory:before; no replacement for Create, Write,
Flush, Close or ParentOperations. File fsync and descriptor-bound readback have
already completed and closed. Controller independently verifies exact complete Pack
bytes and pinned descriptor before normal live mapper suspend/load/resume.
The held native parent handle remains open across the entire attempt.
Normal filesystem-locking suspend may commit earlier metadata; therefore the
checkpoint creates a separate empty exclusive barrier-entry after resume. This
lab-only mutation ensures new journal work. It changes neither Pack nor native
barrier implementation. This does not qualify an ordinary fresh-file directory
fsync error without the extra mutation.

Strict per-thread syscall trace: held parent open before Pack create, actual file
fsync success, checked writer close, readback open/close, marker create/close,
same held parent fsync EIO and checked close. No alternate errno, retry, success,
or earlier failure accepted. Managed ReconciliationRequired, LastAttempted
FlushParentDirectory, LastCompleted VerifyClosedObject, all handles closed, source
fully consumed and caller-owned. No prepared success. Same seam positive control
requires actual directory fsync 0 and ExperimentalPackPrepared. Verify exact
private candidate and descriptor before and after failure (while mounted, noatime);
accepted readback is NOT adoption. Archive both observed Pack copies and logical
journal images. Checked unmount before restoration, no remount/replay/repair.
Separate fresh preparation outside failed filesystem. Four planned failures and
four paired controls; additional fresh controls. Fail closed on ambiguity.
No production code, format, dependency or default changes. Production DEFER.
Next: after exact-head acceptance, review finite backend scope and model-only
R1-C.3 durable intent ledger; do not claim power-loss durability.
