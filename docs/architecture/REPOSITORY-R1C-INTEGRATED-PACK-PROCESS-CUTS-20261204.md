# R1-C.3c.4b.6a — integrated preparation process cuts

Status: ACCEPTED / INTEGRATED_PACK_PROCESS_CUTS_ONLY (#569).
Refs #10 #133 #144. #568 ACCEPT at 1e1a6ec7b54a60a8a6b9e3111ab30b56c788889e; qualified tree 1ab8e67622e682071896cce93dbd74952925fc4b.
41 applicable workflows PASS; independent original audit #568 comment 7398505391.

Five actual ExperimentalFilePreparation cuts per suite and hosted ext4
architecture (20 cases): before exclusive create, after create, first
65536-byte write, after checked writer close, Prepared before return.
Preinstall exact count-1 history is a supervisor fixture, not a live
ledger ACK. No append, advance or recovery. Original canonical .prepare
basename preserved; never rename or copy into observer namespace. A
separate lab entrypoint selects that one basename, logical role remains
pack.lab. Preserve original traces; bounded exact path/relative open
projection into prior strict observer lifecycle, rejects physical pack.lab
alias. Actual source Pack produced by existing writer and fixture gate.
Supervisor holds exclusive directory flock; actual .NET child inherits
same description, validates identity/flock/CLOEXEC; pidfd SIGKILL at
actual marker, no tail, no live ACK. Contender blocked before and after
kill while supervisor holds lease, acquired only after checked close.
Archive parked, killed and after-observer actual bytes/metadata; no
orphan or changes to history. Fresh observer: absent -> INTENT_PACK_ABSENT,
empty -> admission refusal, prefix -> actual reader trailer refusal,
exact -> INTENT_PACK_EXACT even at Prepared (ledger remains count 1).
Existing physical observer and strict lifecycle reused; original trace and
actual canonical-name fd inventory retained. No recovery, deletion,
adoption, publication, power-loss or arbitrary writer claim. This qualifies
selected process cuts after an already observed intent, not integrated
live Intent/Prepared acknowledgement choreography or full process-death
lease transfer. Separate later slice. Existing gates unchanged.
Exact-head hosted CI and independent original archive audit required.
Production DEFER.

## Independent audit and parked-worker evidence hardening

Initial exact head 9ac79eb06333c0cc7859ca2b5386595bc34c8515: both
original archives (run 47249148726) independently checked without importing
repository oracle: 1276 manifest hashes, 208 physical captures, 316
observer traces, 20 actual verifier inventories, 116 pread64, 48 retained
reads including EOF, 64 exported snapshots, 76 no-child and 80 supervisor
contender receipts. All captured read bytes match physical .prepare data.
The archived preparation lease fdinfo and checkpoint marker did not alone
independently witness the writer or parent handle lifetime. Before accepting,
require actual parked worker FD inventory bound to physical candidate,
read-only separate parent handle and inherited locked lease; require exactly
one write-only candidate FD after-create/partial-write, none before-create,
after-close or Prepared. Prepared has no separate parent handle. No member
aliases or Anchor/Ledger handles. Verify supervisor lease fdinfo after kill
and before its checked close, match original; owner expectation sourced
from parked capture and matched to killed artifact, not newly inferred from
observer. Exact output inventory and no unexpected phase verifier receipts.
Synthetic missing/extra writer, alias, wrong inode and lost lock controls.
New exact-head CI and original archive audit mandatory. This still does not
trace every preparation syscall or qualify full OFD graph/ACK/power loss.

Accepted #569 at 954c8a24f8497b46db7b1a76ec68a09bb21812f0, qualified tree
9c1ced0cde309a0703cc3386ba85c02a2f2049ab; 42 applicable workflows PASS,
original independent audit 7399195609, final acceptance 7399673958. Retained
EIO x64 cancellation recovered on unchanged head. Next positive live ACK.
Production DEFER.
