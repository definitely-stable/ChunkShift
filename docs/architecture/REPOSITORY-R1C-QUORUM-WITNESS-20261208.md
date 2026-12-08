# R1-C.3c.6c.8e — signed quorum witness non-equivocation precursor

Status: IMPLEMENTED / QUALIFICATION PENDING / QUORUM_WITNESS_NON_EQUIVOCATION_ONLY.
Entry: #592 accepted at 0d3dc9678f7590fbdb05e36f366dbc76b16c4b4c; post-merge CI, CodeQL and R0 3/3 PASS.
Refs #10 #133 #139 #144; tools only; no production/public API or format changes.

## Rationale and limits

The #591 selective-rollback experiment demonstrated a current signed
reply can still report old state if signer storage rolls back. #592
qualifies a single local mTLS service with UID isolation, exact CAS and
lost response handling, not independent administration. No independently
managed remote hosts or trust roots have been provisioned; defer that
deployment. Investigate four witnesses with fixed threshold three and
one possible equivocator. With two size-three subsets of four, their
intersection contains at least two identities. Under at most one
equivocator and honest same-generation non-equivocation, two conflicting
certificates cannot both exist. Two unavailable or inconsistent honest
voters can stop progress. Do not lower threshold or auto-repair.

Prior art: C2SP witness cosigning and trust policy
(https://c2sp.org/tlog-witness, https://c2sp.org/tlog-policy,
https://c2sp.org/tlog-cosignature); RFC9162 Merkle consistency
(https://www.rfc-editor.org/rfc/rfc9162.html). This experiment is NOT an
implementation of those specifications: use the already accepted
contextual record and linear predecessor hash, not a transparency tree.
Quorum intersection is a safety condition, not a consensus or liveness
protocol. The signer trusts owner-provided transitions; not an
independent validation of repository history or correct leader choice.

## Contract

Exactly four distinct pinned Ed25519 public keys. Hash canonical
RFC8410 DER SubjectPublicKeyInfo (44 bytes, Ed25519 OID, no parameters);
do not count aliases or duplicate keys. Policy digest binds ordered
four fingerprints, scope (synthetic cluster ID) and fixed threshold 3.
New domain-separated vote binds complete policy digest, member index,
exact Record (including repository, ledger, witness domain, cluster,
generation, fence, commitment and predecessor) and challenge. Strict
canonical message and signature shape. Verify every presented vote,
including extra votes, reject duplicate members, substituted keys,
foreign policy, wrong record/challenge and invalid signature.
No dynamic membership, re-pin, threshold negotiation or fallback.
Canonical vote bytes must match the expected typed record: numeric aliases
(e.g. JSON true or 1.0 for integer 1) are denied even with a real pinned
signature. Pin and verify one bounded canonical DER snapshot; do not reopen
the caller-controlled public key path for signature verification. Regression
tests cover signed numeric aliases and deterministic key replacement at the
verification boundary. The trusted supervisor remains outside the threat model.

Each signer is a separate subprocess per operation, with its own
directory, signing key and persisted bounded anchor log. Reuse accepted
external-anchor worker for explicit genesis and exact previous-record
advance (fsync and readback); each vote reopens log and signs only its
exact current head. No mutation for a vote, no auto genesis or retry.
Supervisor holds all keys and can replace state; directories and
processes are on one hosted UID/filesystem. The physical experiment
uses selective rollback by trusted supervisor, not proof of actual
independent failure domains, concurrency between same-member workers,
network service composition, or hardware monotonicity.

## Frozen experiment per seed

Six existing durable-trust fixture seeds. Four separate signers, old
generation 1, distinct new/fork generation 2 commitments with same
predecessor. Five distinct challenges and distinct synthetic scope
per seed; intentionally reuse the split challenge inside ONE bounded
split-view scenario. The archived votes from this scenario are not
fresh observations in subsequent sessions.

1. Four explicit genesis and four old votes. Enumerate all 16
   availability subsets, five certificates accepted (four triples
   and all four).
2. Advance 0,1 to new, 2,3 to fork. Request both candidates from all
   four on split challenge. Each has two signatures, no certificate.
   A fresh old vote request to all four is refused. Honest split
   blocks progress; no automatic recovery or quorum reduction.
3. Explicit rollback signer 2 to genesis, advance to new and get
   new vote on same split challenge. Retain its earlier fork vote.
   New has {0,1,2}, fork has {2,3}: only new can reach threshold.
   This violates one signer's nonrollback premise; honest intersection
   still prevents two conflicting certificates.
4. Explicit rollback signer 1 to genesis and advance to fork; obtain
   fork vote on same split challenge. New archived set {0,1,2} and
   fork set {1,2,3} both verify. Two equivocators exceed assumed f=1;
   double certificate is an intentional negative control.
5. Roll back 0,1,2 to old with original keys retained, leaving 3 at
   fork. On genuinely new joint challenge, old obtains three votes.
   Even a fresh valid quorum certificate does not guarantee global
   freshness under quorum-wide rollback.
6. Reject duplicate identity, challenge replay, wrong record,
   invalid extra signature, key substitution and foreign policy.
   Previously valid initial certificate may still verify for its own
   old challenge; challenge freshness must be externally controlled.

For each of nine stage/candidate pairs enumerate 16 availability
subsets. Verify actual threshold certificates using OpenSSL; reject
insufficient subsets without converting a refusal into a vote.
Record all actual subprocess requests/replies/exitcodes/PIDs, exact
before/after log hashes, explicit supervisor replacement hashes and
terminal log bytes. Independent audit reconstructs contextual seals,
policy and vote domains, checks all actual signatures, exact worker
sequence, final logs, all subset verdicts and counterexamples.
No private key export. Preserve partial evidence on failure;
summary/manifest only after all gates.

Per hosted architecture: six seeds, 24 public keys, 192 worker calls
(54 precise refusals), 78 real votes, 30 physical rollback replacements,
864 subset observations (78 certificate-valid / 786 denied), 36
malformed/binding certificate negatives. Valid certificate rows:
initial-old 30; one-equivocator-new 12; two-equivocators-new 12;
two-equivocators-fork 12; joint-rollback-old 12. All others zero.
The word accepted in a row means certificate syntax/cryptographic
threshold only, never repository admission or ACK.

## Acceptance

New exact-head hosted x64 and ARM64 workflow; every previously
applicable gate unchanged and required. Independent audit of BOTH
original ZIPs before merge. Authority NONE / ACK UNKNOWN / Production
DEFER. No distributed consensus, independent physical or administrative
domains, trusted time, quorum-wide rollback resistance, network
composition, resource-side fencing or native lease integration.
Next candidate: explicit transparency consistency proof qualification,
then independent deployment and resource-side fencing, subject to
separate acceptance and infrastructure decisions.
