# R1-C.3c.6c.8a — distributed witness exact-key RBAC

Status: IMPLEMENTED / QUALIFICATION PENDING / ETCD_RBAC_ONLY.
Refs #10 #133 #139 #144; #587 accepted at e6df33ecd0a76c6682754c5522a2511c23b0f3f0; main CI/CodeQL/R0 3/3 PASS.

## Trust boundary

Same owned disposable hosted Linux three-voter cluster, pinned etcd and
etcdctl 3.6.17 and exact per-architecture tarball SHA256, accepted
separate peer CA, mTLS and strict MOD AND VALUE Client unchanged.
No public API or prior gate changes. See [gateway authentication](https://etcd.io/docs/v3.6/dev-guide/api_grpc_gateway/)
and [auth design](https://etcd.io/docs/v3.6/learning/design-auth-v3/).
JSON gateway does not support TLS Common Name authentication. Provision
four distinct CN-free (OU-only) clientAuth leaves and random disposable passwords, use
per-endpoint tokens from Authenticate with Authorization header, no
implicit retry or reconnect. Pin actual TLS server DER fingerprint,
hostname and trust chain. No keys/passwords/tokens in evidence; redacted
auth requests/responses and opaque role/endpoint token IDs, raw logs
kept private until checked for secret leakage. Tokens are bearer
credentials, not cryptographically bound to the TLS client leaf.
A fifth, separate native root CN leaf is used only for owned maintenance status.
The pinned etcd v3.6.17 accessController rejects nonempty client CN on
/v3/ after auth enable (HTTP 400 plaintext). Original x64 run failed at
first Authenticate after all 31 setup calls; response was not preserved
by the original JSON decoder. Require one explicit CN guard refusal per
endpoint using the pre-existing CN leaf and exact pinned plaintext.
This is not a permission denial, and arbitrary non-JSON errors fail.
The second hosted x64 run succeeded in obtaining four tokens, but an
absent-token Range without HTTP Accept returned 403/code 7, with the
pinned server log identifying internal witness-0-gateway as an unknown
RBAC user. The upstream AuthInfoFromTLS suppresses internal CN auth
when grpcgateway-accept is present. Send explicit Accept: application/json
on all normal requests and retain the exact 400/code 3 empty-user oracle.
Separately test absent Accept AND absent token, exact 403/code 7, once
per endpoint; do not count these as authenticated RBAC denials. Verify
full user list (only root/writer/reader/foreign) on all endpoints before
and after so no internal gateway CN has a user. This does not claim
server-side enforcement of Accept for arbitrary clients.
No root credentials in the normal writer/reader channels.

Root exclusively owns setup, genesis and policy inspection in this
experiment. Writer has exact READWRITE for six main keys, reader
exact READ for those keys, foreign exact READWRITE for six disjoint
secondary keys. No prefix, range or implicit permission. Setup 4 roles,
4 users, 4 role assignments, 18 exact-key grants; enable auth before
any genesis. Verify enabled, same auth revision, full user list, exact user role sets
and 18 grant entries across all 3 endpoints both before and after the
matrix. Auth policy remains unchanged. This is native RBAC, not a
CAS-only enforcement mechanism for a malicious authorized writer:
READWRITE permits other mutations of its own keys. Application Client
must still enforce exact MOD+VALUE and no failure write.

## Frozen operation matrix

Six #581 seed fixtures, each main and secondary key. Supervisor only:
12 absence reads, 12 genesis and 12 exact readbacks at revision 13.
Authenticate each of four roles separately at each endpoint (12).
Per endpoint wrong password, absent token, invalid token rejected
with exact HTTP/gRPC/message; certificate-free TLS1.2 handshake
negative independently requires explicit TLS alert. In addition require
the exact gateway CN guard refusal using the old CN-bearing certificate
per endpoint. No generic
transport failure, HTTP 200 or compare-false counts as RBAC denial.

Per endpoint and each non-root role, deny root role self-grant and
auth disable (18). Per seed on node i mod 3: reader/writer read current
main, foreign reads its own secondary. Deny 15 real operations:
reader CAS/Put/Delete on main; writer read/CAS/Put/Delete on foreign;
foreign read/CAS on main; reader foreign read; foreign compare,
foreign success and foreign failure branch in writer Txn; writer and
reader spanning ranges. Branch probes are deliberate raw adversarial
requests, not normal Client operations. Require 403/code 7 exact
permission denied and no KV data in errors. Then writer exact CAS
once on main, distinct stale fork CAS false, reader read new and
foreign read unchanged. No retry. All 12 keys through all 3 original
endpoints after matrix, exact seal/create/mod/version, revision 19.
Auth revision and policy still identical, final maintenance status
same members/leader/term and current revision. Three owned teardown
SIGKILLs. Superseded seal and same-host trust denied, no proposal,
authority NONE / ACK UNKNOWN / Production DEFER.

Per host: 334 gateway events (211 HTTP 200 incl 18 successful writes
and six stale compare-false, 111 HTTP 403 (108 authenticated permission denials + 3 no-Accept/no-token), 9 HTTP 400 (6 bad-password/
missing-token + 3 CN guard), 3 invalid-token 401); three explicit TLS negatives
outside gateway. Preserve actual sanitized request/reply, role, token
ID, explicit Accept header or deliberate negative omission, TLS version and leaf fingerprint, status, fixtures, raw public logs
and certificates, SHA256 manifest and exact-head summary. Full hosted
x64/ARM64 and every prior applicable gate, independent audit of both
original ZIPs must reconstruct policy, exact CAS and full operation
order, identities and certificate chain/purpose, all refusal classes,
redaction, final state and authority denial. No merge on incomplete
CI or original evidence.

## Nonclaims

No guarantee of CAS-only behavior by malicious writer, token binding,
credential rotation/revocation, expiry, exhaustive RBAC bypass proof,
native gRPC CN authorization matrix, lease API authorization, snapshot
restore, independent rollback domains, power loss or production backend.
No recovery authority. Next restore qualification after acceptance.
