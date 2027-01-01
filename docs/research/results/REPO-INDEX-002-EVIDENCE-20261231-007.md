# REPO-INDEX-002/EVIDENCE-20261231-007 · Recovery and the cost of a new envelope

Refs [#145](https://github.com/definitely-stable/ChunkShift/issues/145) and
[PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).
ExperimentId `REPO-INDEX-002`.

**Keep immutable split A as the base. DEFER E2 as a replacement.**
Both layouts recovered identical index bytes and compacted directly
from metadata. A small update installed 525,286 B with A and 2,004,918 B
with E2, a 3.82× difference. The latter also needs a temporary body spool.
The complete E2 snapshot itself was just 64 B larger.

## Decision rule and method

Can the read-only comparator also support direct construction and
compaction? The [protocol](../../../tools/repository-pack-lab/V1-LIFECYCLE.md)
requires exact coverage and physical equivalence. General replacement
requires the same topology, median time at most 1.10× A in every stage
and at most twice the new immutable bytes for a localized update. Preserve
all samples. [HTTP scheduling](REPO-INDEX-002-EVIDENCE-20261231-006.md)
is independent.

* `REPO-INDEX-002/RUN-20261231-009-51b17c6-linux-x64` at clean commit `51b17c667330dbbf908f6d10c8c2e74f10af853e`.
* [Raw workers, commands and source fingerprints](data/REPO-INDEX-002-20261231-009/results.json).
  SHA-256 `a3a37d81eaabb32157f06e7fbbb9e744876f55b1ab69780951f44137321a35f7`.
  Definition `39de84788f7d14ef1d5e59b069c8977252776436133363c252bdf43903386081`.

Linux x64 on AMD EPYC 9V74, .NET SDK 10.0.204, runtime 10.0.8, Release JIT,
tiering off, Python 3.14.10. The shared host had a four-CPU quota. File
pages may be warm. No observation excluded. Samples are too few to
estimate a meaningful p95. All claims below are scoped to this machine.
One CPU per worker. 55.78 s including verification. The primary SHA-256
case has 128 packs with 64,000 positions, 57,600 keys, 6,400 additional
Raw/Zstd representations and a 512 KiB section target. Four fresh pairs
in alternating order. One additional BLAKE3 control pair (16 packs, 4,000
positions, 400 extras, 32 KiB). Each worker measures all four stages after
warmup. The control confirms semantics only. A source digest mismatch,
a missing child or an invalid answer would invalidate the comparison.

* Build verifies the complete explicit pack set in numeric order. Recovery
  uses only the same packs in reverse order, a new empty directory and
  half the in-memory sort rows. Both write a complete snapshot.
* Full compaction overlays the odd packs as L0 on the even stable ranges.
  Localized compaction instead adds one Raw copy of an existing key from
  a distinct one-frame pack to the original even set. Both form a private
  in-memory overlay from sealed inputs, preserve its canonical parent pin,
  and flush the final objects. No local head is selected. E2 consumes the
  previous envelopes directly, with no loose GIX files or payload opens.
* Admission times a separate reopen and full verification across all
  sections and pack ordinals. No weakening of integrity checks. Input
  preparation, Python and HTTP verification are outside both timers.

## Primary results

Four wall times by round, followed by median wall time in ms. The change
column compares medians with paired E2 wins in parentheses. CPU, allocation
and admission are medians. Scratch reports peak concurrent temporary disk
bytes during **staging**, including overlapping sort runs and E2 bodies.
It excludes the separate admission pass, old snapshots and new final files.

| Stage | Layout | Worker samples (ms) | Median | vs A | CPU ms | Alloc MiB | Admission ms | Admission CPU ms | Live scratch MiB |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| build | A | 585.20, 525.24, 715.06, 510.48 | 555.22 | — | 536.14 | 29.70 | 275.69 | 275.22 | 7.05 |
| build | E2 | 541.06, 530.90, 501.16, 532.30 | 531.60 | -4.3% (2/4) | 528.34 | 33.89 | 189.96 | 189.97 | 9.30 |
| recover | A | 980.08, 610.53, 714.04, 545.33 | 662.29 | — | 644.34 | 31.52 | 252.78 | 252.67 | 8.49 |
| recover | E2 | 538.52, 636.94, 718.66, 651.05 | 643.99 | -2.8% (1/4) | 624.25 | 35.71 | 250.28 | 249.96 | 9.30 |
| compact | A | 231.95, 160.19, 184.09, 284.09 | 208.02 | — | 179.88 | 10.22 | 234.56 | 234.54 | 0.00 |
| compact | E2 | 189.88, 173.12, 146.34, 235.81 | 181.50 | -12.7% (3/4) | 176.36 | 14.41 | 210.13 | 209.55 | 3.69 |
| localized | A | 67.64, 28.29, 35.90, 29.29 | 32.59 | — | 25.77 | 4.45 | 121.45 | 108.32 | 0.00 |
| localized | E2 | 21.00, 29.16, 22.23, 21.47 | 21.85 | -33.0% (3/4) | 20.49 | 6.62 | 85.82 | 85.82 | 0.50 |

The median was lower for E2 in all four stages. Recovery won only one
paired round, build two. A flushes multiple files, E2 flushes one final
file and rewrites more bytes. This design does not isolate a cause or
establish faster recovery. The mixed workers peaked at 66.82 MiB RSS
for A and 66.60 MiB for E2 including warmup and wait4. Each used at most
four run readers. No major faults during the recorded stages.

## Byte ledger and verification

| SHA-256 operation | A installed B | E2 installed B | E2 spool B | A new objects | E2 new objects |
|---|---:|---:|---:|---:|---:|
| Build or recover | 3,868,384 | 3,868,448 | 3,867,392 | 9 | 1 |
| Compact all changes | 3,868,384 | 3,868,448 | 3,867,392 | 9 | 1 |
| Compact one new location | 525,286 | 2,004,918 | 524,630 | 3 | 1 |

* Build and recovery each verified 10,952,652 physical pack bytes and
  13,516,800 decoded bytes. With 4,096 and 2,048 rows per run respectively,
  sorting wrote 11,776,000 and 17,664,000 B in each layout. These forced
  multi-pass tests use smaller buffers than the earlier scale study.
  The E2 spool adds one write and one pinned reread of each generated GIX.
* Broad compaction read 4,007,680 GIX bytes across eight inputs. Its eight
  outputs match a fresh rebuild, including all sparse copies. Only the
  parent and catalog digest differ. Both representations agree on both
  values. No pack changed. A and E2 retain the full original inputs.
* Localized compaction read 524,506 GIX bytes from two inputs. The affected
  range split in two at the target. Three untouched pins totalling
  1,479,568 B survive in both directories. A installs 524,630 B of GIX
  plus a 656 B GIC. E2 rechecks and copies all three retained sections
  as well as rereading the spool, then adds a 64 B header. This explains
  the 3.82× increase in new immutable bytes relative to A. Old files,
  control data, reads for admission and filesystem block rounding are
  separate. Do not equate the spool or managed allocations to RSS.
* The BLAKE3 control independently reproduced all child pins and the
  alternate. Its localized update installed 29,196 B on A and 127,534 B
  on E2. Neither case meets the 2× write screen.

For each suite and layout, the first pair also fetched the four complete
outputs into empty directories over HTTP/1.1 loopback. A used 9, 9, 9
and 6 GETs on SHA-256 (5 for the smaller BLAKE3 update). Each small E2
snapshot needed one 206 range. All 73 responses, including lengths,
validators and bytes, matched the immutable files. The cost of **new**
objects in the table assumes an object store can retain unchanged objects.
The GETs cover **all** snapshot objects. PUTs, provider-specific ref updates,
external network throughput, directory durability and power loss were
outside the experiment. [Run 010](REPO-INDEX-002-EVIDENCE-20261231-008.md)
separately measures serial HTTP PUTs and full downloads of these outputs.

Python checked the source pack digests before and after the workers.
It independently reconstructed both overlay identities, parsed the
canonical directory and checked every stored section against its pin.
The [independent lifecycle decoder](../../../tools/repository-pack-lab/v1_lifecycle_oracle.py)
rechecked downloaded full and localized children against verified Fixed24
packs, including every ordinal, extent, encoding and checksum. The full
and localized SHA-256 witnesses over GIC then GIX were respectively
`8c1d862c703a0fd10a57b6c70ef2524bd283641475f61ad13220106593fd73f5` and
`897b7eea50b88cda829c161bfb9c912dce0135e95142d31f0355fdd998890c8a`.
Recovered bytes and full-compaction children matched those already
verified. Both hash suites, all stages and all repetitions passed.

## Outcome and replay

ADOPT direct A for the private baseline. DEFER E2 as general storage.
It holds one homogeneous L1 within 128 MiB and 4,096 sections. It cannot
replace a multi-level or mixed-suite catalog. It remains useful for
optional delivery of bounded, already selected stable ranges. Keep
the authority for rebuild with the retained packs and trusted membership.

```sh
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_lifecycle.py" docs/research/results/data/REPO-INDEX-002-20261231-009 --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_lifecycle*.py'
```
