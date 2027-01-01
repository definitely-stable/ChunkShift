# REPO-PUBLISH-002 · Admission through 2.2M locations and small L0 rotation

| Field | Value |
|---|---|
| EvidenceId | `REPO-PUBLISH-002/EVIDENCE-20270101-001` |
| Status | EVIDENCE_READY |
| Owners | #11, #139 and #145, PR #645 |
| Date | 2027-01-01 |
| RunId | `REPO-PUBLISH-002/RUN-20270101-001-6a6ea35-linux-x64` |
| Definition SHA-256 | `811a8321230d39386422caf9bbaa2a8731aa50a9f8acf14495a7f4e50dddafa5` |
| Instrumented control DLL SHA-256 | `bc54112a0ebc145524f714d5ef9e8b7a45e536c8aa37969a6bc1bb97f2f65a4c` |
| Candidate DLL SHA-256 | `b8db03890fbba4bc8f6eab88132bffa668b75ab408a663a901b11586f12fe427` |
| [Raw record](data/REPO-PUBLISH-002-20270101-001/results.json) SHA-256 | `2063336d9b5eccd517fa6da23c87f6fc8aa597da6012198f285830564e4ecabc` |

## Hypothesis and frozen decision rule

Can full segment authentication coexist with faster first and repeat
appends, and can small L0 rotations preserve stable ranges across a series?
The [protocol](../../../tools/repository-pack-lab/V1-SERIES.md) requires
both large cases to improve on first and repeated writes in both orders.
For each mixed case require less aggregate time including final compaction,
at most 15% slowdown per order and zero stable bytes replaced during
appends when the control replaces some. Require correct pins, physical
coverage, integrity, recovery and at most 1 GiB peak RSS per append worker.

## Comparison

The control `86cdfc55cab22543765cf443119fd3c9970c0f9a` adds timing and
checkpoints to `64d253a`. Candidate `6a6ea356372e6040d97d5a88d81aaf4f0aa6af1b`
combines an 8-byte extent table for eligible packs, a faster sorted
walk, exact-parent structural reuse after full authentication and a
bounded fold of existing L0 rows. The comparison measures them together.
Both have a 16 MiB extent budget in the paired trials.

Linux x64 (Linux-6.18.64-x86_64-with-glibc2.41), AMD EPYC 9V74 80-Core Processor, logical CPU 2.
Container quota 400000 µs per 100000 µs,
32 GiB memory limit. SDK 10.0.204, .NET 10.0.8 Release JIT,
tiering disabled, Python 3.14.10. Each arm uses the same driver
and changes only the repository assembly. The record includes assembly
fingerprints, seed pins, input hashes, host settings and every sample.

Time runs from a preinstalled pack through publication acknowledgement.
Each worker warms up separately. A first append starts without an
accepted predecessor on that writer. The OS may have cached pages.
Each step adds a new two-frame Raw pack with one new key and another
copy of a retained key. All lanes use direct A, Fixed24, eight L0 slots
and a 64 MiB image limit per view. Logical Linux character counters
include runtime activity and page cache hits. Allocations are cumulative
managed bytes. Neither measure is a physical storage counter.

Control runs first in order 1, candidate first in order 2. Each large
worker writes three times. Each mixed worker starts with 128 packs,
64,000 locations including 6,400 extra copies and writes 32 times.
The two distributions add either consecutive negative Int64 keys
(`spread`) or only those with the repeated key's first SHA-256 byte
(`local`). The large packs have 1,000 numbered Raw frames each.
Three extra workers vary only the extent budget on the 2.2M seed.
In total 19 append workers, 289 publications and eight final compactions.

## Large appends

Medians and ranges across two first calls and four subsequent calls
per lane. Each order also passed separately. The wide case starts at
2M locations in 2,000 packs and the spill case at 2.2M in 2,200 packs.

| Initial | Call | Control ms | Range | Candidate ms | Range | Ratio |
|---|---|---:|---:|---:|---:|---:|
| 2M | first | 5,434.41 | 5,313.4–5,555.5 | 1,651.89 | 1,520.6–1,783.2 | 3.29× |
| 2M | repeat | 551.31 | 454.4–782.3 | 192.24 | 168.4–217.6 | 2.87× |
| 2.2M | first | 6,974.62 | 6,502.7–7,446.5 | 2,419.21 | 2,385.6–2,452.8 | 2.88× |
| 2.2M | repeat | 547.72 | 456.4–574.1 | 205.35 | 165.4–271.6 | 2.67× |

| Case | Lane | Call | CPU ms | Alloc MiB | Read MiB | Write MiB | Max worker RSS MiB |
|---|---|---|---:|---:|---:|---:|---:|
| wide | control | first | 5,332.31 | 50.71 | 203.12 | 83.54 | 124.31 |
| wide | control | repeat | 540.34 | 26.21 | 119.73 | 0.15 | 124.31 |
| wide | candidate | first | 1,588.27 | 42.11 | 119.73 | 0.15 | 114.02 |
| wide | candidate | repeat | 175.73 | 24.31 | 119.73 | 0.15 | 114.02 |
| spill | control | first | 6,848.15 | 51.48 | 333.67 | 201.98 | 125.61 |
| spill | control | repeat | 525.86 | 26.50 | 131.86 | 0.17 | 125.61 |
| spill | candidate | first | 2,361.69 | 49.85 | 140.89 | 9.19 | 119.47 |
| spill | candidate | repeat | 183.26 | 24.60 | 131.86 | 0.17 | 119.47 |

### Where the time went

Arithmetic means in milliseconds allow the columns to add up, subject
to rounding. Parse times below 0.005 ms round to 0.00. Admission
contains the five columns from open through other index work. Reads include allocation and exclude hashing. Other
index work includes coverage, sorting, merge, probes, direct opens
outside the window loader and timer overhead. Other publication work
includes packs, installing root and generation, staging and opening the
candidate, ref replacement, final sync and acknowledgement.

| Case | Lane | Call | Stage GIX | Open | Read | Hash | Parse | Other index | Deps | Other publish | Wall |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| wide | control | first | 11.39 | 2.23 | 80.69 | 103.80 | 281.73 | 4,913.98 | 14.66 | 25.93 | 5,434.41 |
| wide | control | repeat | 6.12 | 2.76 | 71.71 | 137.98 | 335.57 | 4.24 | 15.26 | 11.19 | 584.83 |
| wide | candidate | first | 11.80 | 2.12 | 27.44 | 111.05 | 343.90 | 1,112.81 | 24.03 | 18.75 | 1,651.89 |
| wide | candidate | repeat | 8.61 | 0.55 | 45.72 | 108.01 | 0.00 | 1.48 | 11.92 | 16.30 | 192.61 |
| spill | control | first | 9.09 | 3.83 | 39.58 | 109.68 | 303.17 | 6,472.66 | 24.17 | 12.46 | 6,974.62 |
| spill | control | repeat | 5.69 | 1.30 | 46.89 | 111.54 | 343.31 | 2.05 | 10.76 | 9.94 | 531.48 |
| spill | candidate | first | 9.02 | 4.05 | 48.22 | 116.04 | 405.73 | 1,798.76 | 17.34 | 20.06 | 2,419.21 |
| spill | candidate | repeat | 7.13 | 1.02 | 62.36 | 107.28 | 0.00 | 1.60 | 13.05 | 19.47 | 211.92 |

At 2M, step three processed the same 125,217,952 bytes in both
lanes including a second pass over the incoming segment. The candidate
structurally parsed just 592 bytes across the two opens of that new
segment. All previously accepted bytes still had to be read and hashed.
At 2.2M the 16 MiB table cannot represent every row. The sorter handles
the overflow. First-call logical writes fell from 201.98 to 9.19 MiB.

### Sensitivity to the admission table

One extra worker per alternate setting at 2.2M. The default row uses
two workers. First-call medians and the maximum worker RSS follow.

| Limit MiB | Workers | Wall ms | CPU ms | Alloc MiB | Read MiB | Write MiB | Peak MiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| 8 | 1 | 5,560.34 | 5,531.57 | 43.50 | 333.67 | 201.98 | 116.33 |
| 16 | 2 | 2,419.21 | 2,361.69 | 49.85 | 140.89 | 9.19 | 119.47 |
| 32 | 1 | 2,228.17 | 2,202.62 | 43.95 | 131.86 | 0.17 | 113.34 |
| 64 | 1 | 1,695.79 | 1,664.33 | 43.95 | 131.86 | 0.17 | 113.33 |

The 8 MiB variant runs out of space around the old 1,048,576-row
cutoff. The default fits 2,097,152 eligible rows. Both larger caps fit
the same entire table of 2,200,002 rows, about 16.8 MiB. Their time
difference cannot establish a benefit from a 64 MiB cap. Keep 16 MiB.

## Sequences including final maintenance

Each row averages both orders. Stable and total newly active GIX bytes
compare consecutive catalogs during the appends. Logical writes include
the final compact. They also count staging, scratch and other file I/O.
The maximum is the worst individual append across both orders.

| Profile | Lane | 32 writes ms | Compact ms | Total ms | Max ms | Stable B | New GIX B | Write MiB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| spread | control | 1,421.06 | 243.28 | 1,664.34 | 288.31 | 10,165,244 | 10,174,716 | 13.36 |
| spread | candidate | 972.37 | 125.98 | 1,098.35 | 175.99 | 0 | 22,696 | 4.14 |
| local | control | 1,498.77 | 210.37 | 1,709.14 | 249.64 | 1,462,208 | 1,471,680 | 2.30 |
| local | candidate | 1,113.73 | 160.89 | 1,274.62 | 203.83 | 0 | 22,696 | 0.92 |

Totals including the final compact by order and the change in the sum
of those totals follow.

| Profile | Control 1 ms | Candidate 1 ms | Control 2 ms | Candidate 2 ms | Change |
|---|---:|---:|---:|---:|---:|
| spread | 1,500.28 | 1,264.91 | 1,828.40 | 931.80 | -34.0% |
| local | 1,926.00 | 1,516.10 | 1,492.29 | 1,033.13 | -25.4% |

### Individual writes

Individual writes did not improve uniformly. This exploratory
breakdown compares the same steps in both lanes. Exclude the first
write and any step rotating either layout (9, 16, 17, 23, 25 and 30).
The aggregate decision above includes all steps. Values are medians.

| Profile | Lane | Calls | Wall ms | CPU ms | Stage GIX ms | Admit index ms | Sync ref ms | Allocated MiB |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| spread | control | 50 | 18.76 | 11.64 | 4.25 | 7.44 | 0.83 | 8.29 |
| spread | candidate | 50 | 24.83 | 14.22 | 6.66 | 6.13 | 1.16 | 8.24 |
| local | control | 50 | 31.36 | 17.07 | 7.28 | 8.87 | 1.16 | 8.36 |
| local | candidate | 50 | 23.38 | 12.48 | 6.99 | 5.74 | 1.28 | 8.24 |

Ordinary spread writes were slower in both orders. Index admission
itself was faster in the pooled sample. Staging and other publication
phases took longer. Short runs with variable CPU and sync time cannot
assign a single cause to this difference. The roughly 8 MiB allocated
per small write motivated a separate [sort-buffer study](REPO-PUBLISH-003-EVIDENCE-20270101-001.md).

## Semantic checks and limits

The Python decoder walked the named chain and intermediate catalogs,
checked the root and verified physical rows against the mixed packs and
all additions. The final explicit compact ran in a separate warmed
process and had to preserve the root, advance once and pass a full
C# scrub outside the timer. Old and new compaction policies may produce
different encodings of the same location set. GIX byte counters include
window reopens during admission. All retained windows still pass pin,
header, dimensions, length and SHA-256 checks. New segments get a full
structural parse. No dependency, durability or CAS check was disabled.

For the large seeds Python checked the pinned GIX and pack images and
the unchanged stable suffix. It did not decode all original rows.
The C# genesis scrub checked each seed against its packs. A separate
post-trial scrub reproduced the recorded fourth generation of the
2.2M candidate with 2,203 packs and 2,200,006 locations, generation
`a8e1aadb80962bc9a8e26af52d7e96a17283c5c58784a90ac441063a8b815ba8`.
A separate untimed check of 100 appends on the mixed seed passed
14 folds, kept the stable suffix and preserved 64,200 locations through
explicit compaction.

No timed arms or outliers excluded. An earlier smoke check exercised
the timers outside the run. The data are local Linux x64 results.
They do not quantify host power loss, remote I/O, ARM64 latency,
multi-writer throughput, long-run tail latency or generation costs at
100M or 1B. The [earlier study](REPO-PUBLISH-001-EVIDENCE-20270101-001.md)
uses a different control and inputs. The ratios cannot be multiplied.

## Decision

**ADOPT for the measured local candidate.** The paired gates passed
in both orders. Maximum observed append worker RSS was 125.61 MiB.
Keep the full authenticated read of every active segment, direct A
and the existing Fixed24 layout. Retain the coverage fallback and
ordinary compaction outside their bounded fast paths.

## Reproduction

Both lanes used the same pinned seed directory contents.
Use the [recorded protocol](../../../tools/repository-pack-lab/V1-SERIES.md)
at `6a6ea356372e6040d97d5a88d81aaf4f0aa6af1b` to rerun. From a checkout
containing this record and the measured commit, audit the saved data with

```sh
python3.14 -B tools/repository-pack-lab/v1_series.py \
  docs/research/results/data/REPO-PUBLISH-002-20270101-001/results.json --audit --verify-source
```

The offline audit checks metadata, observations and the decision.
The live trial additionally opens the actual files.
