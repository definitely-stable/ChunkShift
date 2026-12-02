# R1-C.3c.2c.1 — inherited writer lease lifetime

Status: ACCEPTED / PROCESS_LEASE_ONLY (#533).
Refs #10 #133 #144. #532 accepted 82c06118ac851d4b43ee73890e08c72f5b7739f3; qualified tree a4248fc13d08b16a7efa78c792c10b5513f9ea59
equals 4d7a816febdfd0073408134c4b15020f9d160ef4. All 19 applicable
workflows PASS; run 46603078240 original artifacts ARM64 15464657388
SHA256 8d11e469ead7004e9e7e8831baa93cbf243fa20cfd569e607b030c8df9bb48c8,
x64 15464562873 SHA256 c8a8de14ffbf87ccb9ce1f65d4a5953786c823304c10db7f7b701f0d274261ab.
Independent CRC, 94 internal hashes, independent framing/all actual
images, ten cases and six native install/replace sequences audited.

## Risk and scope

The previous controller alone held flock; process death could release
it while a child still writes. Now pass exactly the existing descriptor
via subprocess pass_fds; child checks inherited directory identity and
/proc/self/fdinfo exclusive FLOCK, sets FD_CLOEXEC with fcntl, retains
raw descriptor until process exit, never LOCK_UN, no independent lock
acquisition. Controller and child share one open file description;
the final reference release, not controller death, unlocks it. On idle
EOF child exits without a new operation. Explicit quit and ordinary
positive/negative anchor capability remain regression gates. Trusted
cooperative stable namespace only; no hostile-process protection,
reopen, recovery, antirollback, power-loss or production authority.

## Locked matrix, actual Linux ext4 x64/ARM64

Controller creates real genesis via existing Session and C# worker.
Active cuts call Session.perform(1), worker pauses inside actual
PrivateLedgerSession AppendFrame completion (after write, before fsync),
emits marker but no receipt; controller parks without anchor update.
Independent supervisor validates parent/child relation and owned group,
opens pidfds, archives fdinfo and inode evidence, checks independent
contender blocked. Controller-first: SIGKILL controller, worker remains
alive and holds lock, contender blocked, SIGKILL worker, reap both.
Worker-first: SIGKILL worker, controller remains alive with lock,
contender blocked, SIGKILL controller, reap both. Idle EOF: kill
controller after genesis, idle worker exits zero on EOF, contender
acquires only after both exits. Actual wait status -9/-9 or -9/0;
supervisor is a Linux child subreaper, adopts and reaps orphan worker;
pidfd signals avoid PID reuse. Final contender acquires but performs
no writes. Fresh read-only inspection after both exits: genesis exact,
ledger 192 bytes in active cuts, empty in idle, no temp/extra files;
existing namespace allocation rejected. No trusted recovery verdict.
Original markers, fdinfo, independent contender results, actual images,
exact head and inventory preserved. 3 cases/ABI, 10 actual SIGKILLs
total and two EOF exits planned. Three oracle methods and existing
regression matrix. Native anchor error/crash cuts follow acceptance.

Limit: process kill tests at one active append cut plus idle, not arbitrary
kernel write/power-loss or child-descendant fencing. No actual Pack,
no repair/adopt/delete/publication, no production C# backend. Production DEFER.

## Supervisor isolation correction (2026-12-02)

Original head 17db6953bfc35247e7dd2a137693d9cabfe074b2, run
46611070600, failed on both hosted ABIs at final child cleanup:
`unexpected live adopted child`. The original subreaper was enabled
before dotnet build and filesystem setup; orphaned build/setup helpers
are a plausible explanation, not a proven identity from the old logs.
Disable persistent build servers and activate the subreaper only after
all preparation. Require ECHILD at entry, after activation, before
each case and after known controller/worker cleanup. Record sealed child
boundary receipts; on any unexpected child record waitpid and available
/proc identity/group/state and fail, including unexpected exited children.
Do not signal unknown children or relax lease/contender/marker/image checks.
A real harmless live-child negative control checks strict rejection.
Integrate against the current main after #545 and run fresh exact-head
GitHub-hosted CI. No prior failed run is acceptance evidence; no recovery,
durability, antirollback or publication authority. Production DEFER.

Final qualification: exact b98e241a51499c6f98b55cc80a495e16ca2bf612, 20 applicable workflows PASS; run 46857218952, independent original artifact audit in #533 comment 7342789871. Both ABI ZIPs verified, 84 inner hashes, 16 no-child receipts, 6 cases and 12 actual images. Squash 0dd22474350729995ea88bbff013b16311251b03 exact tree. Production DEFER.
