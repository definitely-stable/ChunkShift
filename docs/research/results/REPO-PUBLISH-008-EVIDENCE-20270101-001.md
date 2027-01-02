# REPO-PUBLISH-008 · Limit the first physical sort allocation

**REPO-PUBLISH-008/EVIDENCE-20270101-001** · Refs #11 and #145 · 2027-01-01.

The measured change removes about **46.8 MB of managed allocation per
admission** at the [2,097,153-address boundary](REPO-PUBLISH-007-EVIDENCE-20270101-001.md).
Peak process RSS remained near 95 MiB in that case. No latency gain or
general reduction in RSS follows from these observations.

[Measurements and protocol](data/REPO-PUBLISH-008-20270101-001/results.json) ·
[Paired comparisons](data/REPO-PUBLISH-008-20270101-001/compare.py) ·
[Opposite launch order](data/REPO-PUBLISH-008-20270101-001/reverse.py) ·
[Same-process diagnostic](data/REPO-PUBLISH-008-20270101-001/PairedProbe.cs)

## Preserved fixture and allocation effect

A is the original repository library. B is the bounded sorter. The assembly
labels apply only to this comparison. Both read direct A and Fixed24.
The two processes in each pair use the same probe binary and the original
G1 namespace. All 2,097,153 rows, 130,039,926 authenticated and parsed GIX
bytes and 8,388,612 decoded bytes are covered with zero inherited locations.

The default 16 MiB map reserves 2,047,153 of the 2,097,153 slots.
The first overflow therefore needs space for at most 50,000 rows, even
though the configured SortRows ceiling is 500,000. The 450,000 unused
slots cost 104 bytes each on this runtime. Neither boundary case spills.
The separate 12 MiB spill control still reports two runs and 50,598,344
temporary bytes. All three checks reject the previously sealed duplicate
ordinal in the unselected catalog. Python replay matches the original
root and all ordinal positions.

## Fresh-process results

The table shows two observations per assembly per block, summarized
within each block. Timings are milliseconds, allocations are bytes and
RSS is MiB. Orders are listed explicitly. No runs were pooled or removed.

| Map | Order | Allocated A → B | RSS A → B | CPU A → B | Elapsed A → B |
| --- | --- | ---: | ---: | ---: | ---: |
| 16 MiB | ABBA | 103,809,112 → 57,012,216 | 95.03 → 94.97 | 4,711 → 4,490 | 6,350 → 7,496 |
| 16 MiB + 8 B | BAAB | 51,805,272 → 51,802,208 | 90.25 → 90.25 | 3,201 → 3,455 | 5,454 → 4,707 |
| 12 MiB | ABBA | 99,812,140 → 99,809,064 | 136.73 → 136.70 | 7,710 → 5,994 | 11,288 → 8,118 |
| 16 MiB | BAAB | 103,812,196 → 57,009,108 | 95.04 → 95.04 | 3,691 → 2,874 | 5,029 → 4,752 |
| 16 MiB + 8 B | ABBA | 51,805,296 → 51,802,184 | 90.28 → 90.24 | 2,967 → 4,601 | 3,880 → 6,356 |

All four default-budget pairs saved 45.1% of measured allocations.
The old 500,000-row array was only partly touched, which helps explain
the small RSS difference. The post-run consistency check allows 128 KiB
for unrelated runtime allocation noise when comparing these measurements
to the structural byte delta. The largest observed difference from that
delta was below 7 KiB.

CPU and elapsed time varied on the shared host. Default elapsed time
rose 18.0% in the initial block and fell 5.5% in the reverse block.
The exact-fit control never invokes the overflow branch, yet its CPU rose
in four fresh-process pairs. In the reverse block, unchanged GIX hashing
and structural checks took 2.85 and 2.09 times as long respectively.
Those nested elapsed times include scheduling effects.

## Investigation of the exact-fit control

The two fresh-process blocks raised a timing concern on the path that
never sorts. A separate diagnostic loaded both exact worker assemblies in
one process with independent AssemblyLoadContexts. It warmed A and B once,
then executed ABBABAAB, forcing collection before each call outside timing.
Both warmups and every measured observation are retained.

The four paired CPU ratios B/A were **0.596, 0.540, 2.420 and 0.908**.
Median CPU fell 29.4%, while mean CPU rose 5.7%. The slowest B call took
10,325 ms of CPU and 14,958 ms elapsed. All results include this outlier.
The four-pair regression from the fresh-process control did not repeat
consistently. Noisy timings leave both a speedup and a latency regression
unproven. Retest on a quiet host before making any performance promise.

On this .NET 10 x64 JIT, the visitor's new bound and excess-row guard occur
in the overflow branch. The recorded callback groups IG01–20, IG34 and
IG37, covering checks through Coverage.Defer and the common tail, have
the same 257 instruction mnemonics in both assemblies. Operand offsets
and relocation addresses differ. The overflow body IG26–33 changes from
58 to 68 mnemonics. The evidence records the two mnemonic fingerprints
and disassembly digest. This verifies branch placement on one runtime.
It does not establish a timing bound.

## Decision and validation

**ADOPT for bounded allocation.** The expected structural saving appears
in all four relevant pairs. The exact-fit and spill controls show no
material allocation change. Numerical timings remain exploratory.
The preflight and follow-up rules are in the data file. This decision
does not extend to throughput, peak RSS guarantees or a larger fixture.

The targeted AdmissionMapTests, AppendAdmissionTests and IndexRecoveryTests
passed 78/78 on net10.0 and 78/78 on net11.0, both Release. The new
allocation assertion fails against the original repository assembly.
Other new cases cover a partially accepted prefix, a smaller pack that
fits after overflow, too few catalog slots, duplicate ranges that would
force extra spills, exact run and temporary budgets, and cancellation.

## Why the bound is safe

Coverage processes each retained pack under a single descriptor. At a
pack's first ordinal inversion, the map either reserves the entire pack
or cannot fit that pack. The free capacity only falls. A pack already
assigned to the physical sorter can never join the map later. A different,
smaller pack can still reserve its own range.

Let L be the catalog location count and R the total number of reserved
ordinals. For valid coverage, the complete pending set is a subset of the
L − R unreserved slots. R includes any prefix of a mapped pack accepted
before its first inversion. Subtracting earlier visits as well would count
some frames twice. R can grow, so its value when the first row is deferred
gives a safe upper bound for the rest of the operation. LocationSort
clamps that long input to the configured SortRows limit before allocation.

An untrusted count does not prove coverage. Admission checks cumulative
descriptor counts against L before reserving a pack. Excess deferred
rows now fail before a falsely small bound can turn an impossible extent
set into extra spill I/O. Final count, per-pack ordinal, offset, decoded
budget, membership and digest checks all remain in place. The extent map,
wire formats, direct A, Fixed24 and spill stride remain unchanged.

## Reproduction

Use the [previous fixture](REPO-PUBLISH-007-EVIDENCE-20270101-001.md)
in a clean baseline checkout (`ad0d79a`) and build the candidate library at
`b39a69f` or its documentation-only successor separately.
These commands assume two worktrees and a fresh path inside an isolated
parent. They use the same Linux x64, SDK 11.0.101, runtime 10.0.16 and
Python 3.14 environment as the preceding calibration. A full replay
requires CPU 4, local directory barriers and private scratch in /dev/shm.

```sh
data=docs/research/results/data
(cd "$baseline" && bash "$data/REPO-PUBLISH-007-20270101-001/run.sh" "$private/g1")
dotnet build src/ChunkShift.Repository -c Release -f net10.0 -m:1 --disable-build-servers
lib=src/ChunkShift.Repository/bin/Release/net10.0/ChunkShift.Repository.dll
study="$data/REPO-PUBLISH-008-20270101-001"
python3.14 -B "$study/compare.py" "$private/g1" "$lib" "$private/comparison"
python3.14 -B "$study/compare.py" "$study/results.json"
```

The final command checks the retained records without creating a fixture.
Execution uses a fresh process for each timed admission, one logical CPU,
disabled tiering, a 768 MiB managed heap limit and a 180 CPU-second guard
per process. Current and peak RSS apply to each whole process. Independent
replay, spill accounting and negative controls are outside the timed calls.

To reproduce the separate diagnostics before checking all retained rows,
run the following after compare.py. The warm probe loads both copies of
the original worker in isolated assembly contexts. Its first two calls
are warmups and remain part of the evidence. The same-process block
cannot measure isolated peak RSS.

```sh
python3.14 -B "$study/reverse.py" "$private/g1" "$private/comparison"
bash "$study/diagnose.sh" "$private/g1" "$private/comparison"
python3.14 -B "$study/verify.py" "$private/comparison"
python3.14 -B "$study/verify.py" "$study/results.json"
```
