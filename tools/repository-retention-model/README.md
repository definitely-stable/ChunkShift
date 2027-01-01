# REPO-VERIFY-001 bounded publication and retention

Protocol v3 for [the systems roadmap](../../docs/research/REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md),
#11, #139 and #147. Research tool only. The hypothesis is that the safety
rules below hold for all reachable transitions in six small models, and
that removing one guard at a time yields a reproducible counterexample.

## V3 review and frozen scope

An independent [v2](../../docs/research/results/REPO-VERIFY-001-EVIDENCE-20270101-002.md)
review found three additional mutation paths. Ignoring cancellation,
ignoring close while busy or treating a no-replace loser as the owner
could pass the earlier oracle. The baseline honored each rule. This
revision adds 19 named single faults, allowed-write checks for every
event and systematic postcondition probes on the complete baseline.

The reader contract requires separate cancelled, closing and failed
exits. All three retain the pin until the busy operation exits. Once
revocation is observed that operation cannot succeed.

The GC projection now represents sealed intent, staged source and verified
destination separately. A failed install before rename leaves the staged
source. Interruption after atomic installation leaves the destination.
A collision leaves both names and reports conflict. A failed return
changes neither name. A successful return restores the private source.
The history annotation `ours` records whether this worker previously
completed the installation. The independent oracle checks this fact.
The GC eligibility test never reads that annotation. It relies on the
verified intent, absent staged name, valid installed bytes and absence of
a historical owner under a stable private directory and atomic rename.
See `Catalogs/RepackWorkspace.cs` lines 99–139 and
`Catalogs/CollectionRecovery.cs` lines 79–123. The stronger receipt rules
for managed ingest are outside this model. Loss or substitution of a
staged name after a collision, ambiguous storage failures and rollback
remain outside its assumptions.

## V2 review history

The v1 review reproduced all 35 controls but found two additional errors
that a faulty transition could hide from the v1 oracle. V2 keeps the
[original evidence](../../docs/research/results/REPO-VERIFY-001-EVIDENCE-20270101-001.md)
intact and adds ten single-fault controls.

1. Reissuing a receipt can never transfer elapsed grace or an existing
   plan, including across restart, head movement or even identical heads.
   Observation must bind the current owner and both current heads.
   A preview may precede grace. Deletion must still await grace on the
   current ticket. See `Retirement.cs` lines 22–51, 95–111 and 143–151.
2. The repack worker begins with the two genesis heads. It must compare
   both at publication. A changed sibling alone invalidates the plan even
   if that sibling has since retired its adopted object. See
   `PublicationFiles.cs` lines 161–170 and 201–220.
3. A changed admitted frame or changed stored bytes revoke the session.
   Busy ownership lasts until the failed read exits. Logical identity and
   old-token probes remain hypothetical eligibility checks. See
   `VerifiedPackSession.cs` lines 231–238, 258–269 and 294–327.

All line numbers refer to the contract snapshot below. The v1 findings
concern oracle coverage. The v1 baseline reset grace on every modeled
re-observation and checked both heads. V2 also models renewal without
any change of heads or owner.

## Scope frozen before capture

The contract snapshot is `d7e707bb3d5eafeef4c721856b4fdc51bd8bb63f`.
[RFC-0001](../../docs/architecture/RFC-0001-target-architecture-2026.md)
§12.1 and §12.6–12.9 control identity, membership, ordering and retention.
Use immutable, previously validated objects and exact generation lineage.
An event is an indivisible **modeled** transition. Local locks, barriers,
integrity checks, exclusive maintenance and replacement are assumed to
work where the concrete operation requires them.

| Graph | Actors, finite input and granularity | Safety observation |
| --- | --- | --- |
| `append-repack` | One ref, retained depth 1. Two append writers A and B, one repacker R, one reader, one sweep victim. Each writer starts, seals, wins or loses CAS, may cancel before publication, reloads a loss and tries again. | The visible root, direct index and packs form a complete view. An extending history includes every winner. Active readers and writers block deletion even after the visible ref changes. No unlink before grace or at the last reachable copy. |
| `append-compact` | Same workload, C replaces R on initially compactable metadata. No payload sweep. | Compaction may advance metadata while preserving all placements. |
| `retire` | Two refs, retained depth 2, one victim P. The primary projection grows from PQ to PQQQ, sibling from Q to QPQQ. One owner restart, repeatable observation, independent grace and planning, final exclusive recheck. | Exact ticket owner, both heads, grace and retained suffixes must allow the deletion. An observed stale ticket can be resubmitted. A new ticket restarts grace. |
| `repair` | One repack workspace, one install or no-replace collision, one competing append, one sibling adoption and retirement. Cancellation and stop before swap, ACK or lost reply after it. Exclusive orphan return may stop and repeat. | Only a proven private install unused in **all** publication history can be returned. Preserve every collision winner and published object, including beyond a retention horizon. Reconcile from exact history only. Cleanup of a proven orphan is repeatable. |
| `lease` | Two successive reader sessions, one head advance. An admitted private witness, fresh proof probes, busy owner, delayed release, cancellation and close. | A hit requires the live session, generation, pack ID, physical digest, frame descriptor and freshly read stored bytes. Only the busy operation may release its decoder. A cancelled read cannot finish successfully. |
| `fence` | Separate R1-C protected-ref projection. One old candidate bound to the initial parent, one resource-side renewal or transfer, one fresh publication, two principals and a pinned reader. | Reject old epochs even on same-owner renewal with unchanged parent. Reject a different principal with current epoch. Keep the reader's view. |

The first two graphs use the [local generation protocol](../../docs/architecture/REPOSITORY-GENERATIONS-CANDIDATE.md),
especially `RepositoryStore.UpdateAsync` and `PublicationFiles.TrySwapAsync`.
A head is a sequence of committed operations after genesis. P contains x
and dead data, Q contains x. A and B introduce separate live objects in
fresh packs. The bit sets encode P=1, Q=2, A=4, B=8. A single physical
representation per retained key is selected by each root. The complete
direct index is modeled by its projection onto this membership. R replaces
P by Q only. Up to two contenders can win before the last job, so three
attempts suffice. R losing CAS models an explicit new plan on a fresh
basis. A cancelled or superseded seal may leave unreachable files. One
immutable pin spans any number of reads. The coarse sweep fence covers
every active local reader and writer.

The [collection contract](../../docs/architecture/REPOSITORY-COLLECTION-147.md)
and `Catalogs/{Retention,Retirement,Repack,CollectionRecovery}.cs` govern
the retention and repair graphs. P and Q in `retire` project the presence
and absence of P, independent of other packs in those generations. Policy
is fixed. The owner bit distinguishes a new store after restart. A tick
means the grace interval elapsed for a receipt. Planning and grace can happen
in either order. The worker holds one receipt, so re-observation discards
its preceding plan and clock. A sibling Q in `repair`
records use of an installed object, and Q- preserves that historical fact
even after the sibling moves away. One returned
object stands for one prefix step of an exclusive cleanup. The interruption
in this graph forgets volatile work and preserves completed effects.
It does not model write loss, a torn record or a power cut.

In [reader verification](../../docs/architecture/REPOSITORY-READER-VERIFICATION-20270101.md)
the lease epoch denotes object and handle lifetime inside
`Verification/VerifiedPackSession.cs`. The close/cancellation edge models
revocation observed before successful completion. The
[protected-ref contract](../../docs/architecture/REPOSITORY-R1C-RESOURCE-FENCING-20261211.md)
instead uses a resource activation epoch. The graph fixes one scope,
well-formed candidates, unique operations and trusted activation. It
projects just the owner and epoch tests with a pinned reader. Ordinary
managed publication has no such distributed grant. These graphs do not
compose the R1-C backend with ordinary publication.

## Search, controls and frozen gate

[The machine](machine.py) generates choices. [The oracle](oracle.py)
imports no machine or checker. It reconstructs winning membership by
replaying the intent log into logical locations, marks the retained
suffixes of explicit histories, checks observable effects and evaluates
known probe identities. All checks apply **before** deduplication,
including self-loops and edges back to a visited state. Required observations
in `obligations` include all six commit permutations in each writer graph,
loser reloads, historical reads, retirement after restart, repeated cleanup,
the same physical object across leases and both kinds of stale writer.
V2 also requires a fresh observation after restart and with unchanged heads,
a pre-grace preview, CAS loss on either head alone and failed-reader exit.

[The checker](checker.py) explores a FIFO queue from each fixed initial
state. It uses exact immutable tuple equality. State hashes only accelerate
dictionary lookup. There is no random sampling, symmetry reduction,
partial-order pruning, fairness or progress assumption. Repeated identical
states share their remaining transitions. Busy waiting and internal I/O
steps with no modeled effect are omitted. Each graph is separate, so the
claim excludes arbitrary combinations of the six workloads.

Each transition costs one. Outgoing labels are unique per source and sorted
by ASCII. Inductively the queue discovers each state by its shortest,
lexicographically first trace. Extending an alternative prefix to that same
state cannot yield a shorter or earlier witness. The first failing edge is
therefore canonical in this graph. Each witness retains its action list,
failure and terminal pair, and is replayed without the search table. The
transcript SHA-256 covers the initial ASCII `repr` followed by each checked
`(source discovery index, event, target state)` representation, one per line.
For negative controls this covers the search up to and including failure.

Every baseline edge must match an explicit event contract. The frame
rule preserves all fields outside its declared write set. The oracle
checks phase and outcome classes, conservation of ownership and
membership from the intent history. It constructs no next states.
Unknown or missing coverage markers fail the check.

After graph exhaustion, `challenge` injects the following changes into
each baseline edge. It requires the same oracle to reject every attempt.

* Replace a changed result with the predecessor.
* Undo each changed top-level field individually. For the writer tuple
  also undo each changed field of each job individually.
* On every unchanged top-level field that varies anywhere in the graph,
  substitute the first observed distinct value in BFS discovery order.

These extra edge probes never expand the graph. They exercise detected
and omitted effects without a candidate-specific fault list. They do
not enumerate every value, label change, missing transition or correlated
fault. Counts are separate from shortest named counterexamples.

The 64 single-fault experiments and exact expected first violations are
frozen in `checker.MUTATIONS`. They remove individual publication, rebase,
reader, compaction, retention, retirement, recovery, lease and fencing
guards. Every baseline must exhaust its graph with all required observations.
Each negative control must produce its designated violation and replay.
Fail on any missing or unexpected result, ambiguous label, changed source
fingerprint or deterministic replay difference. Integer arithmetic is
unbounded. The safety fuses are 65,536 states and discovery depth 128 per
graph, 384 MiB of address space and 48 CPU seconds per process. Overflow,
resource exhaustion or interruption invalidates the run. No truncation.

A pass qualifies a **local checker candidate** only. Record DEFER pending
original hosted evidence and independent audit. A failure rejects this
revision for qualification and requires an explained new run. Actual .NET
concurrent, process-cut, native filesystem and backend checks remain
independent mandatory gates. This checker cannot establish power-loss
durability, authenticated checkpoints, hardware memory ordering,
crash-safe publication, production performance or compatibility of bytes.

## Reproduce

Use the stdlib on Linux x64. The retained capture pins CPython 3.14.10
(Clang 23.1.3, binary SHA-256
`32b6777d62aba66726091c65e4a4631073a49b069e4267cc83d4a5df14009f91`).
Run from the root of a clean checkout. Use a fresh path and unused UTC
sequence for a new capture. No application data or .NET build is needed.

```bash
lab=tools/repository-retention-model
python3.14 -B "$lab/test_checker.py"
PYTHONHASHSEED=0 taskset -c 2 python3.14 -B "$lab/run.py" capture 003 /tmp/retention-003.json
python3.14 -B "$lab/run.py" verify /tmp/retention-003.json
```

Pin an available logical CPU, replacing 2 as necessary for independent
runs. The definition fingerprint binds the full protocol, corpus generator,
oracle, checker, runner and tests. The capture records the clean commit,
tool identity, host, timing, peak RSS and all graph observations. Verify
recomputes every graph and compares the deterministic results. Timing
and host fields describe the original run only. Verify the raw file's
published digest separately for provenance.

For offline regression replay, run `bash tools/repository-retention-model/replay.sh`
after all three raw records are present. This post-capture check reconstructs
the exact v1 and v2 sources in private temporary directories from reverse
diffs, checks all raw records and source manifests, runs all three test
suites and replays all campaigns. A shallow checkout suffices. Linux, Bash, Git,
sha256sum and CPython 3.11+ are required. No fetch or external package
installation is involved. No historical capture is overwritten.
