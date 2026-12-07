# R1-C.3c.6c.8c — independent rollback-domain qualification, first bounded experiment

Status: IMPLEMENTED / QUALIFICATION PENDING / EXTERNAL_ANCHOR_SELECTIVE_ROLLBACK_ONLY.
Entry: #589 accepted at a04b170439089f7c5dd0ec66d8423c693a596681; post-merge CI, CodeQL and R0 3/3 PASS.
Refs #10 #133 #139 #144; tools only; no production/public API or format changes.

## Mechanism selection

* TPM 2.0 NV counter (TCG TPM Library Part 3, TPM2_NV_Increment):
  monotonic hardware state, not itself an exact contextual commitment.
  Clear/replacement, authorization, write endurance, crash ordering and
  binding to protected state need separate qualification. Hosted runner
  availability and independent physical hardware are not assumed.
* External commitment anchor: exact current expected state under a
  separate trust/rollback boundary, minimal first experiment.
* Monotonic fencing: resource must enforce current token at the
  protected operation, not merely check a token before a later write.
* RFC 9162 transparency logs: inclusion/consistency proofs establish
  append-only extension, not freshness by themselves.
* C2SP witness cosigning and trust policy: distinct independently
  managed witnesses can constrain equivocation, but old valid signatures
  and joint rollback still require freshness and trust policy.
  For equal-weight quorum size q among n, with up to f equivocators,
  2q-n>f ensures honest intersection, q<=n-f permits availability
  under f unavailable members. This is not a consensus protocol.
  2-of-3 does not tolerate one equivocator; 3-of-4 meets both inequalities.
  Exhaustive pair intersection tests for n=1..8; 204 parameter rows.

References: https://trustedcomputinggroup.org/resource/tpm-library-specification/
; https://www.rfc-editor.org/rfc/rfc9162.html ;
https://c2sp.org/tlog-witness ; https://c2sp.org/tlog-policy ;
https://research.google/pubs/the-chubby-lock-service-for-loosely-coupled-distributed-systems/ .

## Frozen experiment

Six accepted durable-trust seed fixtures; contextual commitments of old,
new and divergent fork independently constructed via existing reference
seal. Three actual replaceable files represent repository ledger, source
history and witness seal. This slice does NOT operate on an actual etcd
cluster or full Repository. Those previously accepted experiments remain
unchanged and mandatory regressions.

Separate sequential subprocess per anchor operation on the same hosted
Linux UID/filesystem. Six distinct ephemeral Ed25519 keys; public keys
only in evidence. Canonical domain-separated signed challenge/record.
Record binds repository, ledger, witness domain, synthetic cluster
identity, generation, fence, exact commitment and previous record hash.
Explicit genesis only when absent. Owner-supplied advance requires exact
previous digest, same context/cluster, generation and fence +1, distinct
commitment; no enrollment, recovery from local observations or implicit
repair. The trusted owner determines which transition is authoritative;
the anchor does not validate semantic history extensions. Bounded log
append, file fsync, directory fsync at genesis, exact readback. No
concurrent writers or crash/power-loss durability qualification.

For each seed: missing log read refused; genesis and fresh old proof;
advance; stale CAS and duplicate genesis refused without log change.
Physically replace local files through fsync + rename + directory fsync
and exact readback. With retained new anchor and fence 2, all eight
old/new triples: only all-new matches. Also reject all-fork at equal
generation, foreign cluster, stale fence with all-new contents.
Fresh challenge rejects replay of old proof and relabelled nonce with
unchanged signature. Finally deliberately replace anchor log with old
bytes while retaining signing key; all-old plus fence 1 and newly signed
fresh challenge MATCHES. This is a joint rollback indistinguishability
counterexample, not a production admission. Restore new log only as
an explicit isolated control, then fresh proof matches new.

Per host: 72 observations (48 selective + 6 each fork, foreign cluster,
stale fence, joint rollback), 60 retained-anchor denials, 6 retained
matches, 6 joint rollback matches, 114 sequential subprocess calls
(96 success, 18 precise refusal), 96 unique challenges, 12 proof replay/
relabelling denials, 204 quorum rows, six public keys and 12 log images.
Evidence: fixtures with exact history bytes, cases with actual local
file bytes, timeline of worker requests/responses/PIDs and anchor
replacement hashes, public keys/logs, OpenSSL version, exact-head
summary and manifest. No private keys. On failure preserve partial
evidence but no acceptance summary/manifest.

Hosted x64/ARM64, all previous applicable workflows unchanged.
Independent audit of both original ZIPs required before merge:
reconstruct commitments, record chain, exact request order, verify
all public Ed25519 signatures, challenge uniqueness, independent gate
vectors, joint rollback limit, quorum inequalities, byte and manifest
hashes. No merge on incomplete CI or audit.

## Explicit nonclaims

Authority NONE / ACK UNKNOWN / Production DEFER. Conditional match is
not admission; no proposal, resource mutation, lease composition,
automatic re-enrollment, physical independence, protected TPM epoch,
network authentication, distributed quorum implementation, concurrent
CAS, power-loss guarantee or production fencing enforcement.
Same UID can replace anchor and signing key. Signatures establish
authenticity of the responding key, not persistence of current state.
Next: independently administered anchor deployment qualification and
resource-side atomic fencing under native lease, only after this
bounded experiment is accepted.
