# REPO-INDEX-002/EVIDENCE-20261231-008 · HTTP cost of changing and reading index metadata

Refs [#145](https://github.com/definitely-stable/ChunkShift/issues/145) and
[PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).
ExperimentId `REPO-INDEX-002`.

**Keep A as default.** E2 reduced serial HTTP time for whole snapshots.
For a small update its single PUT sent 3.82 times as many bytes as A
and split the four pairs evenly. The cold GET pass still favored E2.

## Scope

* `REPO-INDEX-002/RUN-20261231-010-6a7f7b6-linux-x64` at clean commit `6a7f7b6745dba44f5025ba3b5746ebbdb10c499f`.
* [Raw samples, grants and source fingerprints](data/REPO-INDEX-002-20261231-010/results.json).
  SHA-256 `5f30d9197474950365d06c2a5ebf78e20412bd76818ce7844cb72fbc99d48ea3`.
  Definition `c89ba949aee3fee158fedbdf49ed39c8eb650801b622f8f5c40fd6ed96cda77e`.
* [Transfer protocol](../../../tools/repository-pack-lab/V1-REPLICATION.md).
  The [paired lifecycle run](REPO-INDEX-002-EVIDENCE-20261231-007.md)
  pins the SHA-256 mixed profile and the exact objects in every stage.
  These transfers consume those outputs after the local work is complete.
  Each repetition has its own files. The [BatchLocate screen](REPO-INDEX-002-EVIDENCE-20261231-006.md)
  uses different inputs, parallelism and timing boundaries.

Linux x64, AMD EPYC 9V74, four-CPU quota. Python 3.14.10, HTTP/1.1 over
IPv4 loopback, 12.20 s including setup and verification. Each timed pass
opens one TCP connection and reuses it across sequential requests. Add
8 ms per response, cap body grants at 100 MiB/s. Rotate stage order and
alternate the layout that starts each pair. The server writes to buffered
files. Pages may be warm. The PUT receiver checks sizes and SHA-256 of
the entire body, then acknowledges creation. The separate GET origin
uses the object name as validator. The two origins do not exchange ETags.
ETags alone cannot verify the result. Compare all bytes after retrieval.

## Results

Four elapsed times in ms by paired round. The PUT pass sends only new
immutable metadata. The independent, empty-client GET pass reads the
complete final snapshot. Neither timer includes building local files,
fetching input packs, remote ref swaps or a durability barrier.

| Stage | Pass | Layout | Requests | Body B | Four samples in ms | Median ms | E2 wins |
|---|---|---|---:|---:|---|---:|---:|
| build | PUT | A | 9 | 3,868,384 | 225.24, 324.32, 149.75, 143.98 | 187.49 | — |
| build | PUT | E2 | 1 | 3,868,448 | 158.00, 63.47, 79.10, 68.61 | 73.85 | 4/4 |
| build | GET | A | 9 | 3,868,384 | 231.38, 233.68, 152.26, 145.41 | 191.82 | — |
| build | GET | E2 | 1 | 3,868,448 | 124.39, 77.68, 83.02, 78.52 | 80.77 | 4/4 |
| recover | PUT | A | 9 | 3,868,384 | 211.06, 249.44, 157.26, 155.55 | 184.16 | — |
| recover | PUT | E2 | 1 | 3,868,448 | 86.79, 84.15, 59.30, 68.19 | 76.17 | 4/4 |
| recover | GET | A | 9 | 3,868,384 | 200.09, 221.32, 152.49, 140.37 | 176.29 | — |
| recover | GET | E2 | 1 | 3,868,448 | 108.13, 105.83, 65.97, 151.03 | 106.98 | 3/4 |
| compact | PUT | A | 9 | 3,868,384 | 156.85, 191.82, 152.70, 143.74 | 154.77 | — |
| compact | PUT | E2 | 1 | 3,868,448 | 107.75, 93.70, 128.29, 59.85 | 100.72 | 4/4 |
| compact | GET | A | 9 | 3,868,384 | 206.07, 183.78, 219.07, 136.46 | 194.93 | — |
| compact | GET | E2 | 1 | 3,868,448 | 114.96, 81.69, 84.91, 71.74 | 83.30 | 4/4 |
| localized | PUT | A | 3 | 525,286 | 47.64, 43.29, 41.09, 38.15 | 42.19 | — |
| localized | PUT | E2 | 1 | 2,004,918 | 47.15, 43.46, 44.68, 36.97 | 44.07 | 2/4 |
| localized | GET | A | 6 | 2,004,854 | 103.52, 103.71, 96.25, 104.01 | 103.62 | — |
| localized | GET | E2 | 1 | 2,004,918 | 62.66, 54.78, 66.94, 55.35 | 59.00 | 4/4 |

* For build, recovery and broad compaction A sends eight images and
  one catalog. E2 sends a single object with an additional 64-byte header.
  Fewer sequential delays favor E2. Identical lengths across those three
  stages isolate variability across passes. Their different timings are
  insufficient to rank the corresponding local algorithms.
* A localized update on A can reuse three immutable sections. The two
  replacements plus catalog cost 525,286 B. E2 sends all 2,004,918 B.
  At this cap the extra 1,479,632 B require at least 14.11 ms of body
  grants. Two fewer requests save 16 ms of configured delay. The small
  difference between these terms leaves little margin for other costs.
  On a cold read A needs all six objects including the retained children.
* The 32 pairs of transfer passes produced 136 successful PUTs of
  102,962,800 B, 32 rejected duplicate creations outside timing and
  148 successful GETs of 108,881,072 B. Replay covers all 3,324 grants.
  No sample was excluded. This short serial test cannot establish
  concurrent upload performance, provider billing, WAN latencies,
  remote commit semantics or the best placement of a directory.

## Decision and replay

ADOPT split A as the continuing private baseline. DEFER general E2
storage. The [predeclared lifecycle rule](../../../tools/repository-pack-lab/V1-LIFECYCLE.md)
requires matching topology and at most twice the new immutable bytes
for a small change. A reduction in serial transfer time cannot satisfy
either missing condition. For read-mostly delivery, keep E2 optional.


```sh
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_replication.py" docs/research/results/data/REPO-INDEX-002-20261231-010 --audit
python3.14 -B -m unittest discover -s "$lab" -p test_v1_replication.py
```
