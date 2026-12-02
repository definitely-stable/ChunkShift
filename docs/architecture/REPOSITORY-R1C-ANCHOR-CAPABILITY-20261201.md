# R1-C.3c.2b — concrete private anchor capability

Status: ACCEPTED / LAB_CAPABILITY_ONLY (#532). Exact-head 4d7a816febdfd0073408134c4b15020f9d160ef4; 19 applicable workflows PASS; 46603078240 5/5 per ABI, original evidence audited.
Refs #10 #133 #144. #531 accepted 9c50ef78dce50e4171655d045b8378ed8551d58a, exact tree 19fbb8b27163757a6edb7d81724029f4392ceb30 equals
a351ea3984ac7462cce0dfc5c663ca5a0136dd49. Ten applicable workflows PASS.
Model run 46586329344 original jobs 142433016579/142433017013, exact
checkout, 52/52 each hosted Windows/Linux.

## Scope and implementation

Python tools-only native anchor controller uses the qualified C# ledger
session as a persistent subprocess. This is not a production C# anchor
API. One fresh per-case namespace allocated via mkdirat under trusted
private ext4 root, fsync outer directory, open new directory and acquire
nonblocking exclusive flock on its inode. All cooperative operations use
the same lease; no lock-file unlink/recreation hazard. No generic reopen
or resume. Independently allocated IDs are fixed fixture values, NOT
a production ID allocator; virgin admission comes from actual exclusive
mkdir, never missing current anchor. Existing namespace rejected even
when empty/missing. Namespace stability and cooperative writers remain
preconditions; no hostile path or distributed fencing claim. Lease not
inherited by C# subprocess; parent holds it across the live command/ACK
and anchor barriers. Process crash with child still live is not qualified.

Each real ledger command returns live Observed, exact count, hash and
close flags. Controller checks actual bytes before and after the command;
no anchor advancement inferred from offline bytes. Existing bounded
semantic planner and 14-stage model drive actual directory-relative
openat, O_NOFOLLOW, O_EXCL, exact 160-byte write, file fsync, checked close,
bounded readback, inode/bytes check current and temp, Linux glibc renameat2
RENAME_NOREPLACE for genesis, flags 0 for advance, directory fsync,
fresh readback of current and exact ledger, checked parent close and ACK.
Lease remains held across all operations; separate parent handle for each
anchor write. No rename fallback, no delete/retry on uncertain operation.
Short writes fail closed. File type/size/link/device and stable fstat checks,
no implicit repair. Model ACK is local lab observation, not trusted recovery.

## Qualification

Five cases per hosted Linux x64/ARM64: positive create and two advances;
missing existing anchor rejects before append; temp name collision after
live append preserves sentinel; identical-byte current replacement during
recheck rejected by inode, retains prior and proposed temp; bootstrap
collision between recheck and exclusive install rejected by real EEXIST.
Deliberate negative namespace mutations are test fixtures outside the
cooperative contract. Each case tests a separate OS process denied the
lock while held and admitted after release, and exclusive namespace
reallocation refusal. Actual final files/anchor snapshots, exact-head
manifest, hashes, original stdout/stderr and positive strace retained.
Positive native witness checks temp writer/reader fd sequence, exact
write/EOF, file fsync, three rename modes and corresponding parent fsync,
held lease. No actual Pack preparation, recovery authority, production
format, power-loss or antirollback claim. Native error and process crash
matrix follows; explicitly qualify child supervision/lease loss before
allowing restart. Production DEFER.

Self-review hardening: retain the outer allocation handle in its lexical
scope until the inner lease is closed (no leaked lease on outer-close
failure). Native witness additionally requires exact installed-current
read/EOF/close on one fd AFTER each directory fsync and BEFORE parent
close; lease close must follow final per-operation parent close. Negative
oracle cases remove each required event or mutate readback order/fd.

## Qualification correction

Initial exact head d85a1e4e59c264691c79a3892f98d3943bad03ee: 18/19
applicable workflows PASS. Run 46592798990 original jobs 142454528084
(ARM64) and 142454528532 (x64) failed in Test anchor syscall oracle,
before any physical experiment; no artifacts generated. StopIteration
at line 127: renames[-1][1] is the nested rename event tuple, not
its parent fd. Record exact close index for each operation inside its
own rename window, require exactly one barrier and close in order,
and require lease close after final parent close. Preserve all prior
native predicates. Additional regression for reused descriptors,
missing/duplicate/wrong close and premature lease release. Driver now
prints build failures, preserves partial case rows and primary failure
instead of masking it by an incomplete-matrix check in finally, and
does not retry an ambiguous normal unmount. Physical protocol unchanged;
no partial acceptance. Fresh exact-head qualification required.

## Second qualification correction

Exact 33a6ca0d3fe864dcdeaf402acbaa28b64e2b4a81: 18/19 applicable
workflows PASS; run 46597199050 both four oracle tests PASS, then
native witness failed "missing native install" and cleanup attempted
dmsetup info on intent.lab. Original artifacts ARM64 15462815137
SHA256 4e4abac9376059cb8e30cb490aa749d17caf36e60be166d4995c2a4f9274b5d0,
x64 15461926695 SHA256 2c20fe862f6e3ee706af6586e68bfbe60e5ba3342c044231e4e573d7dc81db60:
independently verified ZIP CRC, exact manifest, 23+23 inner hashes,
independently reconstructed all three anchor records and both ledger
frames, actual final 160/384 bytes exact; three live receipts and
three anchor history ACKs on each. Only one actual renameat2 per
trace (genesis). Two ordinary replacements not captured by trace
filter; libc renameat2(flags=0) may dispatch to renameat. No
qualification of those unobserved syscalls or negative cases.
Explicit os.rename with both dirfds for ordinary advance, trace
renameat and renameat2, require exact mode-specific native call.
Exclusive bootstrap unchanged. Replace name-shadowing file loop
variable so UUID-bound mapper name survives cleanup.
Oracle now parses actual syscall names, relative opens, live descriptor
ownership and exact ordered per-operation lifecycle, including
pre/recheck current reads and final temp absence. Source code strings
cannot masquerade as syscalls. Additional realistic timestamped
and source-string adversarial tests. Full fresh CI required;
no partial acceptance, no production changes.
