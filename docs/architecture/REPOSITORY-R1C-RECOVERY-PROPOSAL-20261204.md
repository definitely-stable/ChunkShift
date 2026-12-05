# R1-C.3c.6b — trusted evidence and bounded recovery proposal

Status: ACCEPTED (#576) / TRUSTED_EVIDENCE_PROPOSAL_MODEL_ONLY.
Refs #10 #133 #144. #575 accepted at f276d7f728b5de51af94cfad2517a2f5acb1e800.
RFC-0001 §12.1, §12.6, §12.9. Production DEFER.

## Trust boundary

The advisory decision is not authority. Provision a modeled independent
current TrustedCheckpoint with Repository/ledger identity, exact transaction,
Pack identity/digest/length, suite and trusted anchor count/tip. Never derive
it from observed current bytes or promote a valid checksum to authenticity.
An exact ledger scan against the externally supplied checkpoint is mandatory;
older/newer checkpoints (including valid extensions) are refused. Verify
candidate record kind and binding against the anchored replay, independently
of advisory decision. No new ledger record kind, durable format or API.

Model an exclusive lease source with lease id, namespace revision and
ordinal floor. Observer samples contain these bindings, identity, candidate,
suite, current/ledger/temp and Pack read/receipt/ownership. These are
independently supplied assumptions, not authenticated by Python objects.
The revision source must change for every relevant namespace change,
including equal-byte ABA; a fresh capture advances ordinal. Lease loss
requires explicit revoke, no renewal. No physical source, clock, lease
acquisition, cross-process authentication or durable anti-rollback is
implemented. A caller that lies about these assumptions is outside this
model. Exact bytes alone are not freshness.

## Lifecycle

One sequential in-memory session, new -> pending -> closed. Issue validates
checkpoint, sample binding, live/stable lease, exact revision, ordinal above
floor, actual observation/decision and exact trusted replay. Scope is one
of REVIEW_ABORT, REVIEW_RECONCILE, REVIEW_PREPARED, not an operation.
Require absent Pack for abort review, correct modeled suite for verified
Pack review. A failed issue burns the session. Proposal uses object identity
within the session; equal-field constructions and foreign session tokens
do not qualify. Standard shallow/deep copying and pickle serialization
of both Session and Proposal are explicitly refused; re-initializing an
existing Session cannot reset its lifecycle. Rejecting duplication leaves
the original lifecycle unchanged. This is misuse resistance, not a
security boundary against arbitrary in-process mutation of Python internals.
Consume burns before validation, requires the same
issued object and scope, a new ordinal, same revision, revalidates the
entire contract and compares all captured immutable inputs except ordinal.
Even successful consume returns only ReviewReceipt, authority NONE and ACK
UNKNOWN. Revoke and invalid consume are terminal. No token serialization,
retry, actual filesystem action, global duplicate issuance protection,
concurrent session safety, or process-crash replay guarantee. Do not treat
this proposal as a capability to append, delete, adopt or publish.

## Preregistered evidence

Exhaust the accepted 21600 cases with independently provisioned synthetic
checkpoint (known Intent or Prepared history, never observed bytes).
Only the six exact REVIEW cases may issue and validate an advisory proposal.
Compare to independent case-axis rule and accepted #575 oracle. The case
scope is fixed by history and Pack absence. Test all three scopes on each
of six positive seeds. Exhaust 2^7 combinations per seed of checkpoint
presence, lease, revision, initial ordinal, scope, fresh revision and fresh
ordinal. Independent conjunction oracle: first five gates for issue; all
seven for consume. 768 rows, 24 issue, six validate. Separately test 29
single targeted scenarios per seed (174 rows; 72 issue, zero validate):
wrong checkpoint/sample repository/ledger/transaction/Pack/digest/length/
suite, older/newer trusted checkpoint, unstable sample, fresh Pack/ledger/
lease/stability/temp/anchor change, explicit revoke, forged token, foreign
session token, scope substitution, second issue, and same-byte ABA.
All 22542 case/matrix/scenario rows must deny reuse and retain authority
NONE and ACK UNKNOWN. Malformed input, counters, all scopes, missing trust
and no retry have separate unit tests. Regression tests additionally cover
copy.copy, copy.deepcopy, pickle.dumps, attempted reinitialization and
equal-field replacement, across all six positive seeds and session lifecycle
phases. These are unit gates, not extra rows in the preregistered archive.
Counts are synthetic, not rates.
Reference shares accepted observation contract; no physical replay.

Exact-head cases.jsonl, matrix.jsonl, scenarios.jsonl, summary.json with
SHA-256, hosted Linux x64/ARM64 and Windows. All previous applicable
workflows unchanged. ACCEPT requires exact-head successful CI, independent
audit of original three ZIPs including case inventory, all matrix and
scenario outcomes, canonical bytes/hashes and cross-host equality.
No production promotion. Next specify actual independent trust/lease
source and recovery operation-specific state machine, including crash
idempotence and explicit authority decision before any executor.

Accepted at 677ee92124dabcf5efacd9ee95c47db155ae17c9; 41 applicable workflows PASS and [independent corrected-head original archive audit](https://github.com/definitely-stable/ChunkShift/pull/576#issuecomment-7434206245). Next physical source bridge. Production DEFER.
