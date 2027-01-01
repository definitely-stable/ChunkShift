# REPO-PUBLISH-007 · Physical coverage at the admission map boundary

**REPO-PUBLISH-007/EVIDENCE-20270101-001** · Refs #11 and #145 · 2027-01-01.

**Keep the current policy.** Missing one 8-byte extent in a 16 MiB map
caused one pack to use the physical sorter. It increased managed allocation
by **52,006,912 bytes** in both primary pairs. Peak RSS increased by about
4.8 MiB. No temporary file was needed at that boundary. Actual spill
began in the separate 12 MiB control. Timing at the boundary varied too
much to infer a reliable CPU penalty.

[Raw data and pins](data/REPO-PUBLISH-007-20270101-001/results.json) ·
[Probe](data/REPO-PUBLISH-007-20270101-001/AdmissionProbe.cs) ·
[Independent Python coverage](data/REPO-PUBLISH-007-20270101-001/coverage.py) ·
[Reproduction](data/REPO-PUBLISH-007-20270101-001/run.sh)

## Physical observations

One real G1 at `9b28f18` holds 2,097,153 distinct four-byte UInt32LE objects
in 42 SHA-256 Raw Fixed24 packs (134,224,848 bytes). Five direct A segments
occupy 130,039,926 bytes. Their PackTables repeat 210 descriptors (15,960
bytes). Every pass reads the same pinned root, catalog and segment bytes.

| Map budget | Packs outside map | Rows sorted | Sort runs | Peak temporary bytes |
| --- | ---: | ---: | ---: | ---: |
| 16 MiB + 8 B | 0 | 0 | 0 | 0 |
| 16 MiB default | 1 | 49,999 | 0 | 0 |
| 12 MiB | 11 | 549,982 | 2 | 50,598,344 |

The map reserves a pack's full ordinal range at its first inversion.
The default budget leaves 49,999 unused slots, one short of the last
50,000-frame pack. Ordinal zero can be accepted immediately. The other
49,999 rows fit in the 500,000-row buffer. With 12 MiB, 549,982 rows
exceed that buffer. All spill files were removed. The initial G1 build
separately used 192,938,076 bytes in five logical sort runs.

| Primary series | Process CPU ms | Wall ms | Peak RSS MiB | Managed allocation B |
| --- | ---: | ---: | ---: | ---: |
| Exact fit | 3,796 / 2,415 | 5,646 / 2,788 | 90.26 / 90.20 | 51,802,200 / 51,802,200 |
| Default | 2,584 / 2,568 | 3,550 / 2,886 | 95.01 / 95.05 | 103,809,112 / 103,809,112 |
| Spill | 7,057 / 6,520 | 9,151 / 8,345 | 136.80 / 136.71 | 99,809,224 / 99,809,200 |

Order was fit, default, spill, spill, default, fit with one fresh process
per observation. The two fit CPU readings differed by 57%. A separate
default, fit, fit, default check returned 4,599, 3,144, 2,879 and 3,181 ms
of CPU. Both series are retained separately. The spill control used
roughly 2.5–2.7 times the matching default CPU. Its deliberately reduced
map isolates spill behavior on this corpus. These short checks do not
establish latency at 10M or 100M.

## Checks and boundaries

Each timed call executes `RepositoryReadView.ValidateIndex` with no parent.
It covers all 2,097,153 addresses and 8,388,612 decoded bytes, zero
inherited locations and 130,039,926 bytes both read and parsed. Opening G1,
initial pack verification, final dependency checks and publication are
outside these timings. Separate `IndexStore.Validate` calls retain root
membership checks and expose actual temporary file counters. Python
reopens G1 from its named ref, checks pins and physical pack digests,
and compares all Fixed24 extents, checksums and payload SHA-256 preimages
with the direct columns. Per-ordinal stream positions independently predict
the sorted population. The run counts and bytes match in all three lanes.

A separate unselected catalog replaces ordinal 14,583 in the final segment
with ordinal 15,655 from the first segment of the same pack. Each segment
passes local validation after resealing. Counts and membership still match.
All three full coverage checks reject the cross-range duplicate and omission.
No active generation is modified.

A potential follow-up is to size the sort buffer at its first allocation
from the number of locations still outside irrevocably reserved maps.
For this fixture the valid upper bound is 50,000 rows. Verify malformed
inputs, mixed physical orders, memory and spill budgets separately before
changing implementation. This experiment leaves production untouched.

## Reproduction and limits

Use Linux x64, SDK 11.0.101, runtime 10.0.16 and CPython 3.14. The driver
pins logical CPU 4 on the recorded shared EPYC host, disables tiering and
allows one .NET processor, 768 MiB of managed heap, 1 GiB RSS for review,
and up to 180 CPU seconds per worker. Reserve a private local parent with
at least 1 GB free plus separate scratch in /dev/shm. Supply an absent
path. To check retained results without generating data, use the first
two commands inside the data directory. Run the final command only from
the repository root to create a fresh fixture.

```sh
sha256sum -c SHA256SUMS
python3.14 -B check.py results.json
bash docs/research/results/data/REPO-PUBLISH-007-20270101-001/run.sh "$private/new-run"
```

The worker prepares 2,099,201 distinct inputs. Two reserved additions
remain outside G1. Only the initial publication ran. Fresh namespace
identifiers vary. This study covers local admission and a single root.
It makes no claim about later generations, full restoration or publication
throughput.
