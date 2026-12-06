# R1-C.3c.6c.7d — retained existing voter restart and catch-up

Status: IMPLEMENTED / QUALIFICATION PENDING / ETCD_MEMBER_REJOIN_ONLY.
Refs #10 #133 #139 #144; #586 accepted at afa7f26502973916bf8b65b65e28a575e5d27ac5.
Entry gate: all exact-head main push CI/CodeQL/R0 must PASS before PR.

## Scope and fault boundary

Use accepted three-voter Cluster, strict MOD AND VALUE Client, mTLS,
independent peer CA and separate member leaves, etcd/etcdctl 3.6.17 and
exact per-architecture archive SHA-256. No prior gate or production API
changes. Same disposable GitHub-hosted Linux host, not independent
rollback domains. See [failure modes](https://etcd.io/docs/v3.6/op-guide/failures/)
and [configuration](https://etcd.io/docs/v3.6/op-guide/configuration/).

Actual old leader SIGKILL, two original voters elect a new leader and
continue writes, then restart the original stopped member with unchanged
owned data directory, identity and transport config. No membership
mutation, snapshot restore, new token, force-new-cluster or data reset.
Only initial-cluster-state argument changes to existing on restart.
Check retained DB/WAL file and directory device/inode/mode and file
SHA-256/extent at two stopped-process observations, bounded 64 entries
and 256 MiB; reject links/nonregular entries, missing WAL/backend and
mismatched observations. Not proof against intervening mutation that
restores identical observations or a hostile supervisor. Archive hashes
and metadata only, not database/WAL contents.

## Frozen matrix

Six #581 seed histories, main and secondary key per seed. Explicit
absence reads, 12 genesis and readbacks on original leader, 36 current
reads via all three endpoints, revision 13. Capture full agreed status
as the restart applied-index floor. Original hosted x64/ARM64 both
observed applied 20 but restart HardState commit 19. Keep the floor
check unchanged; explicitly issue one separate exact MOD+VALUE CAS with
wrong MOD on first main key, correct old seal and fork candidate,
requiring compare-false and no KV write. Require subsequent unanimous
cut-barrier status at revision 13, same identities/term/leader and
strictly higher committed AND applied indices on each voter. No retry.
The restart log must cover the original floor (all genesis writes);
the later cut sample includes only the nonmutating barrier entry and
is used for nonregression and catch-up. A failed floor check still fails.
SIGKILL actual old leader and require dead-endpoint ConnectionRefusedError.
Capture two unchanged survivors, different leader/higher term, revision 13;
24 direct reads. While original PID remains dead, six exact main CAS on
new leader, revision 19; 24 direct reads via both survivors. Capture
unanimous survivor status and require unchanged retained directory.
Restart with distinct PID, same paths and credentials; poll only read-only
maintenance status within existing bounds. Require all original member
IDs/cluster, original endpoints, new leader and term unchanged, revision
19, nonregressing term/revision/raft counters, rejoining member's applied
index >= max pre-restart survivor committed index. Maintenance is not a
trusted current seal; all 12 keys through all three endpoints (36 reads)
prove exact current values, versions, creation/mod revisions. No retry.

Through the rejoined original member only: six distinct stale-main fork
CAS refused, six valid secondary-key CAS accepted, six stale-secondary
fork CAS refused. No failure writes, no retry. Revision 25; 36 final
current reads via all three members, final consistent status and unchanged
new leader/term. Deny superseded seal against new source and same-host
production admission, no advisory proposal, authority NONE / ACK UNKNOWN.
Four distinct owned PID SIGKILL exits (one cut, three teardown). On actual
restart log require existing-member startup markers, original IDs, no
force-new-cluster and retained commit index >= original sampled applied
index (restart floor before the nonmutating barrier).

Per host: 218 gateway events (37 transactions, 180 successful ranges,
one real connection refusal), 24 successful transactions (12 genesis,
six offline CAS, six through rejoined voter), 12 stale refusals and one separate pre-cut
barrier refusal. Seven accepted status stages (initial/before-cut/cut-barrier/after-cut/before-restart/
rejoined/final); archive all attempts, exact head summary, fixture seals,
case rows, process argv/PIDs/exits, original and restart logs, public
certs and full SHA-256 manifest. No private keys. Pure negatives for
retained inventory, restart markers and rejoin oracle. Exact-head
GitHub-hosted x64/ARM64 and every prior applicable gate; independent
audit of both original ZIPs reconstructs state and requests/replies,
member/cluster/term/applied barrier, PID lifecycle, retained inventory
observations and restart markers, TLS cert chain/purpose, evidence
integrity and authority denial. No merge on incomplete CI or audit.

## Nonclaims

No membership replacement, majority-loss recovery, snapshot install or
compaction catch-up qualification, network partition, in-flight write at
cut, power-loss, production independent domain, qualified backend,
RBAC, restore or production authority. No continuous leadership claim.
Production DEFER. Separate RBAC/restore, rollback-domain and native
lease composition gates remain.
