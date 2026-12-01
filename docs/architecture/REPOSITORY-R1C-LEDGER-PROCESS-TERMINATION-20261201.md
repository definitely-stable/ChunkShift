# R1-C.3c.1b.3 — ledger process termination

Status: ACCEPTED / PROCESS_TERMINATION_ONLY (#530). Exact-head c0d29f58d6f74256621304d9f940a20741f97221; all 18 applicable workflows PASS; run 46508707160 52 SIGKILL cuts and two controls, original artifact audit.
Refs #10 #133 #144. #529 accepted ae5d3219b5d860d675dbb028a70f501dec60e10c; qualified tree
8c2f71b70fe1681a106d608a761477d2b5737ff8 equals exact
6a09148fc140c12b01f78a65dd5247b21b1c7508. All 17 applicable workflows PASS.
Run 46505790293 original artifacts 15420811470 and 15420097131 independently
verified (74 hashes, independent frames, 130 ordered syscall events,
two actual readback EIO, two paired controls, exact physical images).

## Locked matrix and scope

Actual PrivateLedgerSession; no replacement I/O. Existing completion
checkpoint is BEFORE LastCompleted is updated, so stage side effects
may exist even when the previous marker remains. Observed checkpoints
are outside the method, after its successful return. Linux ext4 in a
fresh UUID-bound isolated mapper, separate directory per case; 8 create
cuts (OpenParent, CreateExclusive, VerifyPrefix, FlushFile, CloseWriter,
VerifyClosedObject, FlushParentDirectory, Observed), 9 cuts each for
first and second append (OpenParent, OpenExisting, VerifyPrefix, AppendFrame,
FlushFile, CloseWriter, VerifyClosedObject, CloseParent, Observed).
26 actual child SIGKILL exits (-9) and one no-kill control per ABI. Parent
validates actual child PID and process group, exact checkpoint fields,
no post-marker output. Never release parked worker or run its cleanup.

Fresh independent OS process opens the ledger read-only, no symlink
following, validates regular file and bounded extent, archives actual
bytes and reports scanner result. Absent ledger distinct from real empty
file. Expected page-cache-visible image: absent at create OpenParent;
empty for remaining create cuts; previous prefix at append OpenParent/
OpenExisting/VerifyPrefix; complete appended image after completed
pwrite, even before fsync. No promise of persistence across power loss;
host and mount remain live. No fault injection during SIGKILL. Controller
compares actual archived image and checks the private directory/source
unchanged after inspection. All present valid histories are UNANCHORED;
eight synthetic Pack observation/ownership combinations per present image
must yield QUARANTINE without trusted anchor. Absent is conservatively
quarantined without passing absent bytes as a real empty ledger.
No actual Pack preparation, semantic ACK, anchor establishment, resume,
repair, deletion, adoption or publication. SIGKILL does not qualify torn
writes or raw disk durability. Archive raw checkpoints, process exit,
fresh inspector stdout, actual bytes, manifest and checksums; checked
unmount and mapper/loop cleanup after matrix. Hosted Linux x64/ARM64 only.
Three negative oracle test methods. Existing ordinary CI builds crash-lab.

Next after exact-head qualification: R1-C.3c.2 choose explicit local
nonrollback support tier and implement bounded private anchor capability.
Native direct pwrite EIO remains unqualified; buffered append may defer
media error to fsync. Assess separately rather than force an irrelevant
unbuffered code path. Production DEFER.
