# R1-C.3b — bounded experimental intent framing and anchored replay

Status: ACCEPTED / MODEL_ONLY (#524). Exact-head 83f5003103307562f8fdf52a60722e2551503687, model run 46304409301 33/33 per hosted OS, six applicable workflows PASS. Refs #10 #133 #144.
Authority RFC-0001 §12.6, R1-C.3a. Predecessor #523 accepted at 116bd010ca48b3a40b9ba926458155ee26647881;
tree b8e23b6c6e72cc4478fd277d06a60348639ef170 equals qualified
094095d64b99032a5c8e9a5cbed2253d8baf859d. All six applicable workflows
PASS; model run 46302242050, Windows/Linux each 24/24, original logs reviewed.

## Rationale and scope

Per-record checksum alone cannot detect removal of a complete trailing
record, replacement with a shorter valid history or a different ledger.
Sequence and previous digest detect broken chains, but not intact-prefix
rollback. A positively trusted *current* anchor independently supplies ledger
identity, record count and tip. This is an explicit external assumption,
not an implemented trust anchor, durable checkpoint or rollback solution.
Never derive the trusted anchor from the observed bytes at recovery.
A valid extension past an old anchor is also ambiguous; no automatic repair,
truncation, resynchronization, retry, append, adoption, publication or GC.

## Experimental encoding, not a persisted schema

Tools-only, fixed 192-byte frame, big endian, independent from Pack v1.
Body 160 bytes: magic/version 8, kind 1 (1 intent, 2 prepared), reserved 7
(zero), sequence 8 (starts at 1), previous hash 32, transaction ID 32,
opaque PackId 32, physical SHA-256 PackDigest 32, positive physical length
8 (<= signed 64-bit maximum). Then SHA-256 32 over domain, ledger ID and
the complete body. Genesis digest domain-separated and bound to ledger ID.
No suite is inferred from physical digest; logical identities unchanged.
Canonical lowercase 64-hex inputs only. Max 4096 records / 786432 bytes
in this in-memory lab, not a proposed production capacity or memory target.

## Scanner

No scanning for next magic after any bad frame. Validate exact fixed frame,
checksum, reserved fields, known kind/version, sequence, previous hash and
length, then R1-C.3a semantic replay (duplicate ID and binding rejection).
A nonempty short tail is INCOMPLETE_TAIL, not proof of a torn write rather
than corruption. Full invalid frame is CORRUPT; semantically invalid full
prefix is INVALID_HISTORY. Oversized input is LIMIT_EXCEEDED. All are
quarantined. A clean prefix without anchor is UNANCHORED. Exact independently
trusted count/tip/ledger match is ANCHORED; otherwise ANCHOR_MISMATCH.
Prefix diagnostics describe structurally valid bytes, not authorization.
Even ANCHORED only delegates to the read-only R1-C.3a classification;
PREPARED_REVIEW is not adoption or durable receipt.

## Acceptance

Existing exact-head hosted R0 model on Linux and Windows. Nine new methods:
independent layout/domain oracle, anchored recovery, 384 truncation cuts,
3072 single-bit flips, complete-record rollback and valid extension,
foreign-ledger substitution, recomputed structural/semantic corruption,
no resynchronization, bounded maximum history and invalid inputs. Preserve
the prior 24 tests per lane. No local execution claim. No production changes.

## Next gate

Before concrete ledger, review anchor establishment and ordering as a
separate model: acknowledged vs uncertain anchor update, old anchor plus
valid extension, lost anchor and rollback; never equate checksum with trust.
Choose supported initial backend scope and bounded ledger ownership/fencing.
Only after that implement private experimental native append/readback/flush
and restart tests. No public format freeze or power-loss claim. Production DEFER.
