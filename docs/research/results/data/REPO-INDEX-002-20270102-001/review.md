# Independent review of the 100M direct-A first-read captures

**Result.** Both widths clear the preregistered 2× test in both pair orders.
Keep the 1 MiB split as an option for this sparse, memory-backed workload.
The wider test paid for 721 extra GIX opens per call. This comparison alone
cannot justify changing a default or making a general restore-speed claim.

## Offline verification

Place `verify.py` and the two binary `catalogs/*.gic` files alongside the
unchanged acquisition `README.md`, `check.py` and all eleven `r1/*.json` files.
Run `python -I -S -B verify.py --self-test` with Python 3.10+ and its standard
library. An alternative is `python verify.py RESULTS --catalogs CATALOGS --self-test`.
No commands from the acquisition driver are imported or executed. The verifier
does not require Git, a .NET runtime, development sources, tmpfs or images.

The input seal hashes each of the 13 text files in relative POSIX name order.
Each term is the ASCII name, NUL and binary SHA-256 of its LF-normalized bytes.
The concatenation has SHA-256
`878437c5716ee736839552c11b89e6ef4a6d1f1871f0ecc24e4de801254d228a`.
The GICs have separately pinned content identities and embedded seals.
On the original Linux host I also recomputed all 41 source and five binary
digests from the measuring checkout. The portable check binds the recorded
digests without accessing those files. Linux tests passed in isolation and with
CRLF and spaces in the path. Native Windows and macOS execution remain untested.

The preflight and both captures report clean
`b0650bb0a6442ec3ee7d8c1135a4a720939c9ffc`. Their RunIds are
`REPO-INDEX-002/RUN-20270102-011-b0650bb-linux-x64` (preflight),
`REPO-INDEX-002/RUN-20270102-012-b0650bb-linux-x64` (64) and
`REPO-INDEX-002/RUN-20270102-013-b0650bb-linux-x64` (1,000).
Recorded windows span 23.68 s, 11.11 s and 36.16 s respectively.
Linux x64, SDK 11.0.101, .NET 10.0.16 Release JIT, CPython 3.14.10,
AMD EPYC 9V74, CPUs 3 and 4, tiering disabled. No new measurements were made.

## Geometry

Both catalogs contain stable L1, SHA-256, zero alternates and 100,000,000
synthetic keys with direct frame coordinates. The split catalog names the
original parent. It refines each 500,000-key block into 30 non-crossing maximal
parts. The checker derives pack occupancy from the first and last rank in each
part and verifies the 1 MiB limit including the next possible descriptor.

| Layout | GIXs | Pack rows | GIX bytes | GIC bytes | Total B/key | Largest image B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 200 | 25,000 | 6,201,919,200 | 22,496 | 62.01941696 | 31,009,596 |
| Split | 6,000 | 30,800 | 6,202,916,800 | 672,096 | 62.03588896 | 1,048,538 |

The split uses 1,647,200 additional bytes in total, including the 649,600 B
larger catalog. Both clear the 72 B/key storage budget. The maximum active
image fits in 64 MiB. The split 1,000-key call ended on a 1,048,524 B image
with 1,048,538 B of retained buffer capacity. Its final image size and retained
capacity are distinct counters.

## Hits, misses and physical answers

Draw unique 27-bit candidates using seed 145, discarding ranks at or above
100 million. Mark draw numbers 4, 8, 12, … absent before sorting by rank.
The 64 draws form a prefix of the 1,000 draws before sorting. The key sets
are related and the repeated calls within a width use the same keys.

For each query the witness hashes the full key and one presence byte. For hits
it also hashes a 76 B PackTable descriptor and 26 B frame address containing
the ordinal, offset, raw and stored sizes, CRC32C and encoding. Reconstructing
these fields from 4,000 frames per synthetic pack reproduced the key and
physical answer SHA-256 values across all eight workers. No payload reads or
real pack verification are implied by this synthetic address witness.

| Width | Layout | Hits / misses | Images with hits | Mixed subset | Miss-only images | Miss-only B | Total opens | GIX B |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | Original | 48 / 16 | 42 | 2 | 14 | 434,134,344 | 56 | 1,736,537,376 |
| 64 | Split | 48 / 16 | 48 | 0 | 16 | 16,776,426 | 64 | 66,664,540 |
| 1,000 | Original | 750 / 250 | 196 | 149 | 3 | 93,028,788 | 199 | 6,170,909,604 |
| 1,000 | Split | 750 / 250 | 710 | 36 | 210 | 219,749,324 | 920 | 958,467,632 |

All misses were inside catalog ranges, so these had to be opened even without
a matching key. Zero misses fell into gaps. Mixed images are counted once
among images with hits. Miss-only reads rise in the wide split case even
though aggregate bytes fall. Catalog reads are separate. Including GIC
bytes the original-to-split ratios are 25.789× and 6.434×.

## Pair checks and resources

Use the sum of catalog open and BatchLocate time. The barrier applies to each
pair independently using unrounded quantities, with image bytes excluding the
catalog per protocol. All four decisions pass. No medians or outlier removal.

| Width | Order | Original ms | Split ms | Original / split GIX B | Original / split ms |
| ---: | --- | ---: | ---: | ---: | ---: |
| 64 | Original first | 2,912.4515 | 133.6235 | 26.049× | 21.796× |
| 64 | Split first | 4,385.0384 | 100.7660 | 26.049× | 43.517× |
| 1,000 | Split first | 14,333.1162 | 2,747.7491 | 6.438× | 5.216× |
| 1,000 | Original first | 11,533.3478 | 2,324.1497 | 6.438× | 4.962× |

Peak observed RSS was 85,921,792 B original versus 58,564,608 B split,
including exit observations. All workers stayed below 1 GiB. Maximum sampled
managed memory was 31,730,600 B against a configured 768 MiB GC cap. The
worker lifetime maximum of managed bytes is unavailable. Combined timed
allocations per observation were 31,145,608 / 3,258,112 B at width 64 and
31,277,168 / 4,045,632 B at width 1,000 (original / split). No new major
faults were reported inside the timed observations. The first worker already
reported 15 at its initial sample. Minor faults occurred throughout.

## Scope and next decision

The original acquisition driver checked every GIX body against its pinned
length and SHA-256 and recorded aggregates. The portable verifier reproduces
the catalog seals, rank geometry, totals, coverage, address witnesses,
per-case order, worker budgets and acceptance rule. It cannot reconstruct or
authenticate the removed tmpfs copy of those 6,200 bodies. The captured heap
and affinity settings describe the launch. They cannot independently attest
host isolation, device I/O, tmpfs occupancy or memory headroom.

For storage-sensitive deployment, compare the cost of the extra opens and
larger catalog under the target medium. Include clustered, dense and
miss-heavy traces with independent seeds and realistic pack overlap. Measure
publication, compaction, full restore and remote transfer separately before
altering policy. This control uses generated metadata with no physical data
packs. The 100M results cannot establish 1B memory, throughput or end-to-end
restoration bounds.
