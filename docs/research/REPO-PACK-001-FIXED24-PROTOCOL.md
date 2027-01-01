# REPO-PACK-001 — Fixed24 and Pack v1 candidate

Preregistered protocol for #144, with input for #138 and #145.
[Baseline evidence](results/REPO-PACK-001-PREFREEZE-EVIDENCE-20261227-001.md)
and [A2.4d](results/REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md) stay historical.
The [runner](../../tools/repository-pack-v1-bench/) measures one candidate and lab controls.
REPO-INDEX-003 and production defaults remain separate decisions.

## Questions and decision rule

1. Does narrowing the two lengths alone save exactly 8N bytes with bounded
   ordinal and full-key lookup? What does it cost at representative and
   ceiling counts? Does splitting keys from metadata affect lookup?
2. Do real files retain the expected size across target boundaries? What is
   the cost of the new checks, bounded opens, reads, restore, verification,
   rebuild and repack, including verification around encoded transfer?
3. Where does opt-in per-chunk compression help or hurt on this machine?
   Which effects come from CRC acceleration, physical size or extra decode?

[R0](../architecture/REPOSITORY-R0-PREFLIGHT-20261124.md) requires exact
rebuild and zero false acceptances alongside the independent parser and fuzz
gates. It gives a provisional 64-byte investigation target per primary index
entry, excluding auxiliary tables. The pack index must be exactly 60N bytes,
cover the entire contiguous payload in order and restore all original
logical identities. For P packs, total bytes must equal stored payload plus
60N + 168P (68N + 168P for P0). For equal raw input the difference is
8N + 168(P0 pack count − v1 pack count). Admission, complete descriptors, index
bijection, every restored digest and the full physical location multiset
must agree. Any disagreement stops the run and blocks a positive decision.
Record the failure and rerun after fixing it under a new RunId.

The metadata controls must return the same complete frame records. Keep
Fixed24 under the owner's design choice. Escalate repeatable regressions for
profiling, with an isolated cell and uncertainty, before any optimization
decision. Neither [performance policy](../PERFORMANCE.md) nor #144 sets a
universal latency or RSS threshold. The #133 staged-ingest holdout guardrails
compare other candidates. No isolated speedup here authorizes changing
CRC, compression, target, overlap or trust defaults. Single-host evidence
can support the byte accounting and demonstrate feasibility. Defer default
promotion and freeze pending exact-head qualification across platforms.

## Controls and workloads

* **micro** — Lab-only directories of 20, 177, 256, 512, 1,024, 4,096,
  16,384 and 65,536 frames. The first two sizes come from A2.4d, the last
  is a stress ceiling. Hold absolute offsets, lengths, checksums, keys,
  ordinals and query schedule fixed. Fixed32 uses two 64-bit lengths with
  explicit boundary controls above UInt32, both decoders populate the same
  widened frame representation and apply the same bounds checks on common
  inputs. Time decoding, physical traversal, random ordinal lookup and
  binary search over full 32-byte keys. Compare two-level 36-byte hash
  entries with direct hash-sorted 60-byte rows, split keys and ordinal
  columns (SoA), and materialized frames. Charge the reverse map needed by
  direct variants to retrieve physical order. Also scan with all key
  bytes consumed, charging every layout the 4N reverse map. Backing
  bytes exclude allocation overhead. Use 4,096 random probes, 25%
  misses for key lookup. These alternatives are transient controls,
  never reader options. Separately time portable
  versus requested accelerated CRC32C over exact 96-byte footer/trailer,
  64 + 60N metadata and 16/64/256 KiB stored-byte domains.
* **matrix** — Regenerate the pre-freeze 256 MiB mixed file (seed 144001,
  SHA-256 `4a9a99ef6c07e8a25dd0cc92ecfdd6bd27b9e6355bffeaed257a2152b9abf770`).
  Use the shipping FastCDC profile, 2,409 ordered chunks and the locked
  per-suite identity digests. Both suites, 16/32/64/128 MiB physical
  targets. P0 raw against v1 raw and v1 mixed (zstd L3 with 500 bps
  minimum net savings), all portable CRC. Also compare both accelerated
  v1 policies at 32 MiB. The P0 writer has no accelerated switch. At
  32 MiB also time direct scan and deduplication through private P0
  completion versus v1 completion and local promotion. Check the same
  ordered unique occurrences. P0 verifies once, while v1 additionally
  flushes to disk, verifies a second time and installs without overwrite.
  This comparison includes those different guarantees.
* **stress** — 32 MiB target. Exercise low entropy, incompressible bytes,
  a one-byte final CDC chunk, and 65,537 distinct eight-byte repository
  objects. The last uses declared objects to force count-based rotation
  despite small payload size. These are synthetic inputs.
* **replay** — Regenerate the unchanged A2.4d calibration and disjoint
  holdout streams plus a fresh Release .NET binary aggregate. Account for
  actual CSCLAB03 payload sizes at the original fixed boundaries, recompute
  the two comparable index-width models with matching raw denominators,
  and measure real v1 bytes. Keep grouped controls separate with their
  additional 32 bytes per group when G differs from N. No grouped frames
  are admitted to Pack v1. The repository has no original A2.4d raw JSON.
  This is a new replay, with no interpolation from percentages. Recheck
  managed-binary holdout and real binaries at 32 MiB, including accelerated
  L1 and L3 versus accelerated raw. Keep the two suites separate.
  For each corpus use measured P0 and v1 raw sizes at 64 MiB. Report
  both the matching denominators and the changed model against the
  previous P0 denominator. Check single-chunk L1 and L3 file sizes with
  zero minimum savings, matching the old guard. For replay probes,
  extend A2.4d's 256-request SHA-256 schedule with seed 20261227.
  For the other datasets extend the pack matrix seed 991144.

For the path runs, use a 256 MiB physical ceiling, 65,536 frames, 8 MiB
of index, 16 MiB of metadata, 16 MiB per raw, stored or materialized
frame, 17 MiB of candidate scratch, 1 MiB maximum zstd window, 1 GiB
of decoded work per pack. Bound v1 rebuild by 1,024 packs, a million
locations, 16 GiB physical, 128 MiB of index and 32 GiB decoded.
The workload generator caps frames at 256 KiB. Target is policy. Use
the same input, query schedule and logical key for all lanes in a pair.
Do not collapse different files into a single throughput score.

## Measurement and audit

The Python driver builds .NET 10 Release JIT or native on the executing
machine. Run on Linux x64 and ARM64, and Windows x64. Keep separate RunIds
for host, architecture, engine, source, toolchain or protocol changes. Only
full mode at a clean SHA is eligible. Smoke is a wiring and correctness
check. Log exact revision, source and protocol digests, hardware, runtime,
SDK, platform, engine, background load, launch command, input and ordered
key digests, byte counts and raw observations. Run one worker at a time,
with unrelated tasks stopped where possible. Record storage type if known.
Do not infer NVMe behavior from a cloud overlay.

* Use six independent process rounds, with forward/reverse ordering.
  Warm the measured code and calibrate batches before timing micro paths.
  Double batch size to target at least 40 ms, after two warmup calls
  and two calibration passes. Subtract the median of five empty
  dispatch baselines. Consume every result. The unit is mean time per
  operation within a timed batch. Report its median and dispersion
  across processes, never a request percentile. For warm asynchronous
  tail and structural-open batches, use the same calibration and empty
  dispatch correction with a 20 ms target, capped at 32 MiB of backing
  arrays or 131,072 pack-set passes per batch. Record whether capped.
* Path observations use a fresh process per lane and round. Prepare
  input outside the measured process. Warm with up to 16 frames.
  Measure forward write with finalize also timed separately, tail
  discovery, structural open, independent
  verified random frame reads, sequential restore into SHA-256, full
  verification, rebuild from paths and matched copy versus re-encode.
  Check every output after timing. P0 full verify also opens its index.
  Never compare its time to a structural-only open as equal work.
  Include source preparation and destination verification separately for
  repack. Check source, transfer and destination codec counters separately.
  Report logical and physical throughput with explicit denominators.
  For accelerated binary holdout and real binaries, also time the first
  largest logical frame with identical scratch. Isolate CRC, logical key,
  and verification on preloaded stored bytes with fresh versus reused
  decoders. This diagnostic can identify costs, without establishing the
  cause of a distribution tail from one frame.
* At 32 MiB compare v1 positional file I/O with read-only mapped views
  for mixed input, managed-binary holdout and the real binary aggregate.
  Distinguish application-first access from warm repeated handles. Attempt per-file cache eviction on Linux and check residency
  before labeling an observation page-cold. Recheck residency after
  warming via a full SHA-256 read. No device-cold or general cold storage
  claim. Count controlled logical requests and bytes
  separately from short reads. The remote estimate charges one 104-byte
  suffix, one 64-byte header and one 60N index per newly opened v1 pack
  with known length, plus one exact stored range per frame request.
  Assume no HTTP overhead, range coalescing, data cache, retries, or
  speculative reads. This is a byte/request model for #148.
* Measure CPU and process allocation deltas (all threads, including
  continuations). Record process-lifetime peak working set and writer
  high-water separately. Include runtime, native codec, GC, OS and
  instrumentation effects. Account for the size of retained metadata,
  sorting and scratch independently. Include both live backing arrays
  during geometric growth. Charge process peak for the harness's
  preallocated placement journal, occurrence map, separate read checks,
  codec state, mapped pages, OS and runtime. Keep those costs outside
  writer metadata. Process RSS alone cannot prove a memory bound.
* Report medians and ranges with all observations, and paired ratios
  within each host/engine/corpus/suite/target. Give the observed min–max
  of six independent paired ratios as a conservative distribution-free
  96.875% interval for the population median under independent continuous
  sampling (two tails of probability 1/64). Treat this as descriptive on
  shared hosts with potential serial dependence. No confidence claim from
  smoke. Use nearest-rank p50 and p95 on individual verified reads, with
  at least 1,024 observations per measured sample. Subtract the process
  median of 10,001 empty timestamp pairs. Omit rare quantiles
  without sufficient observations. Never discard outliers or pool hosts.

Raw results and run manifests belong alongside the linked evidence
record or in a checksummed artifact. Fail the audit for an incomplete
schedule, inconsistent source, changed output, broken byte accounting or
unexplained disagreement with the independent checks.
