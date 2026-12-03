# R1-C.3c.4b.4c — second Pack snapshot native EIO

Status: ACCEPTED / INTEGRATED_PACK_SECOND_EIO_ONLY (#564).
Refs #10 #133 #144. #563 accepted at 85e6945828a040d60300c541761e24099d298024.
Use same fresh ext4 paired physical harness, 3 blocks x 2 suites x 2
architectures, 24 observations. Keep existing early and retained modes.
Checkpoint after the entire first snapshot returns (including full actual
verifier, retained reread/EOF and checked Pack close), before any second
directory listing. Test-only snapshot wrapper, no normal observer changes.
Marker binds actual first snapshot names, bytes/digests/inodes and full
verifier receipt. Supervisor independently validates fixture and receipt;
only the directory lease remains open (no member descriptor or alias).
Same owned tracee/pipe/lease checks, blocked contenders before and after
transition. Reuse read-only live switch, five FIEMAP phases, cold cache
and complete unmounted before/control/after images. Separate checkpoint
cache namespace, no result exports before release or on failure.
First phase requires all seven successful positional reads, retained
65536/314/EOF, checked closes and verifier exit 0. Checkpoint pipe I/O must
follow first Pack close and precede second listing. Second phase requires
fresh verifier, exact header/payload/tail EIO request or permitted partial
read followed by EIO, checked close and verifier exit 1, no retained
reread or fallback. Continuous lease, observer exit 1, no snapshot or
result exports, authority NONE, cleanup and final acquired contender.
Positive control same checkpoint with linear mapping and full two snapshots.
Synthetic counterexamples for wrong checkpoint, first snapshot bytes,
early marker, missing first reads/EOF, wrong pipe, errno and child exit.
All previous gates, exact-head CI and independent original ZIP audit
mandatory. No production changes, no power loss claim.
Out of scope: variable geometry, namespace instability, process cuts,
compound faults, recovery/publication. Production DEFER.

Accepted #564 at daf60e177474d492d312c459fdfa79a67c839acc, qualified tree
cc4eb5abb8a81f5b10c690286e7815de18f14aba; 37 applicable workflows PASS,
original independent audit 7383510046, final acceptance 7383699786.
Next bounded Pack instability. Production DEFER.
