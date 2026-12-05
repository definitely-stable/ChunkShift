# R1-C.3c.6a — recovery decision contract (advisory only)

Status: ACCEPTED (#575) / RECOVERY_DECISION_CONTRACT_ONLY.
Refs #10 #133 #144. #574 accepted at c2911e4758de3af37335406119ffb7bf4140fdc7.
RFC-0001 §12.1, §12.6, §12.9: immutable repository truth, durable publication
before ref CAS, and never lose the last reachable valid representation.
This slice is not an executor, an authority grant, a trusted-prefix
qualification, a physical namespace capability or a new persistent format.
Production DEFER.

## Input and output

Consume the typed Result of the existing read-only integrated observation.
No change to observation precedence, byte checks, Pack receipt checks, or
ownership/stability assumptions. Reject wrong types and structurally
impossible enum pairs (25 admissible, 157 rejected of 182). A structurally
valid stale/forged Result is not authenticated: even then the decision is
advisory. Preserve pair and verdict exactly. No paths, handles, mutations,
retry, observed-to-trusted-anchor conversion, or ACK provenance input.
All decisions have authority NONE and ACK status UNKNOWN; UNKNOWN is not
proof that no ACK returned.

| Observation | Disposition | Cases |
|---|---|---:|
| Unstable/unavailable pair or PACK_UNAVAILABLE | HOLD_UNCERTAIN | 15668 |
| Other non-exact pair | HOLD_PAIR | 5760 |
| BINDING_CONFLICT or PACK_MISMATCH | HOLD_CONFLICT | 108 |
| PACK_LIMIT_EXCEEDED | HOLD_LIMIT | 8 |
| PACK_INVALID | HOLD_INVALID | 24 |
| PACK_UNVERIFIED | HOLD_UNVERIFIED | 8 |
| PACK_UNOWNED | HOLD_UNOWNED | 8 |
| UNREGISTERED_PACK | HOLD_UNREGISTERED | 4 |
| NO_INTENT_OBSERVED | NO_INTENT_OBSERVED | 4 |
| INTENT_PACK_ABSENT | REVIEW_ABORT | 2 |
| INTENT_PACK_EXACT | REVIEW_RECONCILE | 2 |
| PREPARED_PACK_MISSING | HOLD_PREPARED_MISSING | 2 |
| PREPARED_PACK_EXACT_REVIEW | REVIEW_PREPARED | 2 |

Counts are preregistered expectations over the accepted 21600-case finite
synthetic observation corpus, not empirical failure frequencies. Nonexact
pair precedence is retained even if the Pack axis would independently fail.
HOLD means do not mutate; no quarantine move is implied. NO_INTENT_OBSERVED
does not authorize allocation or reuse. REVIEW labels name separate
future contract obligations only, never permission to abort, append,
adopt, delete, retry, resume, repair, publish or return an ACK.
Prepared missing is held as an inconsistency, not repaired or regenerated.

## Verification

Run the existing observer on every accepted case. Independent case-axis
decision oracle uses the accepted symbolic observation oracle, not the
policy's mapping or observer. Verify exact ordered row inventory,
observation triple, reason, authority, ACK status, per-suite counts and
all disposition counts. Exhaust 182 enum pairs independently of the
observation corpus; reject malformed inputs. Actual decision mutation
controls cover all 13 dispositions; additional evidence controls reject
missing, extra, reordered rows, authority escalation, ACK reconstruction
and wrong review labels. This is independence of decision rules, not a
second independent physical verifier.

Preserve ten accepted #572 provenance witnesses (including explicitly
hypothetical joint rollback), and all 154 terminal projections of #573
(30 unique case IDs). Before/after ACK equal observations must produce
equal advisory decisions despite different prior ACK; hypothetical joint
rollback remains hypothetical. No ACK reconstruction, and no inferred
durability or anti-rollback guarantee.

Canonical decisions.jsonl, structural-matrix.json, provenance.json,
graph-projections.json and summary.json bound to exact head. Hosted
Linux x64/ARM64 and Windows; all prior applicable workflows unchanged.
Acceptance requires successful exact-head workflows, successful prior
main post-merge CI, independent audit of original three ZIP archives
including exact case inventory, counts, structural matrix, provenance
and graph projections against accepted originals, plus cross-host byte
equality. No production recovery or publication authority.

## Next gate (separate slice)

Specify independent trusted evidence/capability and freshness/lease
binding before an executable recovery proposal. Review abort is not yet
a ledger record kind, and review reconciliation does not authorize
Prepared append. Establish recovery idempotence and backend fault
qualification before any durable promotion. Do not equate exact observed
bytes with a trusted prefix or prior ACK.

Accepted at f276d7f728b5de51af94cfad2517a2f5acb1e800; 40 applicable workflows PASS and recorded independent original archive audit [#575 comment 7415803389](https://github.com/definitely-stable/ChunkShift/pull/575#issuecomment-7415803389). Next trusted evidence and bounded recovery proposal. Production DEFER.
