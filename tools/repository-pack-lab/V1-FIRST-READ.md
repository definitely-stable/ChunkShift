# REPO-INDEX-002 · Verified first-read comparator

Refs #145, PR #643. Compare a whole-object directory with the earlier
[direct A images](V1-SEGMENTS.md) before considering a new sub-file
directory for E2. Each smaller range is an independently authenticated
GIX. The GIC already has its bounds, dimensions and digest. An open still
reads and checks the whole file. No wire change or Pack v1 rewrite.

## Decision rule

Require every exact answer, physical byte equation, cold open prediction
and paired input to match. Reject a mismatch. Enforce ≤64 MiB of active
images and ≤1 GiB peak RSS per C# worker. Keep the 72 B/key local
synthetic envelope including tables, framing and catalog. Report real
table duplication and the slot ceiling explicitly. The same-image change
should reduce median elapsed time on the real distributed 1k batch and
reduce allocations on the 100M distributed control. Report slowdowns.

Test a 1 MiB target at 100M irrespective of the smaller results. Recommend
this opt-in profile for sparse local reads only if it reduces both GIX
bytes and first-call elapsed time by at least 2× against the updated
unsplit reader on random 100M × 1k and real 1M × 8. Report every
counterexample, additional opens, one-time cost and time to amortize.
Keep the writer default. Defer any global target, inner directory,
production selection and freeze. A single large observation is a screen.

## Method

Use the exact original catalogs, hard-linked immutable input files and
reference manifest SHA-256 from [REPO-INDEX-006 run 001](../../docs/research/results/data/REPO-INDEX-006-20261231-001/results.json).
Each target stages a fresh generation independently from the original in
a separate directory. Time partitioning including flush and catalog
installation separately. No head change or activation in the timers.
Check mixed and BLAKE3 refinements at 16 KiB against every source field
with [the independent checker](v1_first_oracle.py). Also check every
row of the real 1M × 1 MiB refinement. These inputs already have separate
pack admission evidence. Check physical coverage of the 100M child
outside the timings. Preserve source generation boundaries.

Compare the prior Repository binary at
`f325a5ba7783e4e6d08ec6c267399e4e59ad9a98` (parent), the current reader
on the same bytes (current), then current on the indicated MiB targets.
Use the identical current lab binary and dependencies, substituting only
the parent Repository DLL in an isolated copy for the first control.
The old reader also checks a new 1 MiB real catalog for compatibility.
The real 16 MiB goal exceeds the original GIX length. Verify its no-op
and use current as that timing.

| Profile | Fixed queries | Goals in MiB | Fresh processes per cell |
|---|---|---|---:|
| Real SHA-256, 1M, 1,024 packs | 1, 8, 32, 1,000 | 1, 2, 4, 8, 16 | 3 |
| Synthetic ordered, 1M | 8 random, 1,000 clustered hits | 1, 2, 4, 8, 16 | 1 |
| Synthetic ordered, 10M | 32 random | 1, 4 | 1 |
| Synthetic ordered, 100M | 1,000 random | 1 | 1 |
| Same 100M, original spread | 1,000 boundary-aligned | 1 | 1 |

Real inputs use the first N objects from the [prior independent encoder](V1-SEGMENT-REUSE.md)
before sorting. Use Python 3.14 random sampling without replacement,
seed 145, over the complete rank domain for each random case. Every
fourth object or rank is a miss. Clustered hits start at rank 200,000.
Spread keeps the original five inputs per 500,000-row block, including
the miss beyond each block's last key. Query selection never follows
new segment boundaries. Recompute the complete answer digest independently,
including missing keys and every descriptor and frame field. Predict opens
from authenticated GIC ranges. Reconstruct the synthetic geometry from
the byte budget offline. Retain the small real catalogs for offline audit.

Alternate forward and reverse order across workloads and real rounds.
Each measured call uses a fresh process, tiering disabled, a fresh view
without spares and one sorted batch. Warm the code on two tiny unrelated
files before opening the measured catalog. Exclude key generation, output
allocation and final digest from timing. Include catalog read and view
construction in elapsed totals, then all reads, verification, search and
position-checked emission. Report separate open and batch costs. Record
wall time, process CPU, managed allocations and the change in Linux
process minor and major faults. RSS is the maximum of sampled working
sets, reported peaks and wait4 at exit. Use medians of per-call totals
without removing outliers. This is application-first access with an
uncontrolled OS cache. File opens and bytes are local request proxies.
There is no remote transport, mmap, persistent trust cache or simulated
network latency.

## Reproduce

Use the same filesystem for `images` and the run directory with at least
10 GiB free. Supply the output root from [the scale protocol](V1-SEGMENTS.md).
The offline audit needs only the repository and Python 3.14.

```sh
lab=tools/repository-pack-lab
dest=$(mktemp -d)
git worktree add --detach "$dest/parent" f325a5ba7783e4e6d08ec6c267399e4e59ad9a98
dotnet build "$dest/parent/src/ChunkShift.Repository" -c Release
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_first.py" "$dest/run" --images "$images" --parent "$dest/parent" --sequence 001
python3.14 -B "$lab/v1_first.py" "$dest/run" --audit
git worktree remove "$dest/parent"
```

Record a new sequence for every retained run. Source and binary hashes,
platform, order, raw workers and the input reference belong in the record.

## Capacity replays 002 and 003

Run 001's exact-length reader allocated 362 MiB to fetch 958 MB of GIX
in the random 100M case with 1 MiB targets. Neighboring objects often
differ by just 14 bytes. Compare it to retaining the largest **touched**
private buffer, refilling only the current file length. Charge the actual
capacity. A larger incoming object releases an undersized buffer first.

Reuse the first run's immutable files, input pins and exact query files
regenerated from the same functions. In a common new harness compare
the Repository assembly built at `ea545bec3f78b86a4d992a3f4bb9de271159870e`
with the candidate. Verify the SHA-256 of the assembly loaded in each
process after the timer. Use three consecutive pairs per cell, alternating
which goes first within and across cells. Keep all samples. The cells
are real 8 and 1k each at original and 1 MiB, original synthetic 1M
cluster and 1 MiB synthetic 100M random and spread. All other measurement
boundaries and correctness and resource gates above still apply.

Require the final retained bytes to equal the last image for exact and
the largest image touched for capacity. Require identical answers, bytes
and opens. Retain the capacity optimization if **each** 100M layout
has at least 10× lower median total allocation with median elapsed time
no more than 20% above the paired exact control. Report the other cells.
No change to the default segment target follows.

Run 003 repeats this check after explicit private window argument
guards. Reverse the first mode in every pair using the odd sequence
number to balance order across both runs. Keep 002 visible as a
pre-guard result. Evaluate 003 independently, including regressions on
short workloads. Keep the 100M allocation and time gates unchanged.

Use the saved Release Repository assembly from 001 as `exact` or build
that revision in a separate clean checkout. Use the directory containing
001's staged child files as `previous`. Use a new directory for the replay.

```sh
python3.14 -B "$lab/v1_first_fit.py" "$dest/replay" --images "$previous" --exact "$exact" --sequence 002
python3.14 -B "$lab/v1_first_fit.py" "$dest/replay" --audit
```

As a separate untimed check, [v1_first_map.py](v1_first_map.py) derives
all eight synthetic child catalog digests solely from the original
authenticated images and expected distribution. It checks every source
PackOrdinal run, hashes each expected child column and remapped table,
and binds all those digests, projections and the parent into the expected
catalog. It needs the original scale directory and the retained record.

```sh
python3.14 -B "$lab/v1_first_map.py" docs/research/results/data/REPO-INDEX-002-20261231-001 "$images"
```
