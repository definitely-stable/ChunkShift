# REPO-INDEX-006/EVIDENCE-20261231-002 · Repeated windows

Refs #145. **ADOPT opt-in reuse for repeated, fitting windows in the
private candidate. DEFER production selection.** Keep direct A, one active
image per layer by default, full first-open verification and Fixed24.
The one-pass rebuild, admission and compaction paths have no need to
retain spare images.

## Runs and decision

We tested whether a read view can eliminate repeated segment loads without
exceeding 64 MiB of live images. The [predeclared protocol](../../../tools/repository-pack-lab/V1-SEGMENT-REUSE.md)
requires exact witnesses and open counts, a 1 GiB worker peak RSS limit,
and at least 2× lower median repeat time with zero repeated opens when
the images fit. It also requires no additional opens for the cyclic scan.

* Excluded **REPO-INDEX-006/RUN-20261231-002-65f517d-linux-x64**.
  [Raw record](data/REPO-INDEX-006-20261231-002/results.json).
  The Linux peak reading fell from 125,997,056 to 125,677,568 bytes and
  later from 125,997,056 to 125,681,664 bytes in the single-image cycle
  control. The original monotonicity check correctly rejects the record.
  It is retained as a negative audit test. No timing from it enters the decision.
* Included **REPO-INDEX-006/RUN-20261231-003-c79170c-linux-x64**, clean
  `c79170c7c165293915a65ddb23d98ced294d3c63`.
  [Raw record](data/REPO-INDEX-006-20261231-003/results.json),
  SHA-256 `905e97f68848bc74cbaa14b26418c000676348d364eb36dac0ba79ee1278fa83`.
  This revision adds independent exit RSS from Linux wait4 and uses the
  highest observed value over that and every raw RSS and peak sample.
  The revised spare policy skips insertion if eviction would discard
  a later range needed by the remaining sorted queries.
* Both runs used the pinned [100M synthetic and 1M real images](REPO-INDEX-006-EVIDENCE-20261231-001.md).
  Linux x64, AMD EPYC 9V74, four CPU quota, 32 GiB cgroup. Release JIT
  .NET 10.0.8, SDK 10.0.204, tiering off. Python 3.14.10 produced the
  queries and independently reconstructed the two physical Raw packs
  supplying the real hits. One fresh process per workload and policy.

## Measurements

Each of 48 calls resolved the same 1,000 sorted query positions for its
workload, with exactly 750 hits. The full answer witness includes misses,
keys, descriptors, ordinals and every direct physical field. All 48 matched
Python. Digesting output was outside timing. First calls include a cold
application view and JIT work. OS cache state was uncontrolled.

| Workload | Single first ms | Spare first ms | Single repeat median [min, max] ms | Spare repeat median [min, max] ms | Opens per repeat, single → spare |
|---|---:|---:|---:|---:|---:|
| Adjacent 100M ranges | 249.97 | 181.10 | 215.63 [141.36, 294.26] | 2.52 [1.39, 4.32] | 2 → 0 |
| Real 1M across four ranges | 470.80 | 383.37 | 217.91 [200.73, 257.77] | 3.53 [1.96, 4.25] | 4 → 0 |
| First and last of 200 | 245.13 | 148.64 | 106.90 [84.94, 152.00] | 2.16 [1.63, 3.94] | 2 → 0 |
| Three-range cycle | 253.02 | 256.31 | 173.34 [130.28, 354.19] | 144.70 [96.21, 329.21] | 3 → 2 |

The five-repeat medians exceed the 2× requirement in every fitting case.
The first calls have identical open counts across policies. The cyclic
control saves one full open per repeat. Timing ranges overlap there.
The comparison cannot isolate the effect of admission policy from the
extra cache space or establish production tail latency.

| Workload | Image bytes, single → spare | Median repeat allocated B, single → spare | Worker peak MiB, single → spare |
|---|---:|---:|---:|
| Adjacent | 31,009,596 → 62,019,192 | 62,022,344 → 176 | 123.76 → 94.18 |
| Real | 15,577,920 → 62,311,680 | 74,320,192 → 288 | 102.37 → 105.80 |
| First and last | 31,009,596 → 62,019,192 | 62,022,120 → 176 | 119.85 → 94.24 |
| Cycle | 31,009,596 → 62,019,192 | 93,032,880 → 62,022,232 | 123.79 → 212.58 |

The cyclic case increases measured process peak by about 89 MiB despite
fewer reads. Live image bytes do not cap garbage pending collection, sorting
scratch or process overhead. Use the option only with a known reuse window.
These hits cannot remove compulsory first reads across many ranges. Evaluate
smaller independently verifiable read units and their descriptor costs before
selecting a policy for sparse, dispersed queries. No change to pack bytes,
key identity, repository authority or publication semantics follows.

## Offline check

```sh
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_segment_reuse.py" docs/research/results/data/REPO-INDEX-006-20261231-003 --audit
python3.14 -B -m unittest discover -s "$lab" -p test_v1_segment_reuse.py
```
