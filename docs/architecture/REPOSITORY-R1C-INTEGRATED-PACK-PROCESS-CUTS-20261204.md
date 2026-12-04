# R1-C.3c.4b.6a — integrated preparation process cuts

Status: IMPLEMENTED / QUALIFICATION PENDING / INTEGRATED_PACK_PROCESS_CUTS_ONLY.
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
