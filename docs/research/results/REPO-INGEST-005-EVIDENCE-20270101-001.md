# REPO-INGEST-005 · Pack ingest CPU and private bytes

**REPO-INGEST-005/EVIDENCE-20270101-001** · [#133](https://github.com/definitely-stable/ChunkShift/issues/133)
and [#10](https://github.com/definitely-stable/ChunkShift/issues/10) · 2027-01-01

**ADOPT** the byte and CPU accounting for this fixture. **DEFER** capacity,
suite ranking and tuning decisions. The interval ends at verified local
pack promotion. For publication, overlap between writers and physical
orphans see [the separate contention trial](REPO-INGEST-004-EVIDENCE-20270101-001.md).

## Capture

* [Protocol and reproduction](../../../tools/repository-pack-lab/ingest-meter/README.md)
  at `b0d3e03075290737709f7ed725c360f7da907050`.
* `REPO-INGEST-005/RUN-20270101-001-b0d3e03-linux-x64`. Linux x86-64,
  AMD EPYC 9V74, CPU 3, 512 MiB managed heap limit per process. SDK
  11.0.101, .NET 10.0.16 Release JIT, CPython 3.14.10. The launcher
  required a clean tree and matched the two source manifests. Shared host under concurrent compilation and test load.
* [All 16 attempts and assembly pins](data/REPO-INGEST-005-20270101-001/results.json)
  (SHA-256 `ce9c002dc7c93e82a956464e2fb5d57f9c6ea1a57a999ca1e828654fe9a73528`)
  and [the identical input inventory for both builds](data/REPO-INGEST-005-20270101-001/sources.json).
  Only a private source copy has clock spans. Different build paths may
  change assembly digests. Source bytes and the explicit build transform
  define the comparison.
* 256 appends × 64 KiB Raw without compression per worker. The duplicate
  case repeats the same 64 keys four times. Each cell has two observations,
  in reverse order across blocks. Tables give the two extrema per metric,
  without dropping a sample or estimating a population percentile.

## Plain workers

| Suite | Unique | Wall ms | CPU ms | Input GiB/s | Allocated KiB | Lifetime peak RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SHA-256 | 256 | 1514.7–2093.4 | 516.9–847.2 | 0.0075–0.0103 | 2523.6–2524.7 | 62.3–62.4 |
| SHA-256 | 64 | 432.6–1361.6 | 148.6–450.6 | 0.0115–0.0361 | 976.9 | 48.4–48.7 |
| BLAKE3 | 256 | 2546.2–2888.4 | 600.6–1237.7 | 0.0054–0.0061 | 2475.5–2475.8 | 63.7–64.0 |
| BLAKE3 | 64 | 566.8–1218.5 | 165.5–427.3 | 0.0128–0.0276 | 949.9–952.0 | 50.1–50.4 |

Each worker ingests 16 MiB, including duplicates. Allocation is the
process-wide delta inside the interval. RSS includes fixture and warmup.
Repetition reduces writer and verifier work while still paying the
logical validation cost of every input. Scheduler and filesystem waits
are substantial. These short observations are unsuitable for forecasting
storage throughput or recommending a different hash suite.

## Instrumented workers

Every percentage is a per-process ratio of measured thread CPU to process
CPU in that same worker. The last column reports the mean empty clock
interval per calibration, without subtraction. Compute totals before
taking extrema.

| Suite | Unique | Logical % | Physical write % | Physical verify % | Combined % | Empty ns |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SHA-256 | 256 | 12.1–15.3 | 2.7–3.2 | 4.7–6.5 | 19.5–24.9 | 222–259 |
| SHA-256 | 64 | 16.9–21.7 | 0.9–1.5 | 2.2–3.0 | 20.0–26.2 | 231–243 |
| BLAKE3 | 256 | 14.6–19.1 | 2.9–3.6 | 6.0–6.7 | 24.2–28.7 | 217–295 |
| BLAKE3 | 64 | 13.0–24.2 | 1.2–1.9 | 3.8–7.3 | 21.5–29.9 | 254–625 |

Logical spans include key comparison and disposal. Physical spans count
SHA-256 updates only. CRC, physical hash setup and finalization, fixture
generation and precomputed expected keys are excluded. Timing changes
the executable and may affect scheduling.

## Byte ledger and independent check

| Unique | Packs | Logical bytes checked | Calls logical / write / verify | Peak private B | Installed B | Written / input |
| ---: | ---: | ---: | --- | ---: | ---: | ---: |
| 256 | 8 | 50,331,648 | 768 / 288 / 560 | 16,793,920 | 16,793,920 | 1.0010 |
| 64 | 2 | 25,165,824 | 384 / 72 / 140 | 4,198,480 | 4,198,480 | 0.2502 |

Physical updates covered exactly the written length on write and twice
that length across seal and promotion checks. The producer moves the
same files without a second payload copy. Every staging balance returned
to zero. These counters measure logical file lengths and application
operations. Filesystem writeback, metadata, device bytes and publication
journals are outside this experiment.

The [independent Python 3.14 replay](../../../tools/repository-pack-lab/ingest-meter/check.py)
accepted all 80 packs (167,939,200 bytes) and compared all 2,560 frames to
the generated input, including order and extent geometry. All 16 records
also passed the stricter post-run operation counts, source inventory and
protocol pins. [Mutation controls](../../../tools/repository-pack-lab/ingest-meter/test_check.py)
reject missing files, unpinned runs, incomplete matrices and incorrect
channels. The physical files are reproducible scratch data. Rechecking
the compact record alone cannot prove their contents.

```sh
lab=tools/repository-pack-lab/ingest-meter
data=docs/research/results/data/REPO-INGEST-005-20270101-001
python3.14 -B "$lab/check.py" "$data/results.json"
python3.14 -B -m unittest discover -s "$lab"
```
