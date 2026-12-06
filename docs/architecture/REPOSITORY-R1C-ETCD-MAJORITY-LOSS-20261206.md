# R1-C.3c.6c.7b — majority loss on a live former leader

Status: IMPLEMENTED / QUALIFICATION PENDING / ETCD_MAJORITY_LOSS_ONLY.
Refs #10 #133 #139 #144; #584 accepted at b577a05cc89015bb3392e8e42b66c6a3643eecf9; main CI/CodeQL/R0 3/3 PASS.

## Scope and fault boundary

Use the accepted three-voter Cluster, mTLS credentials and Channel/Client
without changing previous gates. Pin etcd and etcdctl 3.6.17 and exact
per-architecture SHA-256 from #584. Separate peer CA, per-member leaves,
owned processes and data directories; all on one disposable hosted Linux
host. No automatic retry or serializable fallback. See [failure modes](https://etcd.io/docs/v3.6/op-guide/failures/) and [KV guarantees](https://etcd.io/docs/v3.6/learning/api_guarantees/).

Freeze six seed histories and two keys per seed, 12 genesis, six exact
pre-cut CAS, 60 successful linearizable reads including all 12 keys from
all three members. Revision 19. Select the actual agreed leader; cut
both followers sequentially with verified owned PID SIGKILL exits, no
in-flight KV operations. Keep former leader alive. Require actual mTLS
endpoint status before and after the isolated operation matrix: same
cluster and member, no leader, original revision 19, nonregressing term
and raft counters. Bounded read-only status polling, every attempt
recorded. Maintenance status is local diagnostic, not trusted read.

## Frozen isolated matrix

For each seed issue exactly two current linearizable reads (one per key),
one current exact CAS on the secondary key, one stale exact CAS on the
superseded main snapshot. Exactly 24 requests, each on one fresh TLS
connection to the still-live original leader. Require explicit HTTP 503,
gRPC code 14 and admitted etcd consensus-unavailable message, or exact
HTTP 504 / gRPC code 4 / "context deadline exceeded" (observed on the
original ARM64 Txn). Both require owned live survivor and prior leaderless
status; no local timeout is accepted. Reject normal responses (including
compare false), generic transport exceptions,
wrong identities or request shape, arbitrary error text, duplicate fields,
extra requests. Check actual wire request equals exact expected key,
MOD AND VALUE compares and no failure write. No retry; no automatic
bootstrap. All 12 CAS results UNKNOWN, never inferred not committed.
All 12 reads UNAVAILABLE; no trusted seal, no advisory proposal, no
production admission, authority NONE / ACK UNKNOWN. Same-host admission
negative control is not a trusted observation. Teardown survivor only
after final local diagnostic. No rejoin or inspection of storage used to
infer transaction outcome.

## Evidence and gate

Per host: 102 gateway events (78 healthy + 24 isolated), 18 successful
pre-cut transactions, 60 pre-cut ranges, zero successful post-cut calls.
Preserve actual request/reply, monotonic durations, accepted and rejected
status samples, process argv/PIDs/exits, all public certs, logs, fixture
histories/seals, cases, exact-head summary and full SHA-256 manifest.
No keys. Strict pure parser negatives plus exact-head GitHub-hosted
x64/ARM64 and every prior gate. Independent audit of both original ZIPs
must reconstruct seals, pre-cut state, exact isolated requests and error
classification, status identity, process lifetime and cut order, TLS
chain/purpose, archive integrity and authority denial. No merge on
partial CI or missing evidence.

## Nonclaims

No guarantee of absence of commit after an error, lost-response fault
injection, rejoin, rollback independence, power-loss durability, RBAC,
partition, qualified backend or production authority. Production DEFER.
Next 6c.7c real lost response, then 6c.7d rejoin. Separate RBAC/restore,
domain and native lease composition gates remain.
