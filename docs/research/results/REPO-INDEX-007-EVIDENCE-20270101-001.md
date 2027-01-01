# REPO-INDEX-007 · Streaming a billion synthetic direct locations

**REPO-INDEX-007/EVIDENCE-20270101-001** · Refs #145, #146 · **ADOPT** this bounded-disk correctness check. **DEFER** production capacity or latency claims.

Can the direct A reader open a single catalog of one billion distinct synthetic keys, authenticate each segment exactly once and answer distributed queries without retaining the whole index? This extends the [earlier direct-index study](REPO-INDEX-006-EVIDENCE-20261231-001.md). Its local placement model and key, frame and pack formulas are unchanged. No alternate copies, pack payloads or changes to Fixed24. The 250,000-packs-per-segment case remains a projection.

The [retained catalog](data/REPO-INDEX-007-20270101-001/catalog.gic) supports offline checks of every descriptor and the earlier catalog prefixes.

## Protocol

Before measurement require one fully parsed and authenticated image per segment, at most 64 MiB retained image capacity and at most 1 GiB worker peak RSS. Require exact positions, complete physical descriptors, independent catalog and ordered output checks, plus independent reconstruction of every column in the three retained files. Reject an incorrect answer or exceeded budget. The time guard terminates a worker after 445 seconds.

The first 500,000-row template comes from the production writer. Every subsequent segment reuses invariant columns and relocates **every** key and pack descriptor before sealing. Build a real GIC and reopen it by its external pin. During one sorted BatchLocate regenerate each remaining segment into a real temporary file. The production reader reads every byte and checks SHA-256 against the pin and footer, projection and structure. Retain the first, middle and last images, deleting others as the reader moves on. The catalog is deliberately incomplete on disk after execution and must never be published.

Per segment request its endpoints, the keys immediately either side of the first pack boundary and the midpoint. Also query misses immediately after the first, middle and last keys. The Python oracle checks all 2,000 projections, independently hashes every expected output including query position, and verifies all 1.5M retained rows. Recomputing shortened GIC pins from 2, 20 and 200 slots reproduces the earlier 1M, 10M and 100M synthetic catalogs exactly.

## Single observations

* Calibration `REPO-INDEX-007/RUN-20270101-001-f3b6a75-linux-x64`. Five million keys, 50 hits and 30 misses, 6.53 s, peak 183.35 MiB. Eleven additional negative controls rejected changed metrics, altered outputs, inconsistent pins, and a changed key under a recomputed sample digest.
* Full `REPO-INDEX-007/RUN-20270101-002-f3b6a75-linux-x64`. No exclusions. Both workers passed the gates.
* 2,000 slots, 250,000 distinct PackTable rows occupying 19,000,000 B. The GIC used 224,096 B and the GIX files cumulatively used 62,019,192,000 B. Total logical size **62,019,416,096 B**. All 62,019,192,000 segment bytes parsed. All 10,000 hits and 6,000 misses matched.
* Template, sealing and catalog creation 163.21 s elapsed / 87.97 s CPU / 115,180,872 B managed allocation. Replay including generation of temporary files and validation 143.01 s elapsed / 136.33 s CPU / 41,670,168 B managed allocation. Total 306.27 s. Worker peak 195.96 MiB, image 31,009,596 B.
* No cold-device, durable storage, standalone lookup latency, high fan-out, GC, admission, recovery, or billion-payload claim. Buffered file operations may use warm OS pages. Wall times include contention on a shared host. No latency distribution or performance decision follows from one observation.

## Reproduction

[Recorded data](data/REPO-INDEX-007-20270101-001/results.json) SHA-256 `e65763043432cfe6fa685f9fabeba5dfe6066656541565a14a84021a03340a8b`. Linux x64, AMD EPYC 9V74, .NET 10.0.16 Release JIT, SDK 11.0.101, Python 3.14.10. The source and binary fingerprints, host, command arguments, output commitments and run controls are in the data. Use a disposable extraction of commit `f3b6a75c7eff9591878c30f917a2424dc4c506ad`. Apply `dispatcherPatch` from the JSON and copy [V1Billion.cs](../../../tools/repository-pack-lab/V1Billion.cs) and [v1_billion.py](../../../tools/repository-pack-lab/v1_billion.py) into the same lab. No production source changed in the measured overlay. The initial local build needed a missing namespace import before any run.

```sh
lab=tools/repository-pack-lab
work=$(mktemp -d)
export DOTNET_PROCESSOR_COUNT=2
dotnet build "$lab" -c Release --artifacts-path "$work-build"
dll="$work-build/bin/ChunkShift.Repository.PackLab/release/ChunkShift.Repository.PackLab.dll"
for n in 10 2000
do
    DOTNET_TieredCompilation=0 timeout 445 dotnet "$dll" index-billion "$work/$n" "$n" >"$work/$n.json"
    python3.14 -B "$lab/v1_billion.py" "$work/$n.json" "$work/$n"
done
```
