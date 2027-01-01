# Mixed read and complete file restoration

**REPO-VERIFY-002/EVIDENCE-20270101-002** · 2027-01-01 · ADOPT bounded restore windows, opt-in

Refs #139, #11, #13, #144, #145 and #148 · [PR #646](https://github.com/definitely-stable/ChunkShift/pull/646) ·
[earlier point evidence](REPO-VERIFY-002-EVIDENCE-20270101-001.md) ·
[range experiments](REPO-REMOTE-002-EVIDENCE-20270101-001.md).

## Hypothesis and frozen screen

Grouping repeated exact locations within a bounded window can avoid
one-use witness copies and amortize direct lookups and adjacent I/O.
The [protocol](../../../tools/repository-verification-lab/RESTORE.md) required identical bytes, successful
budget and independent accounting checks and at least 10% lower mixed
median paired **reader time and allocation** against the previous FIFO
in every format, suite, runtime and reader count. A witness benefit
over the same window without admission needs at least 10% lower paired
time and CPU in that cell. Automatic point protection must meet both time
and CPU thresholds across mixed cells and reduce admissions. The earlier
sequential gate still applies.

## Exact candidates and data

[Window manifest](data/REPO-VERIFY-002-20270101-002/window/manifest.json) ·
[Zstd allocation follow-up](data/REPO-VERIFY-002-20270101-002/reuse/manifest.json) ·
[corpus selection](../../../tools/repository-verification-lab/RESTORE-CORPUS.md). Both sets are clean Release
JIT runs on Linux x64, AMD EPYC 9V74, four logical processors, 32 GiB
cgroup, SDK 11.0.101 and Python 3.14.10. Tiered compilation was disabled.
Retained every measured sample, including losses. Warmups and setup
pilots do not enter the results. The manifests bind tool versions, Git
trees, pinned dependencies, integration fingerprints, commands,
timestamps, compressed TSV and uncompressed hashes. The lab alone imports
the earlier reader with its namespace changed. No catalog source is merged.

* Window comparison `57c5dba9b0bdd83a0b77fd2df49e4dda381d7e4f`
* Equal-length stored-array reuse `53e18be803be5c998724b2b6b47efd346f2bbaca`
* Prior FIFO F `868dd108d8694c3646c4b7da20fcde4bc72fbbcf`
* Catalog, Fixed24 and direct A `b86e4db1c94929af7c6c977b1b57a65621d11623`

| RunId within REPO-VERIFY-002 | Runtime | Dataset |
|---|---|---|
| [RUN-20270101-013-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net10.0/raw.tsv.gz) | .NET 10.0.16 X64 | raw |
| [RUN-20270101-014-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net11.0/raw.tsv.gz) | .NET 11.0.1 X64 | raw |
| [RUN-20270101-015-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net10.0/zstd.tsv.gz) | .NET 10.0.16 X64 | zstd |
| [RUN-20270101-016-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net11.0/zstd.tsv.gz) | .NET 11.0.1 X64 | zstd |
| [RUN-20270101-017-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net10.0/managed-p0.tsv.gz) | .NET 10.0.16 X64 | managed-p0 |
| [RUN-20270101-018-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net11.0/managed-p0.tsv.gz) | .NET 11.0.1 X64 | managed-p0 |
| [RUN-20270101-019-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net10.0/managed.tsv.gz) | .NET 10.0.16 X64 | managed |
| [RUN-20270101-020-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net11.0/managed.tsv.gz) | .NET 11.0.1 X64 | managed |
| [RUN-20270101-021-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net10.0/source.tsv.gz) | .NET 10.0.16 X64 | source |
| [RUN-20270101-022-57c5dba-linux-x64](data/REPO-VERIFY-002-20270101-002/window/net11.0/source.tsv.gz) | .NET 11.0.1 X64 | source |
| [RUN-20270101-023-53e18be-linux-x64](data/REPO-VERIFY-002-20270101-002/reuse/net10.0/zstd.tsv.gz) | .NET 10.0.16 X64 | zstd |
| [RUN-20270101-024-53e18be-linux-x64](data/REPO-VERIFY-002-20270101-002/reuse/net11.0/zstd.tsv.gz) | .NET 11.0.1 X64 | zstd |

Each dataset and target used a fresh process, one warmup per path and
six balanced orders. Each path gets fresh handles and a full verified
open. The reader timing includes lookup, I/O, verification, output
assembly and byte comparison. File totals also include writing and closing
all files. Reopening files and checking lengths and SHA-256 follow timing.
No device-cold or fsync claim. Allocation covers the reader phase. RSS
also includes the fixture and caller windows. The full analyzer reports
per-cell min, p50, p95, CPU, RSS, allocations and paired ratios. At six
samples nearest-rank p95 is the max. Ratios below one favor the numerator.
For aggregate rows the value is the median of cell-level paired medians,
followed by their min–max range. This differs from a ratio of absolute
medians. Paired values within 5% of parity are inconclusive.

| Path | Reader and admission |
|---|---|
| B | Existing verified point reader |
| F | Previous point reader with FIFO admission |
| Z | Current point reader without witnesses |
| P | Current point reader with bounded protection of a repeatedly hit FIFO head |
| D | Current window and physical ordering without witnesses |
| W | Same window with repeat-aware admission |

F, P and W have at most 16 entries and 2 MiB of private witness payload
per reader. W/F includes all execution changes, including caller buffers,
physical ordering, fresh positional reads, decode workspace reuse and
batched lookup. W/D isolates window admission. P/Z isolates point reuse
including the optional protection policy. All paths require fresh bytes.

## Mixed requests

64 distinct 64 KiB frames, first sweep and 384 hot requests per reader
followed by 128 mixed requests per reader. SHA denotes SHA-256, B3 denotes
BLAKE3. All 16 W/F cells passed the mixed time and allocation gate. W/B
was also faster in every cell. Four W/D cells were slower on time and only
11 met the paired 10% time and CPU screen. Do not equate the window gain
with the cost of the cache alone.

| .NET · format · hash · readers | F p50 ms | W min / p50 / p95 ms | W/F | W/B | W/D | W/D CPU | P/Z | P/Z CPU |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 · raw · B3 · 1 | 19.33 | 9.46 / 13.87 / 18.34 | 0.64× | 0.83× | 1.16× | 1.17× | 1.05× | 1.07× |
| 10 · raw · B3 · 4 | 27.20 | 16.99 / 23.00 / 37.94 | 0.79× | 0.79× | 0.97× | 1.10× | 0.67× | 0.71× |
| 10 · raw · SHA · 1 | 24.54 | 7.69 / 18.25 / 29.57 | 0.63× | 0.86× | 0.62× | 0.58× | 0.67× | 0.55× |
| 10 · raw · SHA · 4 | 32.77 | 16.56 / 24.83 / 63.52 | 0.72× | 0.79× | 1.06× | 0.81× | 1.14× | 1.24× |
| 10 · zstd · B3 · 1 | 18.76 | 6.89 / 8.45 / 27.68 | 0.47× | 0.59× | 0.81× | 0.75× | 0.98× | 0.83× |
| 10 · zstd · B3 · 4 | 23.40 | 9.70 / 16.39 / 42.04 | 0.64× | 0.52× | 0.75× | 0.69× | 0.96× | 0.99× |
| 10 · zstd · SHA · 1 | 26.03 | 8.65 / 12.32 / 36.28 | 0.41× | 0.53× | 0.63× | 0.62× | 1.20× | 1.19× |
| 10 · zstd · SHA · 4 | 44.25 | 9.38 / 22.77 / 102.24 | 0.61× | 0.76× | 1.46× | 1.11× | 1.02× | 1.00× |
| 11 · raw · B3 · 1 | 13.79 | 5.92 / 6.49 / 8.19 | 0.59× | 0.74× | 0.76× | 0.82× | 1.15× | 1.05× |
| 11 · raw · B3 · 4 | 29.65 | 11.30 / 14.07 / 19.28 | 0.48× | 0.89× | 0.70× | 0.73× | 0.57× | 0.72× |
| 11 · raw · SHA · 1 | 21.91 | 7.76 / 15.78 / 33.75 | 0.66× | 0.69× | 0.56× | 0.55× | 0.86× | 0.87× |
| 11 · raw · SHA · 4 | 69.44 | 21.21 / 28.11 / 56.36 | 0.54× | 0.46× | 0.61× | 0.51× | 0.92× | 0.81× |
| 11 · zstd · B3 · 1 | 25.23 | 5.99 / 8.79 / 17.02 | 0.36× | 0.66× | 0.63× | 0.60× | 1.27× | 1.20× |
| 11 · zstd · B3 · 4 | 39.01 | 11.57 / 17.21 / 51.16 | 0.48× | 0.59× | 1.09× | 1.00× | 1.01× | 0.88× |
| 11 · zstd · SHA · 1 | 21.58 | 6.56 / 8.58 / 27.04 | 0.39× | 0.52× | 0.56× | 0.57× | 1.26× | 1.26× |
| 11 · zstd · SHA · 4 | 44.51 | 9.43 / 17.19 / 50.46 | 0.36× | 0.33× | 0.73× | 0.62× | 0.93× | 0.86× |

| Phase | Pair | Reader time | CPU | Allocated | ≥10% lower time and CPU |
|---|---|---:|---:|---:|---:|
| open | W/F | 1.05 (0.68–1.65) | 1.05 (0.71–1.70) | 1.00 (0.94–1.01) | 7/28 |
| first | W/F | 0.61 (0.36–1.30) | 0.56 (0.32–1.16) | 0.05 (0.05–0.05) | 15/16 |
| hot | W/F | 0.53 (0.29–0.96) | 0.61 (0.33–0.94) | 0.06 (0.05–0.06) | 15/16 |
| mixed | W/F | 0.56 (0.36–0.79) | 0.55 (0.37–1.09) | 0.05 (0.03–0.07) | 15/16 |
| ordered | W/F | 0.49 (0.38–0.87) | 0.56 (0.45–0.85) | 0.10 (0.08–0.19) | 12/12 |
| selected | W/F | 0.53 (0.37–0.77) | 0.62 (0.42–0.82) | 0.20 (0.19–0.22) | 12/12 |
| first | W/B | 0.75 (0.53–1.22) | 0.73 (0.45–1.09) | 0.06 (0.06–0.06) | 11/16 |
| mixed | W/B | 0.68 (0.33–0.89) | 0.63 (0.40–0.93) | 0.05 (0.03–0.07) | 15/16 |
| ordered | W/B | 0.63 (0.31–0.99) | 0.69 (0.45–0.97) | 0.16 (0.16–0.31) | 8/12 |
| selected | W/B | 0.50 (0.42–0.84) | 0.58 (0.48–1.09) | 0.32 (0.29–0.32) | 11/12 |
| first | W/D | 1.05 (0.64–1.64) | 0.93 (0.65–1.33) | 1.00 (1.00–1.00) | 5/16 |
| hot | W/D | 0.45 (0.25–0.83) | 0.44 (0.32–0.74) | 3.39 (3.06–3.85) | 16/16 |
| mixed | W/D | 0.74 (0.56–1.46) | 0.71 (0.51–1.17) | 2.39 (1.01–4.01) | 11/16 |
| ordered | W/D | 0.83 (0.51–1.68) | 0.89 (0.66–1.47) | 2.80 (2.48–6.01) | 7/12 |
| selected | W/D | 0.71 (0.51–1.30) | 0.84 (0.56–1.13) | 5.05 (4.54–9.75) | 7/12 |
| mixed | P/F | 0.84 (0.56–1.12) | 0.86 (0.57–1.19) | 0.97 (0.95–1.00) | 9/16 |
| first | P/Z | 1.10 (0.79–1.55) | 1.12 (0.83–1.63) | 1.22 (1.20–1.25) | 3/16 |
| hot | P/Z | 0.57 (0.35–0.92) | 0.55 (0.40–0.81) | 1.00 (1.00–1.00) | 15/16 |
| mixed | P/Z | 1.00 (0.57–1.27) | 0.94 (0.55–1.26) | 1.00 (1.00–1.00) | 4/16 |
| ordered | P/Z | 1.16 (0.51–1.58) | 1.10 (0.63–1.55) | 1.78 (1.65–2.00) | 3/12 |
| selected | P/Z | 1.03 (0.75–1.74) | 1.08 (0.68–1.60) | 1.61 (1.47–1.70) | 1/12 |

Mixed hits per 128 requests rose from 24 (F) to 71 (W) or 27 (P).
For four readers, 109 of 512 became 286 or 127. W avoided 4.44 MiB or
17.88 MiB of logical hashing, issuing 79 or 320 raw reads and 78 or 314
compressed reads. The number of stored occurrences and their byte volume
stayed fixed. The previous FIFO admitted all 104 or 403 misses. Replay
of the point policy and the measured admitted bytes agree on 13 or 48
new P entries. W admitted 37 or 150. It still checks a fresh representation
even for the next equal ordinal. Compressed entries retained 1,311,088
bytes per reader at the end of mixed versus 1,048,576 raw.

## File restoration

The default scanner restarted at each file boundary. The 142 source
files span three revisions, 5,278,725 bytes and 79 unique Zstd frames
of 6,128–98,314 raw bytes. The SDK histories cover 28 real DLLs and
compressed package files, 4,686,035 bytes and 65 unique frames of
367–163,781 raw bytes. The same SDK files ran on P0 and Fixed24
(62 Zstd, three raw). After restoring the ordered set, select two
out of three files and repeat every fourth selection. These are replay
patterns over real files, with no production trace or filename metadata.

| Corpus | Order | Files | W hits / requests | Avoided MiB | W/F reader | W/F with writes | W/D reader | W/B with writes |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| source | ordered | 142 | 83/162 | 2.47 | 0.44 (0.41–0.55) | 0.58 (0.56–0.62) | 0.65 (0.51–0.74) | 0.65 (0.44–0.71) |
| managed | ordered | 28 | 13/78 | 0.47 | 0.63 (0.38–0.87) | 0.67 (0.47–0.96) | 0.89 (0.82–1.13) | 0.83 (0.62–0.95) |
| managed-p0 | ordered | 28 | 13/78 | 0.47 | 0.59 (0.47–0.70) | 0.73 (0.58–0.90) | 1.20 (0.82–1.68) | 0.97 (0.68–1.14) |
| source | selected | 119 | 69/138 | 2.11 | 0.54 (0.51–0.63) | 0.69 (0.65–0.79) | 0.71 (0.53–0.82) | 0.67 (0.51–0.82) |
| managed | selected | 24 | 35/68 | 1.95 | 0.45 (0.37–0.55) | 0.55 (0.44–0.64) | 0.66 (0.52–0.84) | 0.57 (0.54–0.59) |
| managed-p0 | selected | 24 | 35/68 | 1.95 | 0.52 (0.39–0.77) | 0.64 (0.50–0.88) | 1.00 (0.51–1.30) | 0.77 (0.50–1.13) |

Every W/F cell was faster both for the reader and with file writes.
W/F including writes was 0.60 for ordered files and 0.64 for selected
files across cells. Include the initial open with the ordered totals
and W/F becomes 0.71 (0.57–1.05), W/B becomes 0.83 (0.50–1.17).
The opening scan remains mandatory. Relative to D, W allocated additional
private copies. On the SDK P0 ordered replay W/D time reached 1.68.
The ordered, low-reuse case is a reason to retain a zero-budget option.

## Focused follow-up on stored-array reuse

The first set exposed up to 4.01× D allocation for Zstd mixed windows.
The follow-up reuses the already removed compressed array only on an
exact size match, separately from any decoded storage. The next admission
overwrites the complete array. This extends the earlier raw-array recycling
to window-owned compressed data. Repeated the six orders only for Zstd.
Require at least 20% lower median W allocation in every mixed cell versus
the first set and retain the original W/F gate. Hash, hit, read, admission
and retention counters had to match. Timings across builds are noisy.

| .NET · format · hash · readers | W KiB before | W KiB after | After / before | W min / p50 / p95 ms | W/F | W/D | W/D alloc | W/D CPU |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 · zstd · B3 · 1 | 793.3 | 199.2 | 0.25× | 6.58 / 11.91 / 24.21 | 0.59× | 0.61× | 0.99× | 0.57× |
| 10 · zstd · B3 · 4 | 3191.1 | 784.1 | 0.25× | 10.67 / 29.08 / 59.57 | 0.36× | 0.95× | 0.98× | 0.94× |
| 10 · zstd · SHA · 1 | 797.6 | 201.3 | 0.25× | 8.31 / 17.54 / 67.99 | 0.72× | 0.79× | 0.96× | 0.79× |
| 10 · zstd · SHA · 4 | 3207.2 | 799.9 | 0.25× | 13.00 / 19.43 / 32.06 | 0.61× | 0.59× | 0.96× | 0.52× |
| 11 · zstd · B3 · 1 | 791.5 | 198.0 | 0.25× | 5.90 / 8.54 / 18.57 | 0.42× | 0.62× | 0.98× | 0.57× |
| 11 · zstd · B3 · 4 | 3190.8 | 784.0 | 0.25× | 6.28 / 11.31 / 23.44 | 0.35× | 0.76× | 0.98× | 0.61× |
| 11 · zstd · SHA · 1 | 795.8 | 199.6 | 0.25× | 8.35 / 15.30 / 16.96 | 0.58× | 0.72× | 0.96× | 0.82× |
| 11 · zstd · SHA · 4 | 3206.1 | 798.4 | 0.25× | 18.80 / 27.43 / 40.08 | 0.56× | 0.80× | 0.96× | 0.84× |

**ADOPT** equal-length stored-array reuse on the opt-in window path.
Mixed W allocations fell by 74.8–75.4% in all eight Zstd cells. W/F
time ratios were 0.35–0.72, W/B 0.35–0.82. Against D, W allocated
0.96–0.99× and took 0.59–0.95× reader time. Seven of the eight cells
also met the 10% time and CPU screen against D. No logical, read,
retention or verification counters changed. The follow-up measures
the uniform compressed case only. Variable-size evidence above is for
the first revision. Exact-length recycling is less likely on those files.

## Correctness, interpretation and limitations

* Every restored byte matched. Independently replayed the seeded and
  variable-size trace files and all 4,752 measured local phase rows on
  both runtimes. Verified the retained file hashes and rejected changed
  counters and traces. No evidence of an integrity failure or a budget
  violation. The independent replay checks accounting. The C# processes
  themselves checked output bytes and whole restored file hashes.
* **ADOPT** opt-in physical windows for mixed restores. Keep point calls
  available for single reads and large frames. **DEFER** automatic point
  protection (only 4/16 P/Z mixed cells met both thresholds), one-pass
  defaults and enabling witness admission for every window. A zero-budget
  window can be the better choice for low reuse. **REJECT** inferring
  current physical integrity from an ordinal, digest name or past hit.
* The timing sample is short and the workers share a four-CPU budget.
  Accesses use a warm filesystem, each request window stays within one
  pack and file data is materialized by the harness. Evidence covers
  bounded internal prototypes. It does not establish a general default,
  a provider result or approval to integrate the generation stack
  before [#645](https://github.com/definitely-stable/ChunkShift/pull/645) lands.

Reproduce the audit from the repository root with Python 3.14.

```sh
data=docs/research/results/data
local="$data/REPO-VERIFY-002-20270101-002"
python3.14 -B tools/repository-verification-lab/analyze_restore.py \
  "$local/window" "$data/REPO-REMOTE-002-20270101-001" --followup "$local/reuse"
```
