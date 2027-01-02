# Physical repository qualification beyond one million objects

**Status — sizing and rehearsal only.** These figures estimate resource needs for
two future runs of the staged worker at `9b28f18`. Neither run took place.
There are no measured 10M or 100M repository times, RSS values or restoration
results here. The earlier billion-location direct-index experiment isolated
index geometry. It did not store or restore one billion physical frames.

## Scope and prerequisites

Use the original Array.Sort, direct A, SHA-256, accelerated CRC32C with the
portable fixture cross-check, Raw Fixed24 and fresh trusted local directories.
Each fixture stores N distinct UInt32LE values, an additional physical copy of
zero and two additions of 1,024 and 1,025 locations. The pack capacity is
50,000. Run one command at a time, pin one allowed CPU, set
`DOTNET_PROCESSOR_COUNT=1` and `DOTNET_GCHeapHardLimit=30000000` (768 MiB).
Use .NET 10 Release as in REPO-PUBLISH-005. Confirm local filesystem barriers,
free disk, inodes, a separate private TMPDIR, ≥512 file descriptors and no
overlapping large work. Retain the git commit, DLL hashes, device model,
runtime, CPU throttling, cgroup memory, swap, free-space and host-load traces
with each result. Time the entire command including resume and shutdown.

Run the worker's sizing-only `repo-physical plan N 50000 accelerated` first.
Cross-check its byte limits against [plan.py](plan.py). Rehearse staged
recovery and stale-pin rejection on the small smoke fixture. Before 10M,
schedule one **separately budgeted** case crossing 2,097,152 addresses to
calibrate the physical-order sort described below. Require complete
validation and actual CPU, wall, scratch, descriptor and RSS high-water marks
at 10M before reserving 100M. Scale only if that measurement supports it.
The large stages exceed a short-check budget.

## Disk and memory reservation

All byte counts are logical bytes. Free-space floors use decimal GB.
Separate volumes are assumed. If the volumes coincide, add the floors.
The 10M fixture must be archived or separately reserved before running 100M.

| Item | 10M | 100M |
| --- | ---: | ---: |
| Physical addresses L | 10,000,001 | 100,000,001 |
| Packs P | 202 | 2,002 |
| Pack files | 640,034,000 | 6,400,336,400 |
| Complete rebuild runs / upper bound on G5 segments S | 21 / 21 | 201 / 201 |
| Repeated PackTable rows, upper bound | 4,242 | 402,402 |
| Repeated PackTable bytes, upper bound | 322,392 | 30,582,552 |
| Full G5 GIX image, upper bound I | 620,324,470 | 6,230,601,910 |
| G5 GIC upper bound / largest GIC including G3 | 2,448 / 2,560 | 22,608 / 22,720 |
| One staged GIX, upper bound D | 31,015,448 | 31,152,248 |
| Permanent allowance | 2,568,116,274 | 25,159,250,994 |
| Scratch R | 920,000,092 | 9,200,000,092 |
| R + D across both volumes | 951,015,540 | 9,231,152,340 |
| Start floors, repository / scratch | 3.1 GB / 1.25 GB | 30 GB / 11 GB |
| Minimum free cgroup headroom with tmpfs | 3 GiB | 13 GiB |
| Scratch writes for up to eight full sorts | 7,360,000,736 | 73,600,000,736 |
| Prior pack SHA-256 rechecks across invocations | 9,280,425,432 | 380,819,930,232 |

For the single alternate, each nonfinal segment takes at least 499,999
locations. Hence `S = ceil(L / 499999)`, `I = 62L + S(96 + 76P)` and
`D = 62 × 500000 + 96 + 76P`. Counting the alternate as another primary
is conservative. GIC bytes are `96 + 112 × segment count`. G3 can retain
two added segments above the G1 set. Reserve `64L + 168P + 3I + 64 MiB`
for packs, G1, G4, G5, deltas, losing candidate and small metadata. Scratch
`R = 92L` supports a complete sort in one 256-way merge. The largest
reader buffers total 989,184 / 9,467,904 bytes at 512 rows per run. A
500k-row logical buffer takes about 52 MB. A 128 MiB view limit applies per
view. The worker keeps views of several generations. Neither the per-view
limit nor the managed cap establishes a bound on process RSS. On tmpfs,
spilled bytes also consume cgroup memory. Monitor both volumes and memory
during all phases. The worker's live-file samples at segment staging cover
the logical rebuild sort and its simultaneous segment. They do not sample
every moment of subsequent physical admission.

The 16 MiB admission map in `IndexStore.ValidateView` holds 2,097,152
8-byte extents. A pack requiring deferral needs room for its ordinal range.
Out-of-order addresses without map space use a separate external sort by
PackId and ordinal. This is absent from the 1M calibration. Staged processes
start without the previous writer's in-memory admission receipt.
`PublicationFiles.TrySwapAsync` admits the candidate before its final
freshness test. Reserve full physical sorts for G1, the winner, the stale
candidate, its rebase, G4 and G5, in addition to two logical sorts.
The 8R allowance is cumulative write traffic under this deterministic
schedule, with up to the same amount read back. These sorts are sequential.
Any additional retries invalidate the model.

## CPU and elapsed-time budget in seconds

The table gives **estimates** under two CPU assumptions and a proposed
cooperative timeout for each invocation. The preparation row aggregates
the individual cohorts. Its largest single timeout is 67 / 240 seconds.
Detailed per-command budgets are in [10M](plan-10000000.json) and
[100M](plan-100000000.json). Do not use the aggregate as a worker timeout.

| Stage | 10M CPU | 10M stress CPU | 10M wall cap | 100M CPU | 100M stress CPU | 100M wall cap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| prepare × 11 / 101 | 200.7 | 200.7 | 611 | 4,869.3 | 4,869.3 | 14,659 |
| publish | 382.7 | 499.4 | 1,499 | 4,343.7 | 5,677.1 | 17,032 |
| append | 429.3 | 779.3 | 2,338 | 4,777.7 | 8,777.7 | 26,334 |
| compact | 172.8 | 289.4 | 869 | 1,878.3 | 3,211.7 | 9,635 |
| baseline | 21.3 | 21.3 | 64 | 195.2 | 195.2 | 586 |
| recover | 252.3 | 368.9 | 1,107 | 2,853.2 | 4,186.5 | 12,560 |
| projection | 70.3 | 70.3 | 211 | 687.6 | 687.6 | 2,063 |
| verify | 34.2 | 34.2 | 103 | 323.6 | 323.6 | 971 |
| history | 12.0 | 12.0 | 37 | 69.6 | 69.6 | 209 |
| queries | 121.1 | 121.1 | 364 | 1,180.9 | 1,180.9 | 3,543 |
| Total | 1,696.5 | 2,396.5 | 7,203 | 21,179.2 | 29,179.2 | 87,592 |

Calibration uses the uninterrupted 1M physical pilot (80.47 CPU seconds,
139.09 wall seconds on a shared host). Nominal CPU totals are 28.3 minutes
and 5.88 hours. At twice nominal CPU allow roughly 57 minutes and 11.8 hours
of wall time before independent replay. The sums of all cooperative wall
caps are about 2 and 24.3 hours. These are reservation scenarios. They
exclude the calibration case, interruptions, external verification, queueing
and diagnostics. No percentile, prediction interval or upper bound follows
from a single pilot.

The executable model scales pack creation and physical verification by
`u = N / 1M`. It uses `s = u × log2(L) / log2(1000001)` for publication
and recovery, image ratios for appending, compaction and projections, the
largest segment ratio for historical samples, and the ratio of `3I + D`
to the observed query image reads for queries. The pilot coefficients in
seconds are 11.775 create, 2.576 verify, 22.083 publish, 7.083 append
including readers, 4.767 compact, 1.286 baseline, 10.904 recover, 6.186
projection, 1.809 history and 12.000 queries. Each command adds two
seconds for process and receipt overhead plus the previous pack bytes
divided by 100 MB/s. This conservative planning allowance is below the
observed pilot GIX hashing throughput, but prior views and file metadata
may cost more. The additional physical admission allowance is 10s or
20s times the sort scaling factor **per admission**, using the pilot
rebuild and initial index creation intervals as rough proxies. Physical
order has a different comparison cost and input distribution. Recalibrate
after crossing the map boundary. Proposed cooperative caps are
`max(30, ceil(3 × stress CPU seconds))` per command. Watch wall time as
well as CPU. Page faults, fsync, throttling and process preemption can
dominate the elapsed time.

## Run order and stop conditions

1. Start a private absent path with
   `repo-physical DIR N 50000 accelerated prepare start SECONDS`.
   Check the integer exit code, complete JSON, prepared coverage, checksums
   and measured budgets. Save each immutable response, stderr and the
   checkpoint digest outside the fixture. Supply only the previous
   `next` and `checkpoint` to the following invocation. The worker rehashes
   every existing pack on every resume. Each cohort adds at most 1M actual
   frames in whole packs. At this geometry the last cohort is the final
   1,025-frame pack. Preparation alone does not publish a generation.
2. Publish G1 with N−2,048 addresses. Require G2 and G3 through one forced
   conflict and rebase. Check the original readers, two locations of zero
   and payload leases. Compact to G4 and retain the ordered VisitAll digest.
   Deny the complete index namespace, require a clean open failure, rebuild
   G5 from physical packs, and restore the old namespace. Require a fresh
   namespace, the same membership root, precise coverage and the ordered
   digest. These production operations remain indivisible.
3. Independently decode the G5 direct rows alongside VisitAll. Verify all
   pack bytes, SHA-256, portable CRC32C, every Fixed24 row, hash ordering
   and logical UInt32LE output of exactly 4N bytes. Check G1–G4 history,
   positive and negative point queries and sorted 1k, 10k and 1M batches.
   Require `next=done` and complete receipts through every phase.
4. Stop on any mismatch, stale pin or unexpected head, nonzero exit,
   malformed or partial result, missing rejection, unexplained retries,
   changed fixture, leaked sort files, wrong spill count or size, RSS
   above 1 GiB, unexpected paging, missed timing budget or exhausted
   reserve. In flight, keep at least the difference between the free-space
   floor and the modelled allowance available on each volume. Invalidate
   the plan if concurrent activity threatens this margin. If CPU exceeds
   its estimate, preserve the current response and recalibrate before
   proceeding. Cancellation is cooperative. A failed stage cannot advance
   the checkpoint. A cancelled preparation may retry only after validating
   the prior receipt and checking cleanup. A failed publication or hard
   interruption may have changed state. Preserve its evidence, reconcile
   the active head and restart in a fresh directory if continuity is lost.
5. The existing external Python replay is limited to 1M. Larger independent
   certification needs a separate bounded streaming replay for pack and
   segment bytes, with exact ordinal coverage (for example a disk bitmap
   indexed by pack and ordinal), descriptor pins and full ordering. Budget
   it separately. The C# fixture's independent wire pass cannot establish
   that a second language implementation handled these scales.

The staged worker validates all prior packs on each invocation. If that
cost dominates, evaluate a verified immutable snapshot mechanism or fewer
reopenings under a newly measured budget. Never replace SHA-256 with size
or timestamp checks.
