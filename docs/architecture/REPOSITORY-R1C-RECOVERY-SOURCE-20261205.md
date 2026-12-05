# R1-C.3c.6c.1 — physical recovery-source bridge

Status: ACCEPTED (#578) / RECOVERY_SOURCE_BRIDGE_ONLY.
Refs #10 #133 #139 #144. #576 accepted at 677ee92124dabcf5efacd9ee95c47db155ae17c9.
Production DEFER. RFC-0001 §12 remains authoritative.

## Boundary and why this slice

#576 supplies an advisory one-shot proposal given modeled checkpoint and
lease facts. #533 qualifies a limited inherited process lease; the accepted
integrated Pack observer and independent syscall/fd lifecycle oracles
qualify read-only snapshots of an owned ext4 fixture. Join these in one
actual observer lifetime. Do not equate fstat/lease with durable epoch,
trusted current history, or anti-rollback.

A supervisor creates the external checkpoint JSON and expected history
from a known fixture and independently supplied candidate binding before
creating the observed namespace. It passes exact canonical JSON and
SHA-256 via argv; missing, older, newer and foreign checkpoints are negative
controls. This is a separate **lab source**, not authentication or a
production provider. An exact older pair is constructed for rollback-pair;
no actual power loss or rollback is claimed. The observer never derives
the trusted checkpoint from observed current bytes.

Use the existing native .NET Pack verifier on the inherited read-only
descriptor, existing two independent snapshots, directory flock and
contender. A fresh in-memory lease ID is scoped to the acquired lease;
ordinals one/two correspond to actual captures. Revision zero is an
explicit assumption of the static cooperative fixture. No general
monotonic revision source or detection of noncooperative ABA is implied.
Issue after first actual snapshot and consume after the second while
the same lease is held. In the actual unlock/relock negative control,
revoke before unlock and use a different lease ID after reacquisition.
The independent syscall oracle must reject continuity in that control
even though the bytes match. No filesystem mutation by the observer.
Only ReviewReceipt, authority NONE and ACK UNKNOWN, even when valid.

## Frozen physical matrix

Two suites (SHA-256 and BLAKE3), hosted Linux x64 and ARM64, disposable
ext4. Per host 16 cases (8 per suite): Intent/absent, Intent/exact,
Prepared/exact, missing checkpoint, older checkpoint, exact older pair
with newer external checkpoint, foreign repository checkpoint, actual
lease gap with revocation. Eight issued, six validated, ten denied
validation; 16 replay/reissue refusals. Fourteen continuous lease traces,
two actual gap traces. 28 actual Pack verifications per host (two captures
for each present case). All prior gates unchanged. Use accepted full
fd lifecycle and observation oracles; additional independent stage
timestamp checks require issue marker after first snapshot and before
second, consume after second and before close, revoke before unlock.
Original external checkpoints/histories, actual fixture and both snapshot
images, before/after metadata, verifier receipts, fd inventories, contender
outputs, trace logs, stage markers, cleanup and exact head manifest/hash
inventory must be archived. Negative oracle mutation controls mandatory.
Acceptance requires exact-head successful CI and independent audit of both
original archives, including actual input/byte framing, external source
construction, scope/decision, syscall lifetime and stage ordering.
No Windows lease qualification; prior Windows model remains unchanged.

Next: qualify a real independently sourced trusted current checkpoint
and change/fencing source (or explicitly defer unsupported backend), then
operation-specific recovery state machine and crash/idempotence gates.
No publication, deletion, append, adoption, retry, bootstrap or ACK authority.

Accepted at fc64fd6975b745d06fd96a533fc3b47ac05daf61; 45 applicable workflows PASS and [independent corrected-head original archive audit](https://github.com/definitely-stable/ChunkShift/pull/578#issuecomment-7435465440). Next independent live host checkpoint provider. Production DEFER.
