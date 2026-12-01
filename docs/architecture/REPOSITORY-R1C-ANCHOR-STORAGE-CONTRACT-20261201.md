# R1-C.3c.2a — bounded local anchor contract and framing

Status: ACCEPTED / MODEL_ONLY (#531). Exact-head a351ea3984ac7462cce0dfc5c663ca5a0136dd49; ten applicable workflows PASS; model 46586329344 52/52 each hosted OS.
Refs #10 #133 #144. #530 accepted at 008b0500b6ed95a588da6fde98c401ca1899113c; qualified tree
fde7393b218c7dc452766651d2bb2d7b7d4dc68e equals c0d29f58d6f74256621304d9f940a20741f97221.
18 applicable workflows PASS. Run 46508707160 original artifacts
15420979853/15420729307 independently audited in preceding review: 280
internal hashes, 52 actual SIGKILL and two controls, 52 actual images,
416 model-only quarantine cells. Process termination, not power loss.

## Candidate support tier

Trusted local Linux ext4 x64/ARM64, stable exclusive private namespace,
one repository-wide serialized writer covering ledger, anchor and future
commit, nonrollback failure model. Process termination and selected
native errors are qualification scope. No hostile path, uncooperative
writer, joint rollback, power-loss, Windows storage, remote or public
format claim. Pure Python specification, no actual file or lock operations.
Repository ID and ledger ID independently provisioned immutable nonzero
256-bit values; do not extract expected identity from untrusted bytes.
Fresh read and virgin allocation are explicit model inputs, not guarantees.

## Experimental wire layout

160 bytes, big-endian integers: 0..7 magic CSALAB01; 8..9 version 1;
10..11 flags zero; 12..15 reserved zero; 16..47 repository ID;
48..79 ledger ID; 80..87 count (0..4096); 88..119 tip;
120..127 reserved zero; 128..159 SHA-256(domain
ChunkShift.AnchorLab.Record.v1 plus NUL and first 128 bytes).
Reject other versions, flags, reserved, foreign IDs, extent/checksum,
count overflow or wrong genesis tip. Count>0 tip must match exact
ledger replay before advance; decoding alone checks structural validity.
No MAC, signature or freshness proof. Ledger framing unchanged.

## Admission

Bootstrap separate from open/recover: independent virgin admission,
positively missing anchor, actual empty ledger (not absent), acknowledged
creation including parent barrier. Backend must enforce one-shot admission
across restart; pure planner does not allocate or persist a permit.
Missing anchor in existing namespace never authorizes bootstrap.
Advance requires fresh exact current anchor under exclusive lease, exact
old anchored bytes, positive live ledger append ACK, exactly one new
192-byte frame preserving all old bytes, valid full semantic replay.
Derive tip from replay, never from arbitrary caller digest. Correct
surviving bytes after lost append ACK cannot justify advance.

## Ordered write contract

Hold exclusive lease and stable parent from first check through final ACK.
Open held parent; check current; exclusive temp create; write proposed;
file fsync; close writer; exact temp readback/close; recheck current
against expected; install without replacement for bootstrap, atomic replace
only for advance; directory fsync; fresh current readback/close; exact
ledger recheck; close parent; return ACK. Temp and current share directory
and filesystem. Actual relative handle operations and native no-replace/
replace are C.3c.2b. Current-name update is anchor visibility only,
not Repository publication. No unlink/delete of ambiguous objects or
guessed retries. Non-ACK, failed comparison or cancellation stops the
invocation; subsequent OLD/NEW observations cannot resurrect live ACK.
Missing, unavailable, invalid, other, old/new distinct; prior absent
expected only for bootstrap. Model does not simulate physical survival.
No trusted recovery verdict or mutation permission. A new invocation
requires independent admission; reuse of plans in tests is not a permit.
Actual lease, ownership, bootstrap allocation, physical receipts, crash
survival and reconciliation remain unimplemented.

## Tests and next

Ten methods: independent wire offsets and count bound; 480 truncations,
3840 single-bit mutations of three records, trailing bytes, rehashed
malformed fields/foreign IDs; 32 bootstrap admission combinations;
invalid append/semantic transition; six relative observations; ordered
14-step sequences for bootstrap and two advances; 84 uncertain-step
outcomes and 42 pre-ACK cuts; stale and mismatched observations, forged
plan/wrong order/lease, lost final ACK despite NEW observation.
All existing preflight tests retained; exact-head hosted Linux/Windows
qualification and applicable regression gates. No production changes.
Next C.3c.2b concrete exclusive lease, bounded file I/O, exclusive
bootstrap install/atomic replace, directory barrier and fresh readback;
prove exact syscall order. C.3c.2c native error/process cuts; integrated
ledger/Pack/anchor and reconciliation; separate Catalog CAS.
Cross-block/rollover, provenance allocations, actual scale and CI
evidence retention remain production gates. Production DEFER.
