# R1-C.3c.4b.2 — integrated physical Pack negatives

Status: ACCEPTED / INTEGRATED_PACK_NEGATIVE_ONLY (#560).
Refs #10 #133 #144. #559 accepted at 2bdd07c8d39b35cb97b42e959aa7fdf37342d54b,
qualified tree 550441375031aa92d39ea35e4caaeb95f99067c6, 32 applicable
workflows PASS; original audit #559 comment 7375744881.

Separate hosted disposable ext4 Linux x64 and ARM64, both suites. Use
existing actual P0 fixture writer, verified original bytes, count-2 exact
anchor/ledger history and explicitly supplied positive inode ownership.
Do not change the accepted observer, reader, model, prior trace oracle,
lease semantics or prior workflows.

Per suite: exact control; seven structural refusals (header magic,
payload CRC, logical hash with intact CRC, frame directory offset,
footer magic, trailer CRC, one-byte truncation); three internally valid
binding mismatches (different opaque PackId, incorrect expected physical
SHA-256, incorrect expected length). For digest and length mismatch only
the independently supplied binding/history differs from the real Pack.
Foreign ID changes only the opaque P0 header ID; recheck independent
fixture layout and actual full verifier receipt. These are isolated
controlled bytes, not native media EIO.

Require each structural case to reach the actual fresh inherited-FD
RawPackReader and its exact InvalidDataException; exit 1, no observer
verdict, no second snapshot, result or exported images. Independently
check raw lease acquisition/close and first member opens, shared-table
tasks, verifier exec/read/checked close/failure and observer exit, no
reopen or fallback, FD inventory, descriptor provenance, blocked
contenders, before/after exact bytes and metadata, cleanup and final
acquired contender. For the valid cases use the accepted continuous
lease witness with two complete snapshots; bind actual descriptor and
all saved images, require PACK_MISMATCH rather than structural invalid
or adoption. Keep every result authority NONE. Archive original traces,
both actual snapshot images where successful, mutation records and
all fixture/observer/reader receipts. Independent negative oracle unit
tests; original ZIP audits on both architectures and all applicable
exact-head CI required.

Out of scope: symlink/hardlink/oversized physical admission, native
read EIO, unstable Pack, multi-candidate inventory, restart mutation,
recovery, publication, durable ACK, antirollback and power loss.
Production DEFER. Next physical admission or native fault boundary
only after acceptance.

Initial ARM64 run 47090055040 reached exact control and the expected first
header failure. Original ZIP 15710108243 (local SHA-256
5f5f0bf9c31a7bbb05e7f230b422d71de29ee19216c3d9fea5bdcfefdf2b6dfd)
contains actual RawPackReader InvalidDataException: Invalid header magic,
empty reader stdout, observer failure and verifier PID 3091 syscall
`exit_group(1)         = ?`. The independent parser incorrectly required
one space. Match variable strace alignment only; keep exact syscall,
status, order and checked close mandatory. Synthetic positive uses actual
padded formatting and negative exit 0 remains forbidden. Requalification
required; no observer or gate change.

## Review hardening F1–F5

Keep prior gates and add a common mandatory bounded FD lifecycle proof to
both runners. Trace initial CLOEXEC directory open, complete fork/clone
tree, tracked alias/replacement operations, exactly allowed Pack opens,
inherited verifier task group, case-specific successful pread64 geometry,
checked child and retained closes and parent reread/EOF. Explicit unlock
control must prove the gap after first retained close and before the
second member open; it never reports continuous=True. Reject EIO and short
reads in structural cases. Add ID-only wrong-expected-id with unchanged
Pack bytes/digest/length and coherent ledger/anchor, and a model regression
test. Existing compound foreign-id case remains. No production changes.
This is a fixed fixture protocol, not a general Linux syscall/OFD emulator.
Requalification of both original matrices, strict oracle tests, physical
controls and independent archive review required before acceptance.

Add separate physical regression controls for each suite: actual pre-flock
F_DUPFD_CLOEXEC alias and unlock/relock before the structural header
refusal, and extra absolute Pack reopen after the first valid Pack read.
The legacy oracle must pass its usual outcome; the new proof must reject
for the precise reason, all other fixture/provenance/receipt checks remain
mandatory. Controls use isolated fixtures, no production entrypoint or
authority; rows are nested as rejected-control, never normal acceptance.

Initial hardening run 47096479494: original ARM64 ZIP 15714155096
(c4b6064a31b8fd435fc7899c50967f3aa5e19c515b1c2d62adbb3b402501cf41)
and x64 ZIP 15713880725
(c74fe1836f10e8133131c8f3162c58cd14d7fec67171d7fc96ae6bbaa5ca172a)
show the exact positive and real reopen control passed, then structural
header refusal hit a false positive: Python traceback reopened fd 3 for
unrelated imports after successful directory close. Bind the numeric
close check to the live FD generation, not all subsequent use of its number.
Add positive reuse-after-close and negative early-close tests. Also require
all independent child processes to exit before release, and locate the
direct unlock control before the second directory listing open, not only
before the second member open. Fresh exact-head qualification required.

Second hardening run 47096978216: ARM64 original ZIP 15714710255
(SHA-256 0d2a7a4b5a35ec4f80b1f35e138045a4a10eceade03ae323473129f45fee132e)
contains a real alias fd 900, unlock/relock, alias checked close and
expected header refusal. But legacy refusal_trace correctly rejects a
second LOCK_EX|LOCK_NB even on an alias. Replay the exact reviewed
counterexample (LOCK_EX without LOCK_NB on the alias, after the independent
blocked contender has exited; negative-only subprocess timeout retained).
The ordinary observer and both legacy/new criteria remain unchanged.

Accepted #560 at main 9a82d04ebcfeaeacb2c1d2f66c8fef40219b6dc8; exact
qualified tree 515e40a64c9b38635f69e91341ab445714f07709, all 34 applicable
workflows PASS; final original four-ZIP audit comment 7378126593. Next
R1-C.3c.4b.3 physical Pack admission. Production DEFER.
