# R1-C.3c.6c.8b — snapshot restore and rollback detection

Status: IMPLEMENTED / QUALIFICATION PENDING / ETCD_SNAPSHOT_RESTORE_ONLY.
Entry: #588 accepted at f2194bbb9d3dab03716333b8ed8c92e81d4536ad; post-merge CI, CodeQL and R0 3/3 PASS.
Refs #10 #133 #139 #144; no production/public API changes.

## Contract and boundary

Use pinned etcd/etcdctl/etcdutl 3.6.17 from the same upstream tarball
verified against the accepted per-architecture SHA256. Three original
voters, two separate three-voter restore incarnations, different
endpoints, tokens and member/cluster IDs; all on one disposable hosted
Linux machine. Reuse accepted exact MOD+VALUE Client, AuthChannel,
Cluster supervisor, distinct peer CA and separate native-root and
CN-free gateway clientAuth identities. The lab deliberately copies
the same ephemeral TLS credentials to the restored processes so mTLS
alone cannot distinguish their incarnations. No token from the source
is sent to either restored cluster; acquire fresh tokens under restored
RBAC. No previous code or workflow changes.

See [disaster recovery](https://etcd.io/docs/v3.6/op-guide/recovery/),
[etcdutl snapshot implementation](https://github.com/etcd-io/etcd/blob/v3.6.17/etcdutl/snapshot/v3_snapshot.go)
and [gateway authentication](https://etcd.io/docs/v3.6/dev-guide/api_grpc_gateway/).
The snapshot's appended SHA256 checks accidental corruption, not
freshness or authenticity. A revision bump is not a KV update.

## Frozen operation matrix

Source: preserve the entire accepted 334-operation RBAC matrix with
six seeds, 12 genesis at revision 13, full policy and auth negatives,
108 authenticated PermissionDenied, strict six successful CAS and
six stale refusals to revision 19. Insert read-only native status and
actual etcdctl snapshot save under native root at revision 13 before
any advance; etcdutl snapshot status must agree, verify appended
SHA256 and bounded 64 MiB snapshot, record full file and payload hashes.
Do not export database, WAL, snapshot, private credentials or tokens:
snapshot contains auth verifier data. Corrupt only a separate copy's
checksum trailer and require independent checksum refusal plus actual
etcdutl exit 1 with expected/got SHA256 error, no start of that copy.

For plain and bumped profiles, restore each of three fresh data dirs
from the same saved bytes using etcdutl without --skip-hash-check,
unique topology and token. Check snapshot digest before every restore
and afterward, exact successful restore log markers (pinned etcdutl
3.6.17 emits tab-delimited zap console lines, optional bbolt logger,
structured JSON fields; reject malformed framing, duplicate JSON
keys, incorrect paths, missing/repeated/reordered markers and
fatal/error levels). First hosted run on both architectures completed
source RBAC, snapshot checksum negative and one physical plain restore,
but the original JSON-lines-only decoder rejected its console log.
Correct the oracle without relaxing restore proof. Plain has no
bump; bumped uses --bump-revision 1000 --mark-compacted, require
exact 13 -> 1013 and compaction markers on all three. Start original
mTLS supervisor on initialized restored dirs, require native status
agreement and completely new cluster/member IDs across incarnations.
Keep source live, no operations on it while clone controls execute.

For each clone: original passwords still authenticate, new tokens
per endpoint, wrong-password/no-token/no-Accept/invalid-token/CN
and TLS handshake negatives as in #588. Full exact role/user/grant
inventory, auth enabled and identical auth revision before and after;
no auth setup or re-grant on the restored cluster. Read all 12 old
keys directly from all three endpoints with exact original value,
generation, mod/create revision and version. Original cluster-pinned
Client performs read-only probes on all six main keys at each endpoint:
actual valid mTLS HTTP 200 response from wrong cluster, then exact
Client rejection. Never issue a mutating call with the original pin:
checking a reply header cannot undo a write.

For each of 18 observations per clone, use source's last exact state
as trusted lab comparison. Cluster identity differs in both profiles,
plain global revision 13 fails floor 19, bumped 1013 passes, exact
seal and key state fail in both. Reject with the same-ID counterfactual
too, even when revision passes. New source + old witness rejected,
same-host old source + old witness rejected; independent-current
model admits matching old pair only under its unproved premise.
No claim of an independently protected floor or witness.

Repeat all 108 authenticated RBAC denials per clone (including both
Txn branches and spanning ranges) before deliberate mutation. Explicit
historical read at revision 19 for each main key: plain exact future
revision HTTP400/code11; bumped exact compacted HTTP400/code11.
No historical fallback in normal Client. Then intentionally re-pin
a disposable, isolated lab writer to each restored cluster and
demonstrate six real exact old MOD+VALUE CAS to the distinct fork
commitment; six subsequent stale CAS false. This is a counterexample,
NOT permission to restore/re-pin in production. Even counterfactually
matching cluster ID and nonregressing revision cannot admit the
equal-generation divergent commitment. Final 36 exact readbacks per
clone; revisions 19 and 1019 respectively. Source remains revision
19 with its original new seals and untouched secondary keys in all
36 post-restore reads. Nine distinct owned process lifetimes, actual
SIGKILL teardowns, no restore of source or membership mutation there.

## Acceptance

Per host 964 gateway events: source 370 (247 HTTP200, 9 HTTP400,
3 HTTP401, 111 HTTP403), plain and bumped each 297 (168 HTTP200,
15 HTTP400, 3 HTTP401, 111 HTTP403); 9 additional TLS negatives.
36 original-pin read refusals / rollback observations, 12 deliberately
re-pinned fork successes, 12 historical refusals; six contextual
seed histories with old/new/fork seals. Three separate sanitized
timelines, nine process logs, original public certs, fixture and
case rows, exact-head summary, manifest; snapshot only hash/status
and command evidence (not raw bytes). All normal auth and KV calls
reuse strict one-connection channels, no retry. Full prior workflow
inventory plus new hosted x64/ARM64 restore gate; independent
original two-ZIP audits reconstruct exact request sequence and
states, compare actual identities, check command evidence, TLS/RBAC,
rollback and fork classifications, digest/manifest, and no authority.
No merge until complete evidence and all applicable gates pass.

## Nonclaims

Authority NONE / ACK UNKNOWN / Production DEFER. No production restore
procedure, arbitrary snapshot authenticity, protected external epoch,
independent rollback domains, continuous lease qualification for
restored backend, token binding, malicious-writer CAS-only enforcement,
watch replay qualification, power-loss durability or actual same-ID
restore attack. Same-ID and equal-generation tests are explicitly
counterfactual gate checks; physical restore creates new identities.
Next independent rollback-domain qualification and native lease
composition after acceptance.
