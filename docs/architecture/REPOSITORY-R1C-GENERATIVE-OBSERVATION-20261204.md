# R1-C.3c.5a — bounded generative observation state space

Status: ACCEPTED / GENERATIVE_OBSERVATION_MODEL_ONLY (#572).
Refs #10 #133 #144. #571 accepted at 2e0e63ed414181553f9089cf822400ffecda2c1f.
Physical evidence: #571 comment 7404232638, runs 47274978956 and 47274978911.
Four before/after ACK byte-equivalence pairs and ledger-ahead classifications
are source evidence for the symbolic boundary projections, not replayed here.

Freeze a finite adversarial cross product, NOT a reachability claim:
2 HashSuite labels × 10 anchor observations × 12 ledger observations ×
3 temporary observations × 2 stability assumptions × 15 Pack observations
= 21,600 deterministic cases. Fixed single expected candidate per suite,
six valid history families/states (empty, Intent, Prepared, tx conflict,
PackId conflict, unrelated transaction) plus missing/unavailable/invalid/
incomplete/oversized cases. Include foreign identity, residual temp, valid
wrong Pack, stale verifier receipt, wrong suite receipt and unowned bytes.
Empty/prefix rejected model inputs are not claims about physical admission
(which may refuse before reaching the model). Synthetic Pack bytes have a
P0-like header but are not valid physical Packs; verified receipts and
stable/exclusive/ownership facts are modeled, not newly proved.

Independent symbolic expected table uses known history symbols, prefix
relation and explicit precedence; it does not call production classifier,
framing/replay/recovery or trust the observed anchor. Independently construct
bounded byte fixtures using struct and SHA-256; call existing observe unchanged.
Require every enum pair/verdict category (13/14), all exact ordered case IDs,
expected/actual equality and authority NONE. Negative controls: missing,
extra, reordered case, wrong authority, optimistic classifier and ignored
binding conflict. Every failure retains a deterministic replay ID.
Separate 10 provenance witnesses: per suite four physical boundary
projections and one hypothetical joint rollback; no ACK inferred from
identical observed inputs, and hypothetical rollback is not physically
qualified. Do not pass prior ACK into observe.

Hosted Linux x64/ARM64 and Windows model evidence, pinned actions, no new
dependencies. Existing R0 and applicable earlier physical gates retained.
Original archives must independently reproduce all case IDs, fixture and
result hashes, coverage and cross-platform byte-identical deterministic
corpus/rows/witnesses before acceptance. No new production code, real
power-loss proof, state reachability, multi-candidate recovery, authority,
or publication. Next bounded transition graph with explicit operation and
fault edges, terminal-state replay and counterexample minimization; only
then a separate recovery decision contract. Production DEFER.

Accepted #572 at 43d4f08e976ca2170eca45e23d1591b80296314a, qualified tree
93075d02148b1bc38a87d19c3fcecf2bc0cd173f; 37 applicable workflows PASS,
independent original audit and acceptance 7407260155. All four files
byte-identical across three platforms; 64800 case rows checked. Next
bounded operation/fault transition graph. Production DEFER.
