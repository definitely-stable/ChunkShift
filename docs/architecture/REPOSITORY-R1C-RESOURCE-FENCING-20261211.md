# R1-C.3c.6c.9a — resource-side fencing contract

Status: IMPLEMENTED / QUALIFICATION PENDING / RESOURCE_SIDE_FENCING_CONTRACT_ONLY.
Entry: #597 accepted at 7943ce8a8ff4cf4590a2046572b01d350bf89dc7;
main CI, CodeQL, R0 model 3/3 PASS. Refs #10 #11 #133 #139 #144 #147.
RFC-0001 §12.1, §12.6–12.9; R0 #475/#478, live lease #580, durable trust
#581 and quorum #597 remain unchanged. No production API or dependency.

## Contract and priority change

Following review of #597, prioritize the protected publication resource
over additional witness transport research. Interhost witness deployment
and independent administration remain separate conditional research; do not
make them prerequisites for ordinary trusted-local pack construction.
R1-C still blocks durable promotion, not private Pack/Index work.
External distribution authorization remains application-owned (RFC-0006).
A historical signed witness receipt/certificate is not a grant, current
checkpoint, active lease, or permission to mutate a resource.

One symbolic ref scope, two trusted preprovisioned writer identities,
two monotonically increasing activations, three immutable generation IDs
(including initial g0), two operation IDs. Explicitly assume authenticated
principal and trusted controller for activation, and atomic resource
transitions. No clock, expiry, release/revocation, grant issuance protocol,
cryptographic authority, namespace mutation, native lease or physical
backend. Activation AT the resource, even reactivation of the same owner,
invalidates earlier epochs immediately before any publication by the new
owner. This is not a guarantee starting at an external lease acquisition
or expiry. Activation itself must be qualified on a concrete backend.
Fence and ref revision are independent; one epoch can publish two views.
Bounds are finite-model caps, not wire formats or production counters.

Preparation records a unique candidate ID, current parent ref and revision.
Assume externally qualified complete durable immutable view; no bytes
verified by this model. Never reuse a candidate ID, including across
parent changes; no arbitrary rebase of an existing immutable object.
Publication requires exact typed scope, owner, epoch, operation ID,
expected ref/revision and candidate. Denial precedence: invalid input,
existing operation ID (requires read-only reconciliation), stale owner/
epoch, ref/revision conflict, missing/reused/wrong-parent candidate.
The resource atomically commits ref, revision and complete request-bound
operation record, or changes none. Every nonmutating verdict retains
the entire state. Model commit and lost response after model commit
leave exactly the same resource state. Not-dispatched control leaves
the old state with UNKNOWN. Failure before commit is not inferred from
missing receipt. Denial paths in lost-after control retain the same
modeled local verdict; no real delivery or transport failure taxonomy.

Reconcile exact operation identity and request binding without mutation:
HISTORICAL_COMMIT if exact record exists, BINDING_CONFLICT if ID exists
with different request, otherwise UNKNOWN. Historical success does not
grant future execution, imply current ref, or reconstruct ACK provenance.
No automatic retry, operation-ID reclamation or durable replay protection
across restoration. Explicit joint rollback counterexample restores old
resource epoch and permits old owner again; no rollback resistance claim.
No GC, reader pins, multiple refs, distributed consensus or recovery
executor included in this slice. These are separate composition gates.

## Frozen graph and independent oracle

Keep prior R0 untouched. Separate plain-data oracle enumerates requests,
actions and expected states without importing the candidate. Verify full
target state and exact verdict for each edge, replay historical chain and
candidate parent binding at every state, and check digest identity.
Breadth-first traversal from g0, all 144 typed requests at every state.
Two activation and two preparation actions per state, four modes per
request (normal, lost-after, not-dispatched, reconcile). 580 edges/state,
204 reachable states, 118320 edges. Mutation graph 59568 edges:
88 activated, 68 prepared, 660 denied, 5376 conflict, 496 incomplete/
reused, 33408 reconcile required, 19296 stale, 88 model committed,
88 unknown-after. 29376 not-dispatched UNKNOWN self-edges.
29376 reconciliation edges: 16472 binding conflict, 232 historical
commit, 12672 unknown. The graph counts are model observations, not
physical operations, probabilities, or exhaustive real-world schedules.
Focused tests additionally cover same-owner epoch change, independent
ref/revision checks, stale candidate parent, exact operation binding,
numeric/type aliases, wrong scope, historical record not a request,
two commits in one epoch, lost response and joint rollback nonclaim.

Archive ordered canonical states.jsonl and edges.jsonl with complete
input, source/target state digests, status, nonclaims; exact head/system
summary and manifest. All previous applicable workflows unchanged,
new hosted Linux x64/ARM64 and Windows. Require independent audit of
ALL THREE original ZIPs, regenerate graph with a separate representation,
verify every transition, canonical bytes, manifests, expected exact head
and cross-host byte equality of graph files. Unit-only malformed input
and counterexample controls not part of graph count; verify job logs.
Authority NONE / ACK UNKNOWN / Production DEFER.

## Exit / next gate

If accepted, select minimal concrete protected-ref backend with documented
atomic owner/fence/ref/operation-record update, explicit activation and
unknown outcome semantics, qualified durability limits, real process
competition and failure cuts. Do not equate SQLite as an experimental
coordination record with mutable Repository truth. Keep #133/#144/#145
private pack/index work parallel; defer production authority until
operation-specific recovery, native lease and publication composition
and backend-specific durability gates are accepted. Reader retention/GC
must be qualified separately before deletion. No production backend
selected or required by this contract.
