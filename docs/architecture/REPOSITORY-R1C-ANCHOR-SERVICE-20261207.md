# R1-C.3c.6c.8d — independently administered anchor, bounded service precursor

Status: IMPLEMENTED / QUALIFICATION PENDING / ANCHOR_SERVICE_UID_CAS_ONLY.
Entry: #591 accepted at c39f15094ffa5ea32f1ab0dac1779d6d18fd1032; post-merge CI, CodeQL and R0 3/3 PASS.
Refs #10 #133 #139 #144; tools only; no production/public API or format changes.

## Deployment choice and trust boundary

A genuinely independent rollback domain requires separately administered
state, credentials, backup/restore policy and failure boundaries. Two
GitHub-hosted jobs are separate VM allocations, not evidence of independent
administrators or guaranteed physical failure independence. Private
networking requires an overlay/gateway or configured private network;
do not deploy public tunnels or persistent services from this PR.
Use a real loopback TCP service, separate effective Linux UID (nobody)
with zero effective capabilities, protected 0700 directory and 0600
state/signing/TLS keys, root-owned parent and code/config. Client UID
cannot use privileged operations during DAC probes; the trusted lab
supervisor has passwordless sudo and can override the boundary.
Therefore neither independent administration nor interhost connectivity
is qualified by this slice. No user/production secrets, no external
connections except normal CI, no new production dependency.

References:
https://docs.github.com/en/actions/concepts/runners/private-networking
https://docs.github.com/en/actions/reference/runners/github-hosted-runners
https://man7.org/linux/man-pages/man7/capabilities.7.html
https://www.rfc-editor.org/rfc/rfc8446.html
https://www.sqlite.org/isolation.html
https://www.sqlite.org/lang_transaction.html

## Wire and transaction contract

One bounded canonical JSON request and response per TLS connection;
four-byte unsigned big-endian size, 1..4096 bytes; exact shape and
slot, 256-bit fresh challenge, no reconnect, application retry or
early data. TLS >=1.2, certificate chain + server IP SAN + pinned actual
server DER fingerprint, mandatory client certificate, pinned actual
client DER fingerprint to role (owner: genesis/read; two writers:
advance/read; reader: read; foreign: none). Separate CA for negative
client cert. Server signs canonical response with Ed25519 over a new
domain, SHA256 of full canonical request (includes slot, op, expected
digest and proposed record), challenge, actual client fingerprint,
exact status and returned record. Signer public key provisioned by
trusted supervisor, generated under service UID; no auto-enrollment
or re-pin. TLS bootstrap certificates are provisioned by the trusted
supervisor; server TLS key removed from client directory afterward.

Use accepted external-anchor record/transition oracle without changes.
Explicit owner genesis only for absent slot. SQLite standard library
backend, DELETE journal and synchronous FULL. Existing DB opened rw,
no auto-creation. BEGIN IMMEDIATE before mutation comparison, read
exact stored history/head digest, validate hash chain, exact expected
digest and same context/cluster, generation/fence +1, distinct
commitment; SQL UPDATE includes exact previous digest and history in
WHERE. Commit before signing a successful result. Concurrent handlers
use separate SQLite connections, no application retry; read transaction
observes committed snapshot. This is serialized local single-service
CAS, not distributed consensus, and no power-loss claim. The owner
chooses authoritative transitions; writers can propose valid divergent
forks. Existing strict etcd MOD+VALUE CAS and all previous gates are
unchanged.

## Frozen experiment (each hosted architecture)

Six accepted fixture seeds, two slots per seed (race and lost).
For every slot: signed missing read, foreign read denied, reader
genesis denied, explicit owner genesis, duplicate genesis conflict,
owner/reader advance denied, foreign-cluster advance invalid,
exact old read. In race slot two distinct authenticated writers submit
different valid generation-2 records with same expected digest; server
barrier proves both arrivals precede either result. Exactly one
transaction succeeds; other is conflict. In lost slot supervisor
preselects fault challenge: successful COMMIT and readback history
recorded before closing actual TLS connection without sending any
application response bytes. Client observes empty EOF, UNKNOWN,
never retries; separately authenticated reader observes exact new
record. A different stale CAS is rejected in each slot.

Physically replace three client files (repository/source/witness) via
accepted fsync/rename/readback helper. For each slot verify fresh
signed read of winner while local old triple rejects; winner triple
matches conditionally; stale fence rejects even with winner bytes.
Twelve slots, 36 observations, 24 denials, 12 matches. Each slot
also rejects replay under a different challenge and under a different
client certificate identity. The synthetic cluster IDs are not etcd
cluster IDs. No actual etcd invocation in this slice; prior etcd
workflow remains mandatory.

Eight real EACCES probes: read/write service signing key, database
and TLS private key as client, rename protected service directory
as client, read client writer key as service. Both UIDs nonzero and
different, actual /proc service UIDs and effective capabilities.
No private key/DB export. Stop first owned service cleanly, start
second with retained database and signing identity without --init,
same device/inode/UID/mode inventory for directory, DB and keys,
verify all twelve exact final records with fresh signed reads.
Two distinct PIDs; four actual TLS handshake refusals (missing
client cert and wrong CA per process lifetime), exact reasons.

Per host: 186 authenticated RPC, 180 signed replies and six EOF;
84 committed/observed ok results (78 signed), 30 conflict, 48 denied,
12 missing, 12 invalid; 24 mutating commits (12 genesis + 12 advance),
six races and six deliberate post-commit response drops. 36 rollback
observations, 12 restart reads, 24 proof replay/peer-binding denials.
Evidence: exact request/reply, server events with ordered sequence,
monotonic timestamps, actual peer fingerprint and TCP source port,
committed history bytes, six explicit zero-byte drop events, public
certificates and signing key, fault plan, fixture/local bytes, UID
and lifecycle observations, exact-head summary and manifest.
Server log result events follow commit; concurrent scheduling may
reorder reporting of two completed transactions, so use actual
arrival overlap, unique winner and exact subsequent read instead
of asserting log order equals commit order. Preserve partial evidence
on failure, no qualification summary before all gates.

## Acceptance and nonclaims

Full previous workflow inventory and new exact-head hosted x64/ARM64
gate; independently audit both original ZIPs, not just summary.
Reconstruct contextual commitments and transitions, verify signatures,
role/certificate bindings, complete operation matrix, race overlap,
lost-response result/drop/read chain, UID and restart evidence,
manifest and no private keys.

Authority NONE / ACK UNKNOWN / Production DEFER. No actual independent
administrative or physical domain, cross-host traffic, concurrent
multi-process server writers, TPM, quorum consensus, resource-side
fencing, native lease composition, power-loss proof, automatic
re-enrollment or production recovery. Lost response injection is a
controlled server-side omission after commit, not a network proxy
fault. DAC checks only unprivileged actors; shared privileged CI
supervisor can alter service and state. A joint rollback with signer
retained remains the #591 counterexample; this lab does not claim
to eliminate it. Next real two-host independently provisioned
deployment needs separate approved infrastructure/trust/backup
ownership, no auto-provisioning from repository.
