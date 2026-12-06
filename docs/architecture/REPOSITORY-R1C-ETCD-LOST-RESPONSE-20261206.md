# R1-C.3c.6c.7c — committed exact CAS with real lost response

Status: IMPLEMENTED / QUALIFICATION PENDING / ETCD_REAL_LOST_RESPONSE_ONLY.
Refs #10 #133 #139 #144; #585 accepted at 5e87acdb597f2e4225f7fd03281829a75941ffb2; main CI/CodeQL/R0 3/3 PASS.

## Scope and fault boundary

Reuse the accepted three-voter supervisor, etcd/etcdctl 3.6.17 and exact
per-architecture SHA-256, peer CA and separate member leaves, existing
Channel/Client and strict MOD AND VALUE compare. No prior gate changed.
All three owned processes stay live until teardown; one disposable
GitHub-hosted Linux host, not independent rollback domains.
See [KV guarantees](https://etcd.io/docs/v3.6/learning/api_guarantees/)
and [failure modes](https://etcd.io/docs/v3.6/op-guide/failures/).

One bounded TCP relay per lost call, bound to ephemeral loopback port,
one accepted downstream connection and one upstream connection to the
actual agreed leader. No TLS termination, private keys in relay,
plaintext injection, transparent failover or retry. The experimental
fault connection explicitly uses TLS 1.2 (existing minimum), retaining
CERT_REQUIRED, hostname verification, exact selected server DER SHA256
and accepted mTLS client credentials. Narrow profile makes TLS record
types visible without decryption; TLS 1.3 not qualified in this slice.
No TLS key logging. Actual socket identity bound to relay acceptance.
Before arming, complete actual HTTPSConnection TLS handshake; no
application bytes and no partial TLS record at boundary. Serialize
arming and forwarding under one lock. Arm before sending any HTTP
request; disable implicit reconnect. Forward one actual Client.cas
request, discard every server-to-client byte after arm. Require a
complete upstream TLS application record forwarded and subsequent
complete downstream TLS application record discarded, reconstructed
from the actual bounded encrypted TCP chunks. No response bytes
forwarded after arm. Require monotonic order of arm, request, drop,
direct observer, socket cut and client read failure. No synthetic
exception counts as proof of a fault; actual getresponse must fail
with a narrow EOF/reset class, not timeout, handshake or HTTP error.
A normal reply (even compare-false) is a hard failure.

## Frozen operation matrix

Six #581 seeds and two keys per seed. On agreed leader explicit absence
reads and 12 genesis, readbacks, six acknowledged pre-fault exact CAS.
All 12 keys through all three endpoints (36 reads); 60 healthy reads
total, revision 19, unanimous observed leader/term.

For each seed the old secondary snapshot is used exactly once for a
valid exact CAS to the new seal through a fresh relay. After the relay
has discarded a complete downstream application record, use a separately
provisioned clientAuth observer certificate and two direct linearizable
reads from the other two original voters, bypassing relay. Require exact
new seal, version 2, original creation revision, mod revision +1 and
pinned cluster/member/term. This proves the controlled operation's
commit independently of client receipt. Cut relay; actual client
getresponse fails without receiving HTTP status/body. Client remains
UNKNOWN, never False or SUCCESS. Do not retry the lost mutation.
A distinct fork candidate using the old snapshot must compare-fail
once (no failure write). Deny cached pair without authenticated
freshness, superseded seal against new source, and same-host admission.
No advisory proposal, authority NONE / ACK UNKNOWN. Observer is
independent of fault channel, not an independent rollback domain.

After six faults, revision 25, all 12 keys via all three original
members (36 reads) and unchanged observed cluster/leader/term.
Three exact SIGKILL exits only at teardown. Per host: 138 gateway
events, 108 successful ranges, 18 acknowledged pre-fault Txns,
6 real lost replies with independently observed commit, 6 distinct
stale fork refusals. No inference about unobserved/ambiguous outcomes.

## Evidence and gate

Standalone pure fragmentation, transcript mutation and real loopback
TCP gate tests; real mTLS HTTP transport control using a separate
ephemeral test CA (not etcd qualification). Hosted x64/ARM64 pinned
workflow plus every prior gate. Archive exact gateway requests/replies,
encrypted TCP chunks and reconstructed records, direction and drop/forward
decision, relay/client port identity, monotonic chronology, actual EOF
class, peer and observer certificate fingerprints, direct observer
replies, raw status attempts, process argv/PIDs/exits, all public certs,
logs, fixtures/seals, cases, exact-head summary and full SHA256 manifest.
No keys. Independent audit of both original ZIPs reconstructs contextual
seals, ordered request/revision transitions, TLS record reconstruction
and no downstream delivery, actual observer reads and identity,
process lifetime, OpenSSL chain/purpose/IP, manifest and authority
denial. No merge on incomplete CI or audit.

## Nonclaims

Ciphertext is not decrypted and cannot prove the lost HTTP reply's
exact plaintext; the independent observers establish the committed
state under the controlled single-writer fixture. No TLS 1.3 fault
qualification, arbitrary lost request, concurrent writer, quorum loss
during fault, member rejoin, rollback independence, power-loss,
RBAC, qualified backend or production authority. Production DEFER.
Next 6c.7d member rejoin after acceptance. Separate RBAC/restore,
domain and native lease composition gates remain.
