# R1-C.3a — private intent and preparation evidence (abstract model)

Status: ACCEPTED / MODEL_ONLY (#523). Exact-head 094095d64b99032a5c8e9a5cbed2253d8baf859d, model run 46302242050 24/24 per hosted OS, six applicable workflows PASS. Refs #10 #133 #144.
Authority RFC-0001 §12.6, R0 and R1-C.2b.1. No persisted schema, public API,
production backend, durable receipt, automatic retry, deletion or publication.

## R1-C native qualification closeout (bounded scope)

#522 accepted at 4cb1a36c9cc6a1e03e037ee40c762ff3dd354bad, tree 3b7e173f2ada49498ba75cb2bef8d55e8c6fd194
equals qualified 5b6803327b47c171be0b1fc90798bee62b35d96d. All 14 applicable
workflows PASS. Integrated directory run 46286636624, 4 real EIO and 4 positive
controls, SHA-256 and BLAKE3 on hosted Linux x64/ARM64. Original ZIPs
15320461054 (SHA256 6f38a4739d796c232f9694c3fa548919cc96c25d19da43c3e3b3eaa19760c46e)
and 15320276545 (1366eeee95aecd1196ba5e2d7a914f36109d418daf9e5008517c3a9645a60211):
outer digest, ZIP CRC, complete inventory, 121+118 internal checksums, exact
before/after 65850-byte Pack, 8 original ordered syscall traces, lifecycle,
journal bytes and cleanup verified independently. With marker only.

Accepted scope: real process termination and native ENOSPC, readback EIO,
file fsync EIO and directory fsync EIO in the specific qualified scenarios.
Windows native observation and NativeAOT execution are not Windows native fault
or power-loss proof. No blanket ext4 or filesystem allowlist, hostile namespace
protection or physical durability. These are sufficient to start a model,
NOT sufficient to promote the backend. Further concrete faults must be tied to
the eventual ledger/publication protocol and explicitly qualified support tier.

## Protocol

Intent precedes CreateExclusive. Each immutable symbolic binding includes
transaction identity, physical Pack identity, expected physical digest and
length. Unique transaction and Pack identities across a trusted replay prefix.
Prepared requires acknowledged intent and full successful preparation sequence,
not merely exact bytes. Separate append outcomes: acknowledged, lost before
effect, lost after effect. Any unacknowledged append stops the current attempt;
do not retry or create based on uncertain acknowledgement. A restart never
resumes the old attempt. The model deliberately assumes whole-record atomic
survival and a positively trusted complete prefix; torn/corrupt/ambiguous tail
decoding is a later gate, not hidden behind this assumption.

Recovery is read-only and produces diagnostic classifications:

| Trusted records | Absent | Exact + positively owned | Mismatch/unreadable |
| --- | --- | --- | --- |
| No intent | NO_INTENT | QUARANTINE | QUARANTINE |
| Intent only | INTENT_ONLY | INTENT_ONLY | QUARANTINE |
| Intent + prepared | QUARANTINE | PREPARED_REVIEW | QUARANTINE |

Unknown prefix, invalid replay, conflicting binding or unconfirmed ownership
of exact bytes => QUARANTINE. NO_INTENT is not permission to create, and
PREPARED_REVIEW is not a durable receipt or adoption/publication authority.
Unknown orphan identities are retained; no GC. No CAS in this slice.
Opaque symbolic identities are not a wire encoding or digest validation.
Single serialized model writer; concurrent append, fencing, ledger tail,
bounded storage, actual flush/reopen and commit publication are later slices.

## Acceptance and next

Use existing R0 model discovery on hosted Linux and Windows, exact PR head.
Eight new test methods: 48 recovery matrix cells, 18 acknowledgement/failure
combinations, four crash cuts, malformed replay and binding mismatch,
lost-ack identity reuse, illegal transitions and invalid inputs. Keep original
R0 tests. No local runtime qualification. Next after acceptance:
R1-C.3b model record framing/replay and uncertain tail, then concrete private
ledger with verified ordered barriers, restart reconciliation and separate CAS
intent/commit state model. Production DEFER.
