# 0.1.2 package and component checks

Pre-registered 2026-12-30 before collecting comparative measurements.
Refs #152, #127, #137, #153, #154, #186 and #182.
The release scope is independent of issue closure. Prior protocols, including
the G1-J lock and CORE-VERIFY-003, retain their own decisions. This protocol
does not qualify a new hash backend, profile, format, reader or Apply policy.

## Questions

| Experiment | Primary comparison | Protected observations |
| --- | --- | --- |
| CORE012-PAIR-001 | Packaged 0.1.1 pair versus a single, identified local package pair. Create a 256 MiB BLAKE3 file with BIDX. | Scan 64 MiB, strict Verify 256 MiB, Create tree, Plan, Create patch and Apply on versioned files. Check the two supported Core TFMs and net10.0 Patching. |
| CORE011-HASH-001 | Managed 3.0.2 versus 3.1.0, same old I/O and scalar scanner. Create 256 MiB. | Strict Verify and SHA-256 control. Native stays outside this comparison and the #127 bar is unchanged. |
| CORE011-SCAN-003 | Old 64/256 KiB versus 256/1024 KiB read/buffer, scalar. Scan 64 MiB file. | First callback, 4 KiB, Create 256 MiB, concurrent 8 × 32 MiB, lease budget. |
| CORE011-SCAN-002 | Scalar versus automatic dispatch on x64, new I/O. Scan 16 MiB memory, both suites. | Scan 64 MiB and Create 256 MiB file, 8 × 32 MiB. Keep the ISA available to hashing. |
| CORE011-SCAN-005 | Current return versus whole-array and touched-prefix clearing. Scan 4 KiB. | Empty, 64 MiB and failure paths. Report raw-content residual risk separately for Verify. |
| CORE-VERIFY-004 | Actual integrity-only API versus strict Verify on the same pair. Read-only 256 MiB BLAKE3 file. | 8 × 32 MiB aggregate, sequential streams, SHA-256, 4/8/12/16 MiB boundaries, peak leased bytes and delayed cancellation. A launcher checking installed bytes against a trusted manifest is the consumer. |
| CORE011-CSM-004, writer only | Owned array B versus existing A on full Create of the small-file tree. C only if short sessions and GC justify it. | 256 MiB and multi-block Create, empty, BIDX off, SHA-256, peak and idle memory. Compare ready records separately. No reader change. |

Also run all four old/new × scalar/auto cells at managed 3.1.0. At fixed
scanner, compute the I/O ratio. At fixed I/O compute the dispatch ratio.
Report interaction as (auto/scalar at new I/O)/(auto/scalar at old I/O)
in paired throughput units. Do not add independent percentages.

## Pinned inputs and controls

* The immutable NuGet control is ChunkShift and ChunkShift.Patching 0.1.1,
  Blake3 3.0.2, ZstdSharp.Port 0.8.8. Require exact assets, assembly hashes
  and package version selection in isolated processes. Keep ZstdSharp.Port
  0.8.8 for the transfer simulation. Engineering 0.9.1 is diagnostic.
* Use [corpus.py](../../benchmarks/core012/corpus.py) and the committed
  [input IDs](../../benchmarks/core012/inputs.json). The tree consists of
  2,048 actual files selected by path at 4a7ffea, each at most 64 KiB.
  This distribution deliberately represents small files. The two released
  System.Private.CoreLib.dll files come from the linux-x64 runtime packages
  10.0.8 and 10.0.16 on every host. Report their measured reuse separately
  from synthetic mutation tests. The eight 32 MiB files partition the
  256 MiB synthetic file. Inputs, destination preparation and corpus hashing
  are outside the timed interval. Reuse an independent output per operation
  with fixed capacity or a counting sink. Do not accumulate a tree of outputs.
* Smoke first on 0, 4 KiB, 64 KiB, 1 MiB, 4 MiB ± 1 and exact, 16 and
  64 MiB. Include short and delayed reads, asynchronous and synchronous
  handlers, both suites and both BIDX settings. Compare ordered offsets,
  lengths and IDs, CSM bytes with all digests, and CSP reconstruction and
  failure semantics. An unexplained mismatch, false success, lost lease,
  skipped checks or a changed contract blocks that path regardless of speed.
  The two verification methods deliberately differ on noncanonical boundaries.
* Measure Release JIT on linux-x64, linux-arm64 and win-x64. Confirm NativeAOT
  and trimming for both packages on both Linux architectures. The functional
  runs include scalar fallback. A whole-process ISA override is excluded
  from attribution. Only GitHub-hosted confirmation counts for promotion.
  Local runs are development screens. A read immediately before sampling
  means pre-read, with cache residency unknown unless separately verified.

## Measurement and decisions

Use 10 or more separate process pairs, on the same runner, after a warm-up
of the operation in each process. Alternate AB and BA. For the factorial
repeat the entire block in reverse order on odd repetitions and pair by
repetition. Samples within a process are aggregated. Keep every sample,
including failures. No trimming. A missing, nonfinite, zero-duration,
mismatched or unverified observation invalidates its comparison. Do not
substitute other runs for individual endpoints or pool platforms. Run
builds, instrumentation and competing measurement jobs separately.

Use the median of paired ratios and a two-sided percentile interval
(10,000 bootstrap resamples of whole pairs, Python random.Random seed
20261230 per comparison, order statistics 250 and 9750 using one-based
indices). Report per-lane median and nearest-rank p95. The tail of ten is
descriptive only. Report throughput as candidate/base and wall time, CPU,
allocation and retention as candidate/base cost or explicit byte difference.
Use process-wide CPU and allocated bytes for async operations. Report
GiB/s, seconds/GiB, files/s, first delivery, bytes/op, GC generations,
observed RSS high-water, a matching idle observation, output bytes and
separate diagnostic counts for reads, copies and actual pool capacity.
A last-GC LOH size is a snapshot, not an allocation counter.

The following budgets apply to these new comparisons only.

* Speed requires median throughput ≥1.05× and lower bound >1.00×.
  For protected wall and CPU costs, require upper bounds ≤1.05×.
  A short workload must be batched. An inconclusive guard defers the
  corresponding performance claim. For integrity compare 8 × 32 MiB
  under the same verification semantics and also compare the parallel
  single-file result to the corresponding sequential file-level control.
* Current scanner allowance is one requested 1 MiB buffer per operation,
  a 768 KiB increment over 0.1.1 (12 MiB at 16, 48 MiB at 64).
  Actual arrays larger than 1 MiB require review. Check saturation at
  1/4/16/64, and distinguish observed active capacity from idle retention.
  Verify allows four requested 4 MiB workers per operation plus descriptors,
  no unbounded queue. Compare worker counts separately if pressure is high.
* Writer needs a lower bound of at least 131,072 B/op saved on the tree
  and no protected time regression. The upper bound on paired additional
  idle RSS is 8 MiB per process after a matched natural idle of 1 second.
  Screen C only after A/B and a measured short-session share above
  2348/147500 with visible allocation or GC pressure. Prefer B if C does
  not independently clear those guards over B on the actual tree.
* Retain default pool behavior unless clearing pairs meet the cost guards
  including the short workloads, and all touched bytes are covered through
  completion and failures. Independently correct leaks, double returns and
  incorrect verification using failure-before and passing-after tests.
* ADOPT requires an actual benefit or a demonstrated correctness fix and
  mandatory contract evidence for the selected composition. DEFER noise,
  missing hardware, or inconclusive evidence. REJECT changed semantics,
  unbounded resources or a demonstrated loss without compensating benefit.
  No individual screen grants permission to publish.
