# REPO-INGEST-004 · Independent ingest writers

**REPO-INGEST-004/EVIDENCE-20270101-001** · Refs #133, #10 and #11 · 2027-01-01

**ADOPT** logical convergence for ordinary local ingest in the private
prototype. **DEFER** throughput, storage-device and production policy
conclusions. This decision covers the [new ingestion path](../../architecture/REPOSITORY-INGEST-CONVERGENCE-133.md)
and leaves explicit placement of physical alternatives unchanged.

## Question and rule

Can independently staged batches preserve every private suffix while
admitting one physical location for each ordinary key? The [predeclared
protocol](../../../tools/repository-pack-lab/V1-INGEST.md) requires all nine
cells to match exact logical IDs and byte ledgers. Every writer stages on
an empty ref before competing for the first conditional swap. Each creates
eight 4 KiB Raw SHA-256 objects. Overlap controls the size of the common
prefix. One writer is the control, with identical data at all three labels.

The final head must accept every replay without change. A second process
must read every expected byte, rebuild the index and recover the same root.
The [independent decoder and projection check](../../../tools/repository-pack-lab/v1_ingest_contention.py)
follows the checksummed ref and exact generation and root digests before
and after the rebuild. It checks the
logical multiset and physical locations against the retained pack files.

## Included run

* `REPO-INGEST-004/RUN-20270101-001-8787578-linux-x64` on clean commit `8787578ecabfe612323f5003c8cd516667c64c3a`.
* Linux x64, AMD EPYC 9V74 80-Core Processor, SDK 11.0.101, .NET 10.0.16 Release JIT,
  tiering disabled, `DOTNET_PROCESSOR_COUNT=1`, Python 3.14.10.
  Affinity was limited to logical CPUs 0–3. The host was shared with other builds and tests.
* [Raw samples, source and binary pins](data/REPO-INGEST-004-20270101-001/results.json),
  SHA-256 `97440fa4d80a4bc7b0eee1fe8b0e9875cda3aa43a71c9463d210c19dd08f4736`.
  Definition SHA-256 `d18fc70172b71d1bd2b1fb4dbf30bf9cfad0754291349988d5d0cacf5ba0a930`.
* Reproduce with the [recorded commands](../../../tools/repository-pack-lab/V1-INGEST.md#reproduction).
  One fresh pair of processes per cell. All observations included.

## Publication ledger

All nine cells passed. Packs are visible / installed. Stages include
attempts that lost the lock or the swap. Copies count frames in filtered
packs, including those installed on losing attempts. Each writer installed
33,416 original pack bytes. Each filtered pack adds 16,792 bytes. Orphan
bytes are installed pack bytes outside the resulting root. Amplification
divides **all** installed pack bytes by distinct logical bytes and excludes
index, generation, ref, filesystem and device writes.

| Writers | Shared | Keys | Packs | Rebases | Stages | Copies | Installed B | Retained B | Orphan B | Amp |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0% | 8 | 1 / 1 | 0 | 1 | 0 | 33,416 | 33,416 | 0 | 1.020 |
| 1 | 50% | 8 | 1 / 1 | 0 | 1 | 0 | 33,416 | 33,416 | 0 | 1.020 |
| 1 | 100% | 8 | 1 / 1 | 0 | 1 | 0 | 33,416 | 33,416 | 0 | 1.020 |
| 2 | 0% | 16 | 2 / 2 | 1 | 3 | 0 | 66,832 | 66,832 | 0 | 1.020 |
| 2 | 50% | 12 | 2 / 3 | 1 | 3 | 4 | 83,624 | 50,208 | 33,416 | 1.701 |
| 2 | 100% | 8 | 1 / 2 | 1 | 2 | 0 | 66,832 | 33,416 | 33,416 | 2.040 |
| 4 | 0% | 32 | 4 / 4 | 6 | 10 | 0 | 133,664 | 133,664 | 0 | 1.020 |
| 4 | 50% | 20 | 4 / 10 | 6 | 10 | 24 | 234,416 | 83,792 | 150,624 | 2.862 |
| 4 | 100% | 8 | 1 / 4 | 3 | 4 | 0 | 133,664 | 33,416 | 100,248 | 4.079 |

At full overlap four writers retained one pack and left three complete
orphans. At half overlap four writers installed six filtered
packs and retained only three of them alongside the first full pack.
The number of retries depends on scheduling. Every valid schedule must
preserve the same logical keys and visible copy counts.

## Resource observations

The timed region includes writer setup, cold code paths, payload creation,
the barrier and all attempts. CPU and allocated KiB cover the process
during that interval. Peak is process peak working set through completion.
Replay is the combined wall time for all original batches on the final
head. No warm-ups or discarded observations. Single cold samples on this
busy host cannot support throughput rankings or percentile estimates.

| Writers | Shared | Wall ms | CPU ms | Allocated KiB | Peak MiB | Replay ms |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0% | 2542.28 | 1824.31 | 7041.8 | 53.13 | 1841.28 |
| 1 | 50% | 3328.80 | 2123.56 | 7041.5 | 53.20 | 618.82 |
| 1 | 100% | 2464.75 | 1354.59 | 7042.1 | 53.17 | 466.07 |
| 2 | 0% | 4254.51 | 2240.95 | 20943.2 | 54.31 | 677.23 |
| 2 | 50% | 4544.05 | 2994.82 | 21107.3 | 54.68 | 126.59 |
| 2 | 100% | 8965.24 | 3713.53 | 14284.8 | 54.38 | 55.17 |
| 4 | 0% | 9223.70 | 2261.06 | 49470.1 | 56.43 | 478.73 |
| 4 | 50% | 5165.82 | 2219.44 | 70529.7 | 57.50 | 269.18 |
| 4 | 100% | 3344.20 | 2294.06 | 28713.0 | 55.58 | 62.82 |

## Regression checks

The .NET 10 Release filters `PublicationTests`, `PackIngestTests` and
`PackRecoveryTests` passed 112/112 cases, including 16 new ingest cases.
Two pre-screen negative cases exposed an early return for an empty batch
with a new CSM. The resulting fix verifies the full basis even for this
manifest-only path. The rebase test compares the original CSM bytes,
ProfileId, ProfileFingerprint, ManifestId and FileDigest before and after
rebuild with and without BIDX. Both Python accounting controls passed.

## Boundaries

These small empty-root cases exercise CAS retries and stored-byte
accounting. [Focused tests](../../../tests/ChunkShift.Repository.Tests/Catalogs/IngestPublicationTests.cs)
also cover nonempty bases, both suites, encoded copies, corrupt input and
owners, manifest-only updates, collection, cancellation and lost replies.
The run did not attribute CPU to hashing or instrument peak temporary
space. Qualify those separately alongside larger active roots, representative
storage and independent writer processes. Current selection scrubs the
entire active basis and can leave valid unreferenced objects. A fresh
process reading committed state gives no power-loss guarantee. No public
API, pack, index, suite or manifest format decision follows from this screen.
