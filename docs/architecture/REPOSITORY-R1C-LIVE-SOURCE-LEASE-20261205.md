# R1-C.3c.6c.3 — live checkpoint provider within continuous native lease

Status: ACCEPTED (#580) / LIVE_SOURCE_LEASE_ONLY.
Refs #10 #133 #139 #144. #579 accepted at 715f13be69a048627ddb3b8e50da040e46e2ff90. Production DEFER.

## Boundary

Compose #578 physical source bridge and #579 independent live host.
Use existing hosted-only ext4, native .NET Pack verifier, syscall and
fd-lifecycle oracles without changes. Supervisor provisions independent
known history and strict extension before constructing observed namespace.
The trusted host and channel assumption remains; no production provider,
durable epoch, noncooperative ABA detection or restart anti-rollback.
Revision zero is valid only for this static cooperative fixture.
No mutation of observed Repository, executor capability or ACK authority.

## Lifetime

Acquire directory flock; start separate explicit subprocess hosting the
accepted HostAuthority protocol, using two private inherited sockets and
close_fds, not multiprocessing spawn resource tracker. Check separate PID
and actual /proc fd inventory with no namespace descriptor. Host owner
control remains separate from Reader transport. First native snapshot,
first live read and proposal issue; second native snapshot, second live
read, inner consume, third live read before review validation. Revoke
before intentional unlock/relock; never renew the same session. Every
source process is stopped and reaped before checked lease close. At each
completed snapshot boundary, the original zero-child guard applies when
the source was stopped; otherwise an exact owned Popen child check admits
only the live source. Check the full thread child inventory twice, direct
parent and process identity/state, and non-consuming waitid for any exited
child. Reject unknown live/exited children; no name-based allowlist. Bind
both receipts to the independently checked host PID, then require the
original zero-child guard after closing the provider stack, before lease
close. All previous callers of the Pack observer retain the original
zero-child check. Actual
stop cuts are orderly process exit, not SIGKILL or power-loss evidence.
Successful receipt is still authority NONE / ACK UNKNOWN. No guarantee
after final provider read, no atomicity with future mutation.

## Frozen matrix

Per hosted Linux x64 and ARM64, both suites x 12 cases = 24:
three positive scopes, older checkpoint, lease gap, valid host advance
before/final read, orderly host stop before/final read, injected replay,
actual replacement process, stop before issue. 20 issue, six validate,
52 reader attempts, 26 actual host processes, 44 native Pack verifications.
All 24 deny reuse and reissue; 22 continuous lease traces and two actual
gap traces. No Windows native lease claim. No new dependencies.

Archive independently provisioned histories, original fixtures, both
physical snapshots, native verifier receipts, fd inventory, all child
and root syscall traces, stage markers and provider wire/control/exit
transcripts, exact head manifest, cleanup and hash inventory. New oracle
reconstructs exact host event sequence, expected generation and tip from
separately provisioned fixture, canonical requests/replies, challenge
inventory, scope/result and error inventory; existing independent fd
lifecycle and unlock rejection gates are unchanged. Require stage markers
in actual lease/physical snapshot order, provider root socket byte extents
within markers, host exec/exit before lease close, and exact transcript
marker content. Explicit replay injection has no live socket exchange.
Outcome negative controls mutate authority, ACK, replay and attempts.
Additional real child tests reject an unrelated live child and an exited
unreaped child without consuming its status, a dead provider, and any
unexpected child in the receipt. The original zero-child guard continues
to reject even the known live provider outside the new composition path.
Acceptance requires all applicable exact-head CI and independent audit
of both original ZIPs, including frame chains, protocol reconstruction,
native descriptor lifetime and actual syscall stage/socket receipts.
Do not infer durable freshness or independent hostile-host authentication.

## Next

Qualify an independently durable current-history source with explicit
rollback domain and monotonic floor, or specify unsupported production
automatic recovery. Operation-specific recovery and fault-idempotence
gates remain separate; no publication, append, adoption or deletion.

### Terminal source diagnostic
A known stopped and reaped source is distinct from a failed live transport.
`InvalidIntent` derives from `ValueError`; the generic inherited transport
handler must not recategorize the explicit stopped-source refusal. The
lease adapter records that refusal before invoking any channel operation.
A real live-channel failure retains the transport-failure category. A
regression test exercises a real provider, injected send failure, successful
read, acknowledged stop, and post-stop refusal without a channel call.
The existing provider protocol, frozen matrix, expected refusal strings
and independent transcript oracle are unchanged.

Accepted at 889d598276692914d67f8dd334280f41390285c3; 46 applicable workflows and [independent original physical archive audit](https://github.com/definitely-stable/ChunkShift/pull/580#issuecomment-7439443042) PASS. Production DEFER.
