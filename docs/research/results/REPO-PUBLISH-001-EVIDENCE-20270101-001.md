# REPO-PUBLISH-001 · Small appends to direct A generations

| Field | Value |
|---|---|
| EvidenceId | `REPO-PUBLISH-001/EVIDENCE-20270101-001` |
| Status | EVIDENCE_READY |
| Owners | #11 and #139, PR #645 |
| Date | 2027-01-01 |
| RunId | `REPO-PUBLISH-001/RUN-20270101-001-a8d7a96-linux-x64` |
| Definition SHA-256 | `493d64a34a7cadd7589b6b9e0e5f6593960516a8125f4d9c9d978053cd0b1ee8` |
| [Raw record](data/REPO-PUBLISH-001-20270101-001/results.json) SHA-256 | `0df345015af94c04ebdc80a2f30fa6a39219092bba1e99713a6f3ae2b060f674` |

## Hypothesis and frozen decision rule

Can small appends avoid sorting most physical rows on a fresh store and
repeating proven cross-segment coverage on an acknowledged parent while
still validating **every** active segment? The
[predeclared protocol](../../../tools/repository-pack-lab/V1-PUBLICATION.md)
requires correct persisted objects, recovery and integrity checks.
For every size, the median of repeated publications must improve in
both launch orders. A slower first publication in both orders at any
size or a measured child above 1 GiB peak RSS disqualifies adoption.

## Compared lanes and included run

| Lane | Clean source revision | Repository assembly SHA-256 |
|---|---|---|
| Parent | `f51663110c539fc4e4515b34e1690d9952862bdc` | `fa6aabcf39ca1df39690aa3baaef45f63acdaea9d5af0f2c86b65e341c12f88f` |
| Candidate | `a8d7a96425074bbe3d59d1dac474ac323ccc52c0` | `9f3ddfe705c14e0f685f1e8efebf2f174c7ef13478cbff9d1e23170794871a60` |

One Release JIT driver loaded the corresponding Repository assembly
in each isolated child. Linux x64 6.18.64, AMD EPYC 9V74, affinity CPU 2,
cgroup quota four CPUs and 32 GiB. SDK 10.0.204, runtime 10.0.8, tiered
compilation disabled, Python 3.14.10 and libzstd 1.5.7. The raw record
contains the source, binary and pack hashes, exact command and UTC times.
The full run including fixture setup and checks took 106 seconds.

The [original direct A study](REPO-INDEX-006-EVIDENCE-20261231-001.md)
supplied two independently checked corpora. A third genesis joins the
pinned segments on overlapping levels. Its row count exceeds the
1,048,576-entry admission table. Both lanes use a 64 MiB image budget per
view. The candidate permits a separate 16 MiB extent array alongside
the existing bounded sorter. The writer also merges sorted root entries
directly. The comparison measures these changes together.

| Input | Packs | Initial locations | Stable segments | Initial GIX bytes |
|---|---:|---:|---:|---:|
| mixed | 128 | 64,000 | 8 | 3,867,392 |
| ceiling | 1,024 | 1,000,000 | 4 | 62,311,680 |
| combined | 1,152 | 1,064,000 | 4 in L1 and 8 in L2 | 66,179,072 |

Per input, run parent then candidate and repeat in reverse order.
Each worker starts with the same pinned seed for its input. After JIT
warm-up on an unrelated directory, publish three preinstalled packs
one by one. Each adds one new key, another copy of an existing key and
296 GIX bytes. Time through acknowledgement, with barriers and ref
replacement. Use step 1 for a fresh writer and steps 2 and 3 for the
same writer on its newly accepted parents. No runs or outliers excluded.
There were 12 measured processes and 36 successful publications.

## Results

Wall times are medians [minimum, maximum] in ms. Ratios use unrounded
medians. Each cell has two observations for the first publication or
four for repeated publications. Steps in the same process are related.

| Input | Step | Parent ms | Candidate ms | Speedup |
|---|---|---:|---:|---:|
| mixed | First | 185.45 [169.89, 201.01] | 87.25 [84.82, 89.68] | 2.13× |
| mixed | Repeat | 160.86 [146.09, 209.51] | 35.06 [34.47, 36.36] | 4.59× |
| ceiling | First | 3,477.45 [3,401.55, 3,553.35] | 1,339.24 [1,300.73, 1,377.75] | 2.60× |
| ceiling | Repeat | 3,928.96 [3,531.38, 4,703.97] | 246.09 [211.18, 267.61] | 15.97× |
| combined | First | 6,069.58 [5,582.06, 6,557.10] | 1,949.87 [1,915.13, 1,984.60] | 3.11× |
| combined | Repeat | 5,437.46 [4,931.82, 5,716.92] | 329.01 [217.42, 362.51] | 16.53× |

The decision compares repeats separately by launch order. Each pair
below is parent → candidate in ms, using two steps for each worker.

| Input | Parent launched first | Candidate launched first |
|---|---:|---:|
| mixed | 153.53 → 35.90 | 185.13 → 34.57 |
| ceiling | 3,749.27 → 246.09 | 4,297.37 → 239.40 |
| combined | 5,615.32 → 260.43 | 5,146.50 → 358.54 |

### CPU, allocation and I/O

Medians per publication, parent → candidate. The admission interval runs
from staged ref through replacement. It includes ref readback, verification,
lock acquisition and compare-and-swap. Linux process character counters
include runtime activity and filesystem cache hits. They cannot establish
device I/O or exact scratch traffic.

| Input | Step | CPU ms | Admission interval ms | Managed MiB allocated | Read MiB | Written MiB |
|---|---|---:|---:|---:|---:|---:|
| mixed | First | 168.98 → 74.75 | 159.17 → 66.85 | 14.81 → 9.27 | 3.72 → 3.72 | 0.012 → 0.012 |
| mixed | Repeat | 151.71 → 20.98 | 147.63 → 15.43 | 14.81 → 8.26 | 3.72 → 3.72 | 0.012 → 0.012 |
| ceiling | First | 3,447.04 → 1,311.23 | 3,451.90 → 1,305.46 | 33.21 → 40.36 | 147.17 → 59.59 | 87.657 → 0.080 |
| ceiling | Repeat | 3,898.26 → 232.72 | 3,895.52 → 227.74 | 33.20 → 24.79 | 147.17 → 59.59 | 87.658 → 0.080 |
| combined | First | 5,973.00 → 1,920.49 | 6,009.69 → 1,916.91 | 35.00 → 49.19 | 248.47 → 63.30 | 185.262 → 0.090 |
| combined | Repeat | 5,409.93 → 313.39 | 5,417.85 → 307.20 | 35.00 → 26.37 | 248.47 → 63.30 | 185.263 → 0.091 |

Maximum process RSS includes warm-up and all three steps. It was
59.85 → 52.99 MiB for mixed, 118.98 → 107.72 MiB for ceiling and
116.05 → 116.38 MiB for combined. The largest initial publication
allocated an additional 14.19 MiB on the managed heap. The extent table
and sorter can coexist. This sample supports a latency improvement and
does not establish a general reduction in peak memory.

Most of the gain appears between ref staging and replacement. For
combined repeats the candidate still read 63.30 MiB per publication,
close to the 63.11 MiB of active GIX bytes alone. The table removes much
of the sorting work on a fresh writer. A repeat can reuse the previous
coverage proof while checking the delta and all changed keys. Segment
verification and the retained-file walk remain proportional to their
respective inputs.

## Reproduction and compatibility

Use the [matched reproduction commands](../../../tools/repository-pack-lab/V1-PUBLICATION.md#reproduction)
at the measured candidate commit. The input pack fingerprints come from
`v1_segments.INPUT` for `mixed` and `ceiling`. The original decoded index
record has SHA-256
`3897882800d474b4f2e5d350e38a88397662004826fd35d5d27dd0f94b8531bc`.
For an offline check with the measured revision in Git history, run

```sh
python3.14 -B tools/repository-pack-lab/v1_publication.py \
  docs/research/results/data/REPO-PUBLISH-001-20270101-001/results.json \
  --audit --verify-source
```

Python reproduced the expected generation after every publication,
compared the bytes of each new GIX, GIC, root, generation and final ref
and checked all packs and stable GIX pins after each worker. The combined
seed passed a full C# scrub before timing. A separate post-run full scrub
of the first candidate worker's final combined generation
`2a81d8df9624d24c64adaeec8cb587ce552d4559c182b0a202821dc971c8f770`
matched the pack projection for 1,155 packs and 1,064,006 locations.

[Regression tests](../../../tests/ChunkShift.Repository.Tests/Catalogs)
cover disjoint inherited segment damage even at unchanged size and
timestamp, stale parents, lost acknowledgement, compaction, rebuild,
manifest-only updates, duplicate keys, logical lengths, cumulative
budgets and mixed table/sort validation. The Release build and all 758
Repository tests passed on Linux x64. The portable subset passed 272
cases. All 44 unchanged Fixed24 vectors and 3,797 cross-language verdicts
agreed. JIT and trimmed NativeAOT agreed in 12 probe cases. The timings
apply only to JIT. No identities, wire formats, package versions or public
APIs changed.

The lab passed 160 Python tests, ten publication interruption points
including the CSM install and three compaction interruptions. Six competing
appends, rebuild and compaction preserved all eight packs and 16 locations
with a pinned reader and runtime file locking disabled. A separate pair
of real pack fixtures retained the identical root through compaction and
rebuild at 68,000 locations. These are correctness checks outside the
timed run.

## Decision and limits

**ADOPT** for local direct A publications in #645. Both launch orders
improved on first and repeated publications at every tested size. The
largest worker stayed below 119 MiB. Keep the bounded sorter for overflow
and full admission for an unproven parent or a changed layout.

This short result does not estimate p95, cold-storage performance, remote
latency, durability or behavior on Windows or Arm64. It covers three
small appends per worker with no CSM changes, compaction or contention
during timing. The largest input exceeds the table by only 15,424
initial locations. Most of it still fits. Do not extrapolate the first
publication speedup far beyond the table, or any of the ratios to 100M
or 1B. A follow-up should isolate the residual cost of pinned segment
reads and the retained-file walk, and measure first writes with a much
larger overflow before changing the memory budget.
