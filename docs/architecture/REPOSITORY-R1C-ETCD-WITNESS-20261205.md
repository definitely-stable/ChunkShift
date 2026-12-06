# R1-C.3c.6c.6 — concrete etcd witness protocol pilot

Status: ACCEPTED (#583) / ETCD_WITNESS_PROTOCOL_PILOT_ONLY.
Refs #10 #133 #139 #144; #582 accepted at 08815df83b21ffb5bfaf7a3296187b5a1b3ece98. Production DEFER.

## Backend selection and limits

A local file, SQLite WAL, local TPM counter without exact independent
commitment, or same-host witness cannot establish current independent
history. etcd is a concrete candidate because the v3 KV API offers
linearizable range reads and atomic compare/transaction operations.
A snapshot restore can regress application history: even revision bump
does not recover lost values. The actual deployment's backup, restore,
administrator and failure domains must be qualified independently.
See official [KV guarantees](https://etcd.io/docs/v3.6/learning/api_guarantees/),
[API](https://etcd.io/docs/v3.6/learning/api/),
[transport security](https://etcd.io/docs/v3.6/op-guide/security/),
[gateway](https://etcd.io/docs/v3.6/dev-guide/api_grpc_gateway/) and
[disaster recovery](https://etcd.io/docs/v3.6/op-guide/recovery/).

Use exact upstream [v3.6.17](https://github.com/etcd-io/etcd/releases/tag/v3.6.17)
released 2026-11-18; pin both Linux archive SHA-256 from release asset
metadata in dedicated CI. No package reference, vendoring, service
deployment, production dependency or public API. Only disposable
single-member loopback etcd, generated ephemeral mTLS CA/server/client
certificates, hostname checking, no private keys in artifact. The internal
gRPC gateway uses a separate clientAuth-only leaf via --client-cert-file
and --client-key-file; the server remains serverAuth-only. Verify both
purposes and reject the server-only leaf as a client certificate. mTLS proves
transport certificate validation, not application principal authorization:
gateway does not support TLS CN authentication; RBAC and credential
lifecycle remain unqualified. All requests use one trusted lab client.
Peer traffic loopback only; no multi-node consensus/quorum qualification.

## Concrete protocol

Use one independently provisioned key per candidate, exact canonical
Witness(domain,generation,commitment) as value. Genesis is a separate
supervisor-only absent-key transaction, never automatic on read.
Current read uses exact key, default linearizable range (no historical
revision, no serializable read); validate pinned cluster identity, key,
value, modification and creation revisions, version and absence of lease.
CAS compares BOTH modification revision and exact old seal bytes, writes
only generation + 1 via one atomic Txn; failure branch has no operation.
Transport bounded, verified TLS, no redirect, proxy, retry or cached fallback.
No automatic retry after uncertain result. The lost reply in this pilot
is explicit discard of an actual successful result at the application
boundary, not network loss before server ACK. Readback proves current
value only, not whether the original caller saw ACK.
Two concurrent actual independent connections contest one old version
with different legitimate history commitments; exactly one succeeds.
Actual SIGKILL and restart on same data dir; compare exact stored key
value and revisions. No reset, repair or auto-promote. The cluster pin
is provisioned by trusted supervisor before use, not a proof of current
history after arbitrary storage rollback.

## Frozen evidence and adoption gate

Six accepted review seeds, two keys each. Per hosted x64/ARM64:
12 successful genesis transactions, six duplicate genesis refusals,
six successful primary CAS, six stale old CAS, six same-value stale
revision and six current-revision wrong-value refusals, 12 concurrent
CAS attempts with six winners, 12 exact key reopens after actual SIGKILL.
Actual missing client cert, wrong CA and wrong client EKU controls, wrong cluster pin,
unavailable server. Conditional #581 projection six matches and 30
mismatches against actual current seal; all six production admissions
explicitly refused with unqualified topology. Race winner may vary.
Archive original gateway requests/responses, independent fixture histories,
public certs, server logs, process lifecycle, cases/summary, hash inventory.
Unit mutations for protocol parsing and both CAS predicates. Require
all exact-head applicable CI plus independent original two-ZIP audit
reconstructing commitments, actual request comparisons, responses/revisions,
CAS outcomes, race and restart, process exit logs and certificate controls.
No independent deployment or physical durability claimed.

Production witness selection remains DEFER. To promote, require actual
externally operated service with independent rollback policy, authenticated
read-only and authorized writer principals, credential rotation and
revocation, multi-node quorum loss/partition, lost-ACK network fault,
snapshot restore and re-provision policy, independent current seal across
restore, and native lease/fencing composition. If unavailable, keep
automatic recovery disabled; proceed with advisory operation-specific
planning only under explicit trust assumptions. No physical recovery
authority, append, delete, publish or ACK inference.

## First real-server qualification correction

Initial exact head f709dac202db712a0c1ef8ca7cd5935ea6e4ccc5 failed both
architectures in workflow 47547563345. The original x64 artifact 15944186792
shows server leadership/readiness followed by internal gRPC TLS rejection
`certificate specifies an incompatible key usage`. Upstream v3.6.17
transport TLSInfo uses the server cert for outgoing client authentication
when ClientCertFile is absent. Explicit separate gateway client credentials
fix the provisioning defect without weakening mTLS or hostname verification.
Preserve readiness and partial gateway transcripts on failure. Requalify all
gates at the corrected exact head; no acceptance of the initial run.

## Second real-server qualification correction

Exact head c19cf60261d48cf615b11c77740413b844c899f7 reached all
six seed transactions and all 12 restart reads on both hosted architectures
(run 47552796461), then failed only at final orderly shutdown. Original
archives 15946318018 (x64) and 15945768792 (ARM64) contain 107 application
wire events each, 24 successful and 30 refused transactions, 49 successful
ranges and four transport refusals. Independent diagnostic replay of both
archives reconstructed exact KV state and revision 25, all 12 reopened
keys; each final log ends in completed server close. These are failed-head
diagnostics, not acceptance artifacts. Actual final exitcode was not
archived on this head because the assertion preceded the lifecycle record.
Upstream [v3.6.17 Unix interrupt handler](https://github.com/etcd-io/etcd/blob/v3.6.17/pkg/osutil/interrupt_unix.go)
explicitly calls registered close handlers then restores the default
signal handler and sends the same signal to itself (unless PID 1).
Expect exactly subprocess returncode -SIGTERM for orderly non-PID-1
shutdown plus ordered signal/closing/closed markers for the owned data
directory; keep strict -SIGKILL for the deliberate cut. Reject missing,
reordered, duplicate, foreign or fatal shutdown evidence and arbitrary
exit codes. Record actual exit status before validation, retain partial
case/fixture inventories on failure. No TLS or transaction gates relaxed.
Requalify the corrected exact head from original complete archives.

The shutdown log parser tests run on all hosted model platforms. The
negative SIGKILL exit fixture uses the Linux subprocess return code -9,
not a host-specific signal constant. Actual Linux process termination
continues to require exact signal return codes and ordered close markers.

Accepted at 39d8088052c6a546ea6133d8c3d955b6ea50b695; 56 applicable workflows and [independent original two-ZIP audit](https://github.com/definitely-stable/ChunkShift/pull/583#issuecomment-7444309546) PASS. Production DEFER.
