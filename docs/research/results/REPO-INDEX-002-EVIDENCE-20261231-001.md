# REPO-INDEX-002/EVIDENCE-20261231-001 · Verified first reads

Refs #145, [PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).

**ADOPT** exclusive buffer reuse and stable byte ordering for the private
direct A reader. **ADOPT** a 1 MiB stable writer goal as an option for
sparse local reads when the slot and space budgets permit it. **DEFER**
a universal size, sub-file directory, remote policy and format freeze.
The default writer geometry, GIX and GIC bytes at that geometry,
Fixed24, codecs, identity and public surface stay unchanged.

## Question and method

A GIX has one SHA-256 over all its data. A partial fetch cannot verify
that pin. Can the existing [pinned directory and immutable files](../../architecture/GLOBAL-INDEX-V1-CANDIDATE.md)
limit the cost of the first batch without changing what an open verifies?
We tested this whole-object comparator for E2. A new generation can split
a stable range into independently sealed children at complete key groups.
It retains L0 and unaffected ranges. Activation still requires full
coverage and the conditional head update. No payload pack changes.

The [protocol and decision rules](../../../tools/repository-pack-lab/V1-FIRST-READ.md)
precede each comparison. Linux x64, AMD EPYC 9V74, quota four CPUs,
32 GiB cgroup. Release, .NET 10.0.8, SDK 10.0.204, tiering off,
Python 3.14.10. Each sample has a fresh process and reader. Warm code
on two unrelated images. Sum catalog open and view construction with
one checked sorted BatchLocate call. Include all selected object reads,
their full SHA-256, structural checks and emission. Exclude input
preparation, output allocation and the final witness. Report decimal
MB for transferred GIX bytes and MiB for process memory. The OS page
cache was uncontrolled. There were zero major faults in measured reads.
This measures first use by an application on this machine. A file open
is only a proxy for a request. No remote or cold-device timings follow.

### Run provenance

* **REPO-INDEX-002/RUN-20261231-001-ea545be-linux-x64** ·
  [raw 001](data/REPO-INDEX-002-20261231-001/results.json) ·
  `ea545bec3f78b86a4d992a3f4bb9de271159870e` ·
  SHA-256 `9b1621cb5433a03cda6bb67fa53cceed9c7f0b98b68cf6581bd65f7e8078c644`.
  Parent `f325a5ba7783e4e6d08ec6c267399e4e59ad9a98` built in a separate
  clean worktree. Only the Repository DLL changes in the copied lab.
  Both DLLs contain their respective revision. This run records binary
  hashes on disk. The coverage command in `V1IndexCommands.cs` was
  outside the definition list in 001. Its SHA-256 at that revision is
  `19335f8b120b2a8b3140e6829910b87ed0ab30e0b3a731c64a0d2366097d805c`.
* **REPO-INDEX-002/RUN-20261231-002-fbf1931-linux-x64** ·
  [raw 002](data/REPO-INDEX-002-20261231-002/results.json) ·
  `fbf1931cf7c893b36c7c34e8933c6f4d104f6336` ·
  SHA-256 `dbe3000c65af5f2d8fce81975e7ef14777d5a4560681556ff88cbe7ce43218d1`.
  Retained pre-guard comparison of exact length and capacity.
* **REPO-INDEX-002/RUN-20261231-003-9d8c810-linux-x64** ·
  [raw 003](data/REPO-INDEX-002-20261231-003/results.json) ·
  `9d8c81000574ea5b68ff8ef5183ed0ff6aefb218` ·
  SHA-256 `60d15e9e06149dd650487c62740fd572513bf29a34509ae69364a44ce509610c`.
  Final guarded reader. The replay reverses pair order. Both replays
  include the coverage command in their source lists and verify the
  actual loaded Repository DLL hash per worker against the designated
  binary. All three raw records bind the definitions, build inputs,
  runtime, CPU, call order, exact answers and resource counters.

## 001 · Same files and finer units

Parent is the original reader on [the original files](REPO-INDEX-006-EVIDENCE-20261231-001.md).
Current uses the same files with stable radix passes over varying bytes
of frame then pack ordinals and exact-length private buffer reuse.
The MiB columns use that same reader on new complete GIX objects.
Real data comes from one million verified frames across 1,024 SHA-256
packs. These are deterministic lab fixtures. The 1k random inputs have
750 hits and 250 misses. The original boundary spread has 800 hits.

| Index and queries | Parent ms | Current ms | 1 MiB ms | 2 MiB | 4 MiB | 8 MiB | 16 MiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| Real 1M, 1 | 127.64 | 78.68 | 3.08 | 7.19 | 14.76 | 35.12 | unchanged |
| Real 1M, 8 | 440.33 | 301.48 | 18.65 | 48.45 | 83.68 | 169.94 | unchanged |
| Real 1M, 32 | 399.90 | 236.64 | 62.69 | 103.69 | 138.77 | 286.38 | unchanged |
| Real 1M, 1k | 407.73 | 199.46 | 139.74 | 143.92 | 242.29 | 230.80 | unchanged |
| Synthetic 1M, 8 | 117.70 | 73.58 | 28.17 | 60.47 | 42.03 | 82.96 | 116.62 |
| Synthetic 1M, 1k clustered | 56.59 | 76.91 | 3.40 | 12.34 | 8.82 | 13.78 | 119.31 |
| Synthetic 10M, 32 | 776.21 | 583.06 | 61.72 | — | 280.98 | — | — |
| Synthetic 100M, 1k random | 11,271.84 | 11,385.88 | 1,777.87 | — | — | — | — |
| Synthetic 100M, 1k spread | 11,024.84 | 10,051.06 | 1,285.48 | — | — | — | — |

Real times are medians of three. Individual parent / current / 1 MiB
times for real 1k were 419.62 / 199.46 / 151.19, 306.62 / 155.16 / 124.02
and 407.73 / 347.00 / 139.74 ms. Order reversed in rounds one and three.
Synthetic cells are single observations. Random 100M ran 1 MiB, current,
parent. Spread reversed this order. Comparing small differences across
these timings is unreliable. The ordered random control took 1% longer
on the same images. The one-image cluster also regressed. Neither
requires sorting. The real 1k same-image median improved 2.04× and the
random 100M allocated total fell from 5,885.41 to 29.83 MiB.

| Workload | Opens current → 1 MiB | GIX MB current → 1 MiB | CPU ms current → 1 MiB | Minor faults current → 1 MiB |
|---|---:|---:|---:|---:|
| Real 1M, 8 | 4 → 7 | 62.31 → 7.31 | 303 → 19 | 5,854 → 987 |
| Real 1M, 32 | 4 → 25 | 62.31 → 26.12 | 237 → 63 | 5,848 → 2,243 |
| Real 1M, 1k | 4 → 64 | 62.31 → 66.99 | 200 → 141 | 5,929 → 3,184 |
| Synthetic 10M, 32 | 14 → 31 | 434.13 → 32.50 | 583 → 64 | 7,581 → 3,415 |
| Synthetic 100M, random | 199 → 920 | 6,170.91 → 958.47 | 11,331 → 1,834 | 7,691 → 13,746 |
| Synthetic 100M, spread | 200 → 800 | 6,201.92 → 750.58 | 10,015 → 1,323 | 7,689 → 11,108 |

Both sparse gates pass. Random 100M uses 6.44× fewer GIX bytes and
6.40× less elapsed time. Real 8 uses 8.52× fewer bytes and 16.16× less
time. The 1 MiB option opens 721 extra files for random 100M. For real
1k, every child is needed and the GIX bytes **increase**. The 4 and
8 MiB cases there also take longer than current. Do not infer a general
win for many small reads, especially with per-request latency.

## Size and one-time work

| Input and target | Files | Pack rows | GIC B | B/key with catalog | Stage ms |
|---|---:|---:|---:|---:|---:|
| Real 1M original | 4 | 4,096 | 544 | 62.312 | — |
| Real 1M, 1 MiB | 64 | 65,536 | 7,264 | 66.994 | 1,390 |
| Real 1M, 2 MiB | 32 | 32,768 | 3,680 | 64.497 | 1,331 |
| Real 1M, 4 MiB | 16 | 16,384 | 1,888 | 63.249 | 894 |
| Real 1M, 8 MiB | 8 | 8,192 | 992 | 62.624 | 678 |
| Synthetic 10M, 1 MiB | 600 | 3,080 | 67,296 | 62.036 | 4,759 |
| Synthetic 100M original | 200 | 25,000 | 22,496 | 62.019 | — |
| Synthetic 100M, 1 MiB | 6,000 | 30,800 | 672,096 | 62.036 | 49,191 |

Stage time covers source verification, complete child creation, flushing
and catalog staging. Activation is additional. At 100M the new files use
6,203,588,896 bytes. Keeping both generations needs about 12.41 GB
before filesystem overhead. Dividing stage time by the observed saving
gives a lower bound of six independent random 100M first calls or five
real 8-key first calls to cover staging alone. This model excludes
activation, retention and any cache reuse. A rebuild can write the
chosen layout directly.

The 16 KiB verification fixtures illustrate the opposite extreme. The
mixed 64k-frame set expands to 409 files and 116.08 B/key. Even the
4k-frame BLAKE3 set reaches 72.21 B/key. Both have alternate copies.
The 72 B/key gate applies to local synthetic layouts only. They all
pass. At 1B **projected** local entries with the same 500k source blocks,
1 MiB yields 60,000 slots out of the default 65,536 and 62,035,888,096
bytes. At one descriptor per key within a child, only
`floor((1,048,576−96)/138) = 7,597` primaries fit. That distribution
would need 132,000 slots. Check locality and slot headroom first.

## 002 and 003 · Refill a larger verified window

Small size variations forced fresh arrays at many of the 920 opens.
A window now charges its full retained capacity. Only the exact logical
prefix can be read, hashed, sealed or written. Before refilling, evict
the previous slot. Cached images never lend storage. In review after
002 we found that an invalid direct call to the internal window could
index storage beyond a smaller image. BatchLocate never produced that
ordinal. The 003 revision checks keys, physical rows and both cursors
against the logical dimensions and rejects use after a failed refill.
A regression test covers a 296 to 234 byte transition and an invalid key
at byte 256.

Both replays compare 001's exact-length reader to the capacity variant
on the same catalogs with the same queries. Each cell has three pairs.
The 003 capacity variant is the final implementation. All columns are
medians of per-call totals. Times from the two runs are kept separate.

| Input | Target | 002 exact → capacity ms | 003 exact → capacity ms | 003 allocated MiB exact → capacity |
|---|---|---:|---:|---:|
| Real 1M, 8 | original | 344.22 → 309.38 | 219.94 → 224.28 | 22.49 → 22.49 |
| Real 1M, 8 | 1 MiB | 21.12 → 19.59 | 20.38 → 25.30 | 3.83 → 1.86 |
| Real 1M, 1k | original | 325.93 → 357.12 | 361.80 → 359.35 | 22.49 → 22.49 |
| Real 1M, 1k | 1 MiB | 158.80 → 242.54 | 143.44 → 183.73 | 15.60 → 8.71 |
| Synthetic 1M, 1k cluster | original | 277.54 → 61.79 | 114.73 → 59.59 | 29.58 → 29.58 |
| Synthetic 100M, random | 1 MiB | 2,580.22 → 1,505.60 | 1,868.47 → 1,838.60 | 362.08 → 3.86 |
| Synthetic 100M, spread | 1 MiB | 1,918.60 → 1,083.33 | 1,244.46 → 1,205.90 | 318.70 → 3.75 |

The guarded reader meets both 100M gates. Random allocates 4,045,448 B
versus 379,669,488 B. Spread allocates 3,935,032 B versus 334,184,720 B.
Minor faults fall from 13,747 to 1,026 and from 11,290 to 996. Final
100M peak RSS is 38.73 MiB for each workload. The largest active
capacity in those two cells is 1,048,538 B. Spread ends on a 607,304 B
image with 1,048,524 B still charged. The reader opens the same 920
or 800 objects and fully checks the same bytes in both modes.

**The reliable effect of retaining capacity is allocation reduction.**
The real 1k, 1 MiB median elapsed time regressed in both replays compared
with exact length. The 003 exact samples were 140, 143 and 228 ms,
capacity 184, 301 and 163 ms. Real 8 also regressed on that layout in 003.
The same final reader on real 8 still took 25.30 ms with small segments
versus 224.28 ms with the original geometry. A single-image control
cannot reuse storage at all, yet its elapsed time varied by almost 2×
in 003. Random exact had a 4,811 ms outlier. Spread capacity had one
at 3,020 ms. Keep all samples. These short runs cannot establish tail
latency or a general CPU speedup. Profile the real dense workload under
controlled CPU and device conditions before making a broader choice.

## Checks and boundaries

* All 96 measured calls in 001 and 42 in each replay had the expected
  lookup witnesses, exact opens and bytes, including every miss and every
  reported physical field. A separate parent reader also consumed the
  new real 1 MiB layout. Peak C# worker RSS was 183.44 MiB or lower
  including staging, within the 1 GiB limit. Active images in the timed
  views fit 64 MiB. Cumulative allocations and active capacity differ.
* Python checked all fields of 1,068,000 physical locations in the
  real 1 MiB and two 16 KiB refinements. The original catalogs were
  independently verified against the retained pack sets in the scale study.
  A separate Python pass reconstructed all eight synthetic child catalog
  pins from the original authenticated bytes, including the 100M catalog
  `da04e81550d167fca583853c19f9420477771c1f926d57bec250d60c0c8a74cb`.
  Complete 100M structural admission passed without changing a head.
  Synthetic data demonstrates index behavior only.
* The offline checks below need the checkout and Python 3.14. The
  separate source-image reconstruction and live reruns are in the
  [protocol](../../../tools/repository-pack-lab/V1-FIRST-READ.md).
  The offline check recomputes geometry and query witnesses and verifies
  small directory pins. Reproducing synthetic pins from scratch needs
  the original scale files.

```sh
lab=tools/repository-pack-lab
base=docs/research/results/data/REPO-INDEX-002-20261231
python3.14 -B "$lab/v1_first.py" "$base-001" --audit
python3.14 -B "$lab/v1_first_fit.py" "$base-002" --audit
python3.14 -B "$lab/v1_first_fit.py" "$base-003" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_first*.py'
```

The next discriminating experiment is a directory inside a larger
immutable object with independently verifiable pieces. Compare equal
query and trust boundaries, wire overhead, pack-table sharing, real
cold-cache devices and remote request costs against this comparator
before considering a new persisted format.
