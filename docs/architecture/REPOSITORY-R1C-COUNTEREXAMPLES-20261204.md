# R1-C.3c.5c — bounded counterexample reduction

Status: ACCEPTED (#574) / BOUNDED_COUNTEREXAMPLE_MODEL_ONLY.
Refs #10 #133 #144. #573 accepted at 6a6fb6c7ad8b49973c5baa079170e96d3af435c9.
No production changes. Production DEFER.

Freeze the accepted 56-boundary single-writer program (133 states, 173
edges). Search the accepted graph's complete edge inventory and all 76
distinct stopped-state continuation probes. A candidate is a valid
shortest prefix plus one synthetic altered edge or output; resume probes
append one explicitly inadmissible operation. No multiple injected faults,
arbitrary retry/interleaving, general trace delta debugging, physical
reachability, or power-loss claim. The unmutated graph must have zero
property violations. Keep both suite observations, distinct prior ACK and
preparation-return facts; never infer returns from matching bytes.

| Mutation | Required detected property | Domain | Minimum attempts |
|---|---|---:|---:|
| ACK on failed return | ACK_PROVENANCE | 3 | 15 |
| Lost successful ACK | ACK_PROVENANCE | 3 | 15 |
| False preparation return | PREPARATION_PROVENANCE | 1 | 40 |
| Prepared without full Pack | PACK_PREPARATION | 1 | 41 |
| Short write continues | SHORT_WRITE_TERMINAL | 6 | 5 |
| Resume after stopped state | NO_TERMINAL_CONTINUATION | 76 | 2 |
| Infer ACK from exact bytes | ACK_PROVENANCE | 11 | 50 |
| Grant observation authority | OBSERVATION_NO_AUTHORITY | 13 | 50 |

Shortest-first ordering by attempt count, then lexicographic effect tuple.
Independently enumerate every successful prefix and permitted last effect
using explicit boundary indices; use accepted replay only to deduplicate
stopped states. Reference eligibility is independent of the mutation
function and property evaluator. Check exact domain, complete candidate
inventory, actual modified witness and primary-property violation for each
candidate, minimum certificate and deterministic replay. Reference still
shares the accepted graph specification/replay and observation oracle;
not independent physical verification. The fictional ADOPT result is an
intentional negative control, never a real classifier result or authority.

Archive all 114 synthetic counterexamples and eight minima, exact-head
summary and hashes on hosted Linux x64/ARM64 and Windows. All previous
applicable gates unchanged. Negative controls reject missing/extra/reordered
candidates, wrong violation, nonminimal certificate and invalid replay.
Before ACCEPT: exact-head CI success and independent audit of original
three ZIPs, recomputed domains, witness values and minimality, cross-platform
byte equality. No production recovery, publication, append, rename or delete.
Next separate recovery decision contract, not implementation authority.

Accepted at c2911e4758de3af37335406119ffb7bf4140fdc7; 39 applicable workflows PASS and recorded independent original archive audit [#574 comment 7414431596](https://github.com/definitely-stable/ChunkShift/pull/574#issuecomment-7414431596). Next advisory recovery decision contract. Production DEFER.
