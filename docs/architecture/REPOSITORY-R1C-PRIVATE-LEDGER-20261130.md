# R1-C.3c.1 — private ledger I/O capability

Status: ACCEPTED / LAB_CAPABILITY_ONLY (#527). Exact-head 49493a37d1632f0daaa9481d0c1ab4ae9ef97b88; all 15 applicable workflows PASS; run 46435582574 seven cases per ABI; independent original audit 72 hashes, 16 actual image files, 48 ordered syscalls.
Refs #10 #133 #144. #525 accepted e6af254f1aee1421aae8226f685b77b1d67d0bb3, exact tree
3160a1a30ebc23754cb820c8a5ddfe8ca7bf4e5d equals qualified
d04d2623301b2e9e97f851e6bef7f87df0f8b5a6. Six workflows PASS,
model run 46320337243 Linux/Windows 42/42, original logs reviewed.

Tools-only C# session using existing ExperimentalParentPreparation and
NativeFilesystemProvenance. Private trusted stable exclusive ext4 namespace,
Linux x64/ARM64. One CreateNew, file barrier, managed close, independent
empty readback and directory barrier before observation. Append only on
the same live session, same observed file identity and exact prior bytes;
bounded 192-byte append at exact previous EOF, Flush(true), managed close,
independent reopen, same identity, exact complete prefix+frame and EOF,
close reader and parent. Maximum 4096 frames / 768 KiB. No new directory
entry on append; parent close only. No path security/ABA protection or lock.
Failure poisons session, no retry/repair/deletion; independently clean up
owned handles without advancing markers, preserve primary plus cleanup
exceptions. Managed Dispose is not a native close witness by itself.
No anchor advancement, semantic ACK, durable receipt, resume, public API
or persisted format. The byte session accepts opaque frames of fixed length;
the independent Python fixture and scanner establish semantic validity only
for this laboratory. No production use.

Hosted disposable UUID mapper ext4 and exact head. Seven cases per ABI:
two successful appends after empty creation; collision preservation; altered
prefix; same-byte replacement with old inode retained; lab-only post-write
exception (NOT native EIO); pre-cancel; invalid frame size. Positive independent
syscall witness requires create, three actual file fsync successes, six
successful native closes, exact append offsets and reopen sequence. Require
three held-parent opens/closes and one actual directory fsync, after the
initial readback close and before the parent close; no append directory fsync. Full
bytes independently compared and scanned as UNANCHORED, not trusted recovery.
Save exact inputs, observations, traces, manifest and checksums; checked
unmount and mapper/loop cleanup, no force/lazy unmount. Four oracle test
methods cover missing events, wrong flags, failed sync, short write, fd and
offset mismatch, wrong ordering, failed opens without fd annotations and
live descriptor aliasing. Archive actual observed bytes and original replaced
inode bytes, not regenerated expected data. No runtime qualification outside hosted CI.
Initial evidence at 04cf425d54c9dcaae28445eb52ee215cfe08c879:
run 46431511183 passed 7/7 cases each ABI; artifacts 15384129245 and
15384019462 outer SHA256, ZIP CRC, 35 internal hashes each and actual traces
independently reviewed, including directory fsync. Heavy validation
46431510220 cancelled without jobs; failed-jobs rerun rejected HTTP 403.
No acceptance on that head. Expanded witness and raw image archival require
fresh exact-head qualification.

Next: exact-head acceptance, concrete append native failure and restart
boundaries before any anchor persistence. Model authority remains separate;
no joint rollback or power-loss claim. Production DEFER.
