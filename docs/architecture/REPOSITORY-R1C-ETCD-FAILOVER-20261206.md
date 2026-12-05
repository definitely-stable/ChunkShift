# R1-C.3c.6c.7a — three-voter etcd leader failover

Status: IMPLEMENTED / QUALIFICATION PENDING / ETCD_LEADER_FAILOVER_ONLY.
Refs #10 #133 #139 #144; #583 accepted at 39d8088052c6a546ea6133d8c3d955b6ea50b695. Production DEFER.

## Scope

Qualify preservation of completed exact CAS across a real leader process
SIGKILL with surviving majority; no in-flight mutating call at the cut.
See [etcd failure modes](https://etcd.io/docs/v3.6/op-guide/failures/),
[status API](https://etcd.io/docs/v3.6/dev-guide/api_reference_v3/),
[transport security](https://etcd.io/docs/v3.6/op-guide/security/) and
[KV guarantees](https://etcd.io/docs/v3.6/learning/api_guarantees/).
Use the same pinned upstream v3.6.17 archive and per-architecture SHA-256
as #583, extract both etcd and etcdctl. No dependency or production
deployment. Three independent owned subprocesses, distinct data dirs,
six unique reserved loopback ports (release before spawn; a collision is
a test failure, not a retry), one fixed initial three-voter topology.
Client and peer traffic both mTLS; separate peer CA and per-member
serverAuth, gateway clientAuth and dual-purpose peer leaves.
Use accepted Channel/Client, exact MOD AND VALUE compare, no retries,
automatic failover or bootstrap from observed bytes. Maintenance polling
only uses read-only endpoint status; bound attempts and record all results.
The pinned etcdctl JSON printer uses numeric Go JSON fields, not the
gateway string-integer schema. Validate distinct voter IDs, cluster,
leader, term, revision, errors and applied/committed ordering. Select
actual leader by agreed observations, not launch order. Status is local
diagnostic, not proof of linearizable KV freshness or continuous leadership.

## Frozen operation matrix

Six #581 seeds, main and race key per seed (race is a legacy key suffix,
not a concurrent operation in this slice). Fresh revision 1. On actual
leader, explicit absent-key reads and supervisor genesis both keys, old
seal readbacks and one exact main CAS each. End at revision 19. Verify
all 12 keys via all three independent endpoint connections (36 actual
linearizable reads), then capture unanimous status. Kill actual leader,
require owned PID exit -SIGKILL and real transport refusal on its old
endpoint, without transparent retry. Remaining two must agree on same
cluster, original distinct member IDs, a different leader, higher term
and unchanged revision 19. Re-read all 12 keys through both survivors
(24 reads); every committed main value and still-old secondary value
must match exact pre-cut revision, creation revision and version.

On new leader, refuse stale main CAS using the pre-cut old seal; perform
one exact secondary-key CAS using the still-current pre-cut seal, then
refuse its superseded CAS. No retries of uncertain requests. Final
revision 25; read all 12 keys through both survivors (24 reads) and
require consistent final status. Actual teardown kills remaining two
members only after final reads/status; not quorum-loss evidence.
Check six conditional #581 advisory reviews; same-host production
admission must refuse. Authority NONE, ACK UNKNOWN.

Per hosted x64 and ARM64: 12 genesis, six pre-cut and six post-cut CAS
successes, 12 stale refusals (36 total Txn), 108 successful ranges
(including absent-key controls/readbacks), one dead-endpoint transport
refusal, 145 application gateway events, one leader cut and two teardown
exits. Four accepted status samples with all attempts preserved. Archive
actual per-call wire events, endpoint identity, stage and sequence, raw
etcdctl stdout/stderr/argv/exit, process args/PIDs/exits, all public certs,
server logs, fixture histories/seals, cases, summary and full SHA-256
inventory; no private keys. Pure status-parser negative controls across
hosted model OSes. All old gates unchanged. Require all applicable
exact-head CI and independent original two-ZIP audit reconstructing
fixture seals, ordered state transitions and gateway replies, observed
leader/term and identity transitions, process ownership/cut/teardown,
certificate chain and purpose, and evidence inventory.

## Explicit nonclaims

No lost-ACK network fault, quorum loss, member rejoin, partition, RBAC,
hostile administrator, independent rollback domain or power-loss proof.
All three members share a disposable host, supervisor and storage
failure domain. No production trust or fencing token, no actual
Repository mutation. Next 6c.7b majority-loss qualification; 6c.7c real
transport lost response; 6c.7d rejoin. Separate RBAC/restore/domain and
native lease composition gates remain. Production DEFER.
