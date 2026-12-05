# R1-C.3c.6c.4 — durable trust and rollback-domain contract

Status: ACCEPTED (#581) / DURABLE_TRUST_CONTRACT_ONLY.
Refs #10 #133 #139 #144; #580 accepted at 889d598276692914d67f8dd334280f41390285c3.
RFC-0001 §12.1, §12.6, §12.9 and §13.1–13.2. Production DEFER.

## Independent freshness boundary

An internally consistent local Ledger/Anchor/Pack and a valid hash chain do
not establish which prefix is current. A fresh process epoch, signed old
checkpoint or generation floor alone does not prove freshness either.
Require a separately provisioned authenticated **current** independent
witness with an atomic monotonic CAS contract over generation AND exact
commitment. Repository/source may share a rollback domain; witness must
not share either. Distinct domain IDs are not evidence of independence:
the independence and authenticated-current inputs are explicit model
assumptions supplied out of band, not claims derived from stored bytes.
No backend has been qualified. Missing, foreign, stale, unauthenticated
or unqualified witness must fail closed; never bootstrap a new witness
from observed Repository or source readback. The witness is not a derived
index and is not an authoritative Repository catalog.

Experimental domain-separated SHA-256 commitment binds Repository, Ledger,
candidate transaction, Pack ID/digest/length, suite, all three rollback
domain IDs, positive uint64 generation, count, tip and complete bounded
history digest. Exact match with independently current witness is
mandatory, not >= floor. Reject equal-generation fork, renumbered old
history, newer history at old generation, invalid history, and mismatch
of context. This is a lab serialization, no new persisted format,
signature scheme, public API or production trust interface.

## Modeled restart and uncertainty

Atomic source persistence before atomic witness CAS is a provisional
protocol for qualification, NOT an implementation of either barrier.
The owner independently supplies one strict valid history-frame
extension. Require exact old source and exact expected/current witness;
advance generation by one, fail on overflow. Four ordered cuts:
before local persistence -> old/old; after local before witness ->
new/old (deny); after witness before returned ACK -> new/new; after ACK
-> new/new. Do not repair, retry or auto-promote a mismatched pair.
The latter two cuts have equal stored bytes and different modeled ACK
provenance. Admission is point-in-time, not a durable execution permit.
No automatic append, adoption, delete, ref publication or ACK inference.

Reuse the accepted #576 one-shot proposal contract against independently
admitted checkpoint and synthetic observed Repository. This is not a
composition with physical lease or live source across a restart. All
successful reviews remain authority NONE / ACK UNKNOWN. The next physical
backend must also revalidate source under the #580 lease bracket.
If witness and all local objects roll back together, the prior valid
world and rollback world are indistinguishable; explicitly record that
counterexample outside the assumed independent-current boundary.

## Frozen evidence

Six accepted review seeds x five topology settings x seven source states
x five witness states x four observed Repository histories = 4200.
Only independent/authenticated topology and exact old/old or new/new
source/witness admit (48); only exact observed history also validates
(12). Independent oracle based on axes; witness commitments constructed
by separately implemented frame/hash reference. Include actual fixture
history bytes, domain provisioning, witness seals in fixtures.json.
Six seeds x four cuts x three observed histories = 72 cut rows; 54 admit,
18 validate, 18 modeled ACK-returned labels. All 4272 rows deny reuse,
authority NONE and ACK UNKNOWN. Six explicit joint-rollback
indistinguishability witnesses (not rejection evidence). Unit tests
cover binding/domain mutation, shared local domain, stale CAS, extension
extent/digest, same-generation fork, ambiguous local-only cut, overflow,
malformed inputs and equal post-witness/pre-ACK vs post-ACK state.
All old gates unchanged. Hosted Linux x64/ARM64 and Windows.
Exact-head matrix.jsonl, cuts.jsonl, limits.json, fixtures.json, summary.json
with SHA-256; require all applicable CI and independent original three-ZIP
audit reconstructing input chains, commitments, ordered axis/cut outcomes,
all file hashes and canonical cross-host byte equality.

## Backend selection gate

Local fsync/atomic replacement can establish local crash consistency but
not independent freshness. Two directories/volumes are insufficient
without a qualified rollback-domain contract. A trusted external atomic
CAS service is a candidate; require authenticated principal binding,
linearizable current reads, persistent generation, lost-ACK reconciliation,
independent backup/rollback policy and explicit unavailable semantics.
Hardware monotonic counters are another candidate only if bound to exact
checkpoint commitment with independent persistence and tested failure
ordering; counter alone insufficient. No selection, dependency, external
service, TPM access or production backend in this PR. If an independent
source cannot be qualified, automatic recovery must remain unavailable.
Next: concrete bounded restart/source persistence and witness CAS pilot
with independent domains clearly modeled or qualified; then fault cuts,
fencing and operation-specific recovery. Production DEFER.

Accepted at d73976c632160f99d5cba9bec8c20fda68f5e961; 45 applicable workflows PASS and [independent exact-head archive audit](https://github.com/definitely-stable/ChunkShift/pull/581#issuecomment-7441188551). Production DEFER.
