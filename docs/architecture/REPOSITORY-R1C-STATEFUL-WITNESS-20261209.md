# R1-C.3c.6c.8g — stateful witness admission qualification

Status: IMPLEMENTED / QUALIFICATION PENDING / STATEFUL_WITNESS_ADMISSION_ONLY.
Entry: #595 accepted at 20de6de8743eba999ab9416ed6d2791dbb898e2a;
main CI, CodeQL, R0 model 3/3 PASS. Refs #10 #133 #139 #144.
Tools only; no production API, dependency, persisted identity or format change.

## Contract

Compose accepted #595 bounded consistency verifier, #593 canonical DER
pinning and #592 SQLite DELETE / synchronous FULL transactional profile.
Prior art: https://c2sp.org/tlog-witness@v1.1.0,
https://www.rfc-editor.org/rfc/rfc9162.html,
https://www.sqlite.org/lang_transaction.html and
https://www.sqlite.org/atomiccommit.html. No CT/C2SP wire compatibility.
One externally provisioned policy per database: exact scope and distinct
log/witness Ed25519 SPKI pins. Distinct domain-separated signed log
checkpoint and witness receipt; signature covers policy, complete typed
checkpoint; receipt additionally covers request digest, challenge, exact
status and local revision. The same canonical key snapshot is pinned and
verified. Explicit authenticated size-one initialization only; missing
database does not enroll. Trusted supervisor supplies policy and keys;
all processes share UID and administrative domain.

Existing database opened rw; authenticate retained envelope each time.
BEGIN IMMEDIATE precedes read/compare for admission. Exact expected
scope, size, root AND revision must equal retained checkpoint. Candidate
must be signed by pinned log, with same scope/policy; strict Merkle proof
verification. Equal checkpoint + empty proof is unchanged, no revision
advance; smaller or same-size different root denied. UPDATE includes
exact old revision, envelope and policy; COMMIT before receipt signing.
SQLite errors are not CAS conflicts. No application retry. A read receipt
is an observation of a committed snapshot, not global currentness.
Revision is local and can roll back along with database. No signature
before persistence; no power-loss or independent storage proof.
Definitive local conflict/invalid/auth-denied responses are unsigned lab
verdicts, not an authenticated network protocol. Missing response is
UNKNOWN, not failed. Exact old request replay after commit conflicts;
fresh signed readback then equal request reconciles without mutation.

## Frozen physical matrix per host

Two deterministic seeds, four separate provisioned scopes/databases and
fresh distinct log/witness keys per seed (eight genesis, 16 keys).
Eight-leaf unique/repeating synthetic payloads and a conflicting branch.
Each subprocess has a fresh connection, no private key export. All calls
archive raw canonical request, actual reply, PID, exit code, pre/post
state and marker observation. Two actual overlapping process races:
both workers ready before either released, different valid extensions
with same expected checkpoint, exactly one admitted, one conflict,
exact subsequent read. Two SIGKILL before COMMIT (after SQL UPDATE) and
two SIGKILL after COMMIT (before receipt); marker and parent kill, no
reply; separate process observes retained old/new state, respectively.
No retry of an ambiguous operation except explicit stale-replay negative.
Two clean database snapshots restored by supervisor (fsync+rename+
directory barrier), signer and policy retained; fresh old read and
re-advance intentionally demonstrate rollback limitation. Two genuinely
log-signed opaque size aliases accepted (8f nonclaim); actual four-leaf
root at that claimed size conflicts with the admitted root. Authentication
does not prove a malicious log's actual cardinality or leaf semantics.

Per host: 56 worker calls, 26 witness receipts (14 read, 8 admitted,
4 unchanged), 10 conflict, 8 invalid, 8 authentication denial, 4 killed
without response. Ten extension commits including two post-COMMIT cuts;
eight explicit genesis, two races, two rollback replacements and eight
terminal states; total 68 evidence rows. Normal case tests tampered
size/root, foreign scope, wrong signer, invalid proof, rollback and
same-size fork. In addition to jointly stale CAS, exercise wrong revision
with exact checkpoint and wrong checkpoint with exact revision, using
otherwise valid extension proofs. Unit tests cover exact canonical shape,
revision aliases, duplicate fields, distinct pins and missing DB, as well
as signed receipt binding (alternate challenge, genuinely signed numeric
aliases, wrong status/request digest, wrong signer and substituted pin). Export full public key
inventory, synthetic payloads, signed initial checkpoints, state
envelopes, exact request bytes, receipts, hashes of replaced DB bytes,
summary and SHA-256 manifest. Preserve partial evidence on failure;
summary/manifest only after all gates. No private keys or DB files.

## Acceptance

New exact-head hosted Linux x64 and ARM64 plus all previous applicable
workflows unchanged. Independent audit of BOTH original ZIPs reconstructs
policy/log/witness signatures, checkpoint roots and proofs, exact
operation inventory and state transitions, cut/race/rollback observations
and terminal states. No claim to independently prove physical process
events from JSON alone; hosted run and original evidence are observations.
No network service, independent UID/admin/physical domains, distributed
consensus, power-loss proof, global freshness, actual cardinality,
semantic record validation, fencing or native lease integration.
Authority NONE / ACK UNKNOWN / Production DEFER. Next: separately
qualify stateful witness composition and independent deployment before
any resource-side fencing or production promotion.
