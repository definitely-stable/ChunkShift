# R1-C.3c.5b — bounded operation/fault transition graph

Status: ACCEPTED (#573) / GENERATIVE_TRANSITION_MODEL_ONLY.
Refs #10 #133 #144. #572 accepted at 43d4f08e976ca2170eca45e23d1591b80296314a.
Single writer, one virgin private namespace, one known candidate, fixed
bootstrap/Intent/Prepared sequence and no retry. Cooperative lease and
fresh stable exclusive observer are assumptions. 56 operation boundaries:
3 ledger create/append, 42 anchor steps (checked against WriteAttempt),
10 abstract preparation steps and controller completion. Explicit OK,
stop-before, stop-after (visible modeled effect without returned ACK),
short-write at two append, three temp write and Pack remainder boundaries.
173 edges before deduplication of target states. Stops are terminal;
no resume or mutation authority. Preserve actual prior ACK count and
preparation-return fact separately from modeled bytes. A complete Pack
may be freshly verified without a preparation ACK; full verification and
ownership are modeled inputs, not inferred from byte extent in production.
Partial writes collapse to one symbolic representative; temp contents
collapse to residual presence for observation. Not all physical short
writes, fsync outcomes, power-loss states, adversarial writers, concurrent
writers or multi-transaction interleavings are covered.

BFS stores unique states and all labeled edges, shortest path certificates
and exact terminal projections into #572 corpus for both suites. Independently
check graph against reference milestone prefix and explicit per-operation
fault table, complete edge set and independently computed distances. Compare
every terminal projection against accepted independent classifier oracle.
Four named #571 physical boundary projections: before append, ledger ahead,
before ACK, after ACK. Preserve distinct prior ACK with identical observed
case IDs/results. These are correspondence witnesses, not raw physical
replay or proof of general filesystem reachability. No external durable ACK
or anti-rollback assertion. Negative controls: missing/extra edge, wrong
target, invalid replay, continuation after stop, ACK without return.
Deterministic graph/edge/operation/witness files and summary bound to exact
head, hosted Linux x64/ARM64 and Windows. All previous gates unchanged.
Independent audit of original three archives and cross-platform byte
equality mandatory. Next bounded counterexample reduction and separately
specified recovery decision contract; avoid expanding manual matrices
without demonstrated gap. No production changes. Production DEFER.

Accepted at 6a6fb6c7ad8b49973c5baa079170e96d3af435c9; 38 applicable workflows PASS and recorded independent original archive audit [#573 comment 7409166873](https://github.com/definitely-stable/ChunkShift/pull/573#issuecomment-7409166873). Next bounded counterexample reduction. Production DEFER.
