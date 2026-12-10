# R1-C.3c.6c.8h — stateful quorum composition qualification

Status: IMPLEMENTED / QUALIFICATION PENDING / STATEFUL_QUORUM_COMPOSITION_ONLY.
Entry: #596 ACCEPTED at 7c3781333baa669609cccb0fd36d01df243ff84c;
main CI, CodeQL, R0 model 3/3 PASS. Refs #10 #133 #139 #144.
Tools only; no production API, dependencies, persisted identity or format change.

## Scope and trust boundary

Compose #593 fixed 3-of-4 non-equivocation, #595 bounded Merkle consistency
and #596 single stateful witness admission without modifying those contracts.
Prior art: https://c2sp.org/tlog-witness, https://c2sp.org/tlog-policy,
https://c2sp.org/tlog-cosignature, https://www.rfc-editor.org/rfc/rfc9162.html.
This is not CT/C2SP compatibility, consensus, distributed persistence,
trusted time, or a network protocol. Same-host shared UID and trusted
supervisor; four separate SQLite databases and signer keys. Separate log
key held by supervisor, only public key copied to worker directories;
no independent key isolation/administration claim.

Client-provisioned group policy pins exact scope, log SPKI fingerprint,
ordered four unique Ed25519 witness pins distinct from log pin, threshold
3. Per-member local policy is exactly the accepted #596 policy for that
scope/log/member. Domain-separated group digest and challenge bind group
digest, externally supplied session, candidate (scope/size/root), member.
No automatic enrollment, group negotiation, threshold reduction or
session freshness claim. Witnesses sign the #596 request and challenge;
they do not independently enroll or interpret the group policy. Group
policy verification is on the client. A client must supply its trusted
policy and session rather than accept them from a certificate.

Certificate contains 3 or 4 distinct member entries, each exact bounded
canonical request/receipt bytes. Re-authenticate candidate under member's
local policy and pinned log key, independently verify consistency proof
against request's old checkpoint, check local prior revision extent,
derive expected admitted/unchanged status and next local revision,
verify exact signed receipt binding including full request digest and
derived challenge under pinned witness key. No read receipt is a vote.
Reject all invalid extra entries and duplicate member identities. Revisions
may differ across witnesses; equal root/size/scope is mandatory for each
candidate. The expected old checkpoint in the request is not independent
client proof of witness state: the witness's honest durable admission is
an assumption. Group policy does not confer mutation/recovery authority.

For two size-three subsets of four the intersection has at least two
identities; with at most one equivocator and retained honest state, two
different roots at the same size cannot both obtain certificates. This
is a conditional same-size safety statement, not arbitrary-size semantic
history validity or liveness. Preserve #595 opaque subtree size alias
and #596 signed alias nonclaims: authentication and consistency do not
prove actual leaf cardinality or a malicious log's semantic correctness.
Historical certificate can still verify in its original collection context
after newer state exists; no global freshness. Two unavailable signers
block progress. No distributed consensus or automatic fork choice.

## Frozen experiment, per architecture

Two seeds, distinct scope and key set per seed; five synthetic payloads
(unique/repeating) and fork at ordinal four, common size-three prefix.
Four explicit signed size-one genesis, one log and four witness keys per
seed. Warm member 0 to size two. Member 3 advances to size three with
actual post-COMMIT SIGKILL before reply; separate readback and exact stale
replay conflict. Four admission/equal requests for common size-three
checkpoint in initial session, local revisions [2,1,1,1]. Same derived
challenge for member 3 readback and subsequent equal request in this
collection; operation and request digest must distinguish them. No
challenge uniqueness per invocation asserted; only collection binding.

Save closed old DB bytes. Split members 0,1 to size-five new and 2,3 to
size-five fork; opposite same-size candidates refused. Fresh old requests
all refused. Reverify old certificate only for its original session.
Restore member 2 old DB, advance to new in same split session; retain
archived fork receipt. Restore member 1, advance to fork; both archived
three-member certificates now verify (two equivocators, outside f<=1).
Restore members 0,1,2 to old state with keys retained; on fresh joint
session equal-size old receives three signatures, member 3 refuses.
All restores fsync/rename/directory barrier with exact before/after DB
hashes and logical state. No DB/private key export. Sequential collection
over actual subprocesses; same-member concurrency separately qualified
in #596, no new concurrency or cross-host claim here.

Nine stage/candidate pairs, all sixteen availability subsets per seed.
Pool sizes: initial 4; split new/fork 2/2; fresh-old 0; one-equivocator
new/fork 3/2; two-equivocators new/fork 3/3; joint-old 3. Expected valid
availability-row counts per seed 5,0,0,0,2,0,2,2,2. A pool of exactly
three receipts has two accepted availability masks but only one distinct
signer subset; the fourth member may be available without a matching
receipt. Distinct signer subsets counted per seed/stage: 5,0,0,0,1,0,1,1,1.
Two-equivocator and joint-rollback
acceptances intentional negative controls of safety/freshness assumptions.
Eleven full negative certificate inputs per seed: duplicate, wrong
session, foreign group policy, wrong candidate, mixed candidates,
read receipt, invalid extra, numeric member alias, mismatched receipt
to request, mixed sessions, substituted public-key inventory.
Both historical positives explicitly do not claim currentness.
Archive complete canonical raw requests/receipts, pre/post signed logical
states, PID/exit/cut marker, all subset entries, complete negative
certificate inputs, policy/public key and payload/genesis inventory,
terminal states, initial closed DB hashes for every rollback target,
exact-head summary and manifest. Preserve partial rows
on failure; summary/manifest only after gates. No production data.

Per host: 8 genesis, 10 keys, 52 worker calls (20 admitted, 8 unchanged,
2 read, 2 conflict, 18 invalid, 2 killed after commit with no reply),
30 witness receipts, 22 extension commits, 10 rollback replacements,
288 subset rows (26 valid, 262 denied; 18 distinct stage/signer-set
certificates), 22 negative certificate rows,
2 historical certificate rows, 8 terminal states. 382 evidence rows.
All previous applicable exact-head workflows unchanged; new hosted
Linux x64/ARM64; independent audit of BOTH original ZIPs reconstructs
full request/receipt signature binding, policy/session, Merkle roots
and proofs, state transitions and every subset/negative verdict.
Physical DB bytes and independent process observation not claimed.
Authority NONE / ACK UNKNOWN / Production DEFER. Next candidate:
separately qualify actual deployment/transport with explicit ownership,
then resource-side fencing. No provisioning or production adoption
authorized by this lab.
