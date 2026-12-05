# R1-C.3c.6c.5 — bounded durable-trust process-cut pilot

Status: ACCEPTED (#582) / DURABLE_TRUST_PROCESS_CUTS_ONLY.
Refs #10 #133 #139 #144; #581 accepted at d73976c632160f99d5cba9bec8c20fda68f5e961.
RFC-0001 §12 and §13. Production DEFER.

## Why this slice

#581 proves a bounded admission contract under independently current witness
assumptions. Replace its four atomic cut labels with actual stopped writer
processes and real source/witness file barriers. Use accepted synthetic
review seeds, not a production persisted format or actual Pack verification.
Host owner provisions known old/new/fork histories, candidate and
independently computed allowed witness seals before starting each case.
Witness never reads the source or Repository path. It owns a separate
private directory and serves current seal and exact old-to-new CAS over
a supervisor-mediated private pipe. Only one owner/writer per fixture.
The source writer validates #581 strict extension and prior seal.
Local and witness updates use exclusive temporary file, exact bounded
write, file fsync, checked close/readback, atomic replace, directory fsync
and readback. No retry on failure; no automatic mismatch repair.

This is actual process persistence on a GitHub-hosted Linux runner's
temporary filesystem. Two directories and separate processes on the same
host DO NOT qualify rollback independence, authentication, remote CAS,
power-loss durability or hardware barriers. Trusted supervisor and known
history are explicit assumptions; no local readback bootstrap. No root
writes except installing strace through hosted CI. No native lease
composition in this slice. #580's actual ext4/Pack/lease gates remain
separate. No Windows native backend claim.

## Actual protocol cuts

Writer parks at a ready message after validation. Kill before local write,
after local file+directory fsync and readback, after witness CAS reply
arrives at supervisor but before forwarding to writer, or after receiving
writer's actual ACK. Kill via pidfd bound to the owned traced child.
Supervisor checks signal exit/trace, reopens bytes, reads live witness and
stops it, then starts fresh source reader and fresh witness process.
Both post-witness cuts have equal source/witness bytes; ACK is not
inferred from readback. No execution right. Source-only rollback, same
generation old history, fork, missing, corrupt and unavailable witness
are explicit supervisor fault injections after termination, not a
claim of reproducing an actual disk failure. Joint rollback restores
both old files: acceptance illustrates indistinguishability outside
independence assumption. Stale CAS negative uses actual live witness.

## Frozen qualification

Six accepted review seeds x twelve scenarios: before-local, after-local,
after-witness, after-ack, source-old, source-renumbered, source-fork,
source-missing, source-corrupt, witness-unavailable, joint-rollback,
cas-conflict. Per host 72 writer SIGKILL cuts, 72 new source reader
processes, 66 witness reopens, 60 actual successful witness CAS, 54
observed writer ACK, 30 admissions/advisory validations (including six
joint-rollback limit controls), 72 mismatch validation refusals and
72 replay refusals. Every output remains authority NONE / ACK UNKNOWN.
Process exit, exact original wire transcripts, original before/cut/restart
source and witness images, bounded actual syscall traces and ordered
write/file-sync/install/directory-sync receipts are retained; all hashes
and exact head/host filesystem recorded. Negative oracle tests reject
omitted, duplicated and reordered barriers. No claims about torn writes
or crashes inside individual syscalls; only the four parked boundaries.

Hosted Linux x64 and ARM64. Acceptance requires all applicable exact-head
CI plus independent original two-ZIP audit: reconstruct old/new/fork
histories and seal commitments, exact matrix/byte inventories and all
inner SHA-256, actual child/IPC order and signal exits, all real barrier
traces, restart images, post-witness/pre-ACK equality and mismatch
controls. Compare normalized rows across hosts; raw traces/PIDs differ.
Physical durability=false, qualified_backend=false,
joint_rollback_protected=false. No public API, package or persisted
format changes. No adoption, deletion, append, publication or ACK authority.

Next qualify a genuinely independent authenticated current witness or
explicitly defer unsupported production backends; extend failure cuts
inside source/witness persistence only if justified, then compose
admission with the native lease/fencing and operation-specific recovery.

Accepted at 08815df83b21ffb5bfaf7a3296187b5a1b3ece98; 47 applicable workflows PASS and [final exact-head acceptance](https://github.com/definitely-stable/ChunkShift/pull/582#issuecomment-7442039720). Production DEFER.
