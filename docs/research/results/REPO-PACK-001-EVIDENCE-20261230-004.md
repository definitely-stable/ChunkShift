# REPO-PACK-001 · Memory and pack count during rebuild

**REPO-PACK-001/EVIDENCE-20261230-004** · Refs #144 · EVIDENCE_READY

**DEFER freeze and production defaults.** The current rebuild completed at
both default count limits. Peak process memory reached 344.11 MiB for
one million locations. These are operational limits on work, not an RSS
guarantee. Keep the limits and Fixed24 unchanged pending host validation.

## Results

The [short protocol](../../../tools/repository-pack-lab/V1-SCALE.md)
froze the hypothesis, fixtures and rejection rule before the run.
At equal frame count, more files were expected to add per-pack work.
Each cell lists **both** samples in execution order. Each rebuild ran
once per fresh process with first-call JIT on previously read files.
The second pass reversed the six profiles. No samples were excluded.

| Profile | Packs | Frames | Peak RSS MiB | Allocated MiB | Wall ms | CPU ms |
|---|---:|---:|---:|---:|---:|---:|
| single | 1 | 65,536 | 62.30 / 61.23 | 30.41 / 30.41 | 687 / 482 | 713 / 504 |
| middle | 64 | 65,536 | 64.57 / 60.29 | 36.65 / 36.68 | 600 / 1,278 | 651 / 1,348 |
| many | 1,024 | 65,536 | 69.46 / 69.58 | 44.18 / 44.17 | 790 / 696 | 988 / 863 |
| blake | 16 | 4,000 | 37.16 / 37.21 | 2.49 / 2.50 | 660 / 522 | 679 / 559 |
| mixed | 128 | 64,000 | 61.57 / 61.67 | 40.54 / 40.55 | 784 / 1,204 | 857 / 1,276 |
| ceiling | 1,024 | 1,000,000 | 341.87 / 344.11 | 592.72 / 592.67 | 6,871 / 5,978 | 7,211 / 6,424 |

The one-to-1,024 comparison adds about 13.8 MiB cumulative allocations
and 7–8.4 MiB peak process memory. Wall times varied enough to preclude
a per-file latency estimate. These timings include startup work inside
the first rebuild and cannot replace the [warm comparison](REPO-PACK-001-EVIDENCE-20261230-003.md).
There are too few samples for tail estimates.

At one million locations the verified per-pack arrays hold 72,000,000
bytes and the final flat array holds 104,000,000 bytes. Their bodies
overlap during flattening for 167.85 MiB, computed from managed strides
on this host. The 60,000,000 wire index bytes are distributed over
1,024 files. Process peaks include the runtime, length dictionary, GC,
transient buffers and startup (initial peaks around 21 MiB). The
allocation counter sums bytes over time. Subtracting these measurements
does not identify the live size of any particular object.

## Validity and scope

The independent Python decoder verified six sets containing 1,264,608
physical locations. All twelve rebuilds reproduced the complete ordered
descriptor and location projections. This includes 400 BLAKE3 and 6,400
SHA-256 additional zstd copies with matching logical keys. The two
over-limit calls failed with PackLimitException as required. No claim
about active membership follows from this scan.

- Run `REPO-PACK-001/RUN-20261230-010-b115d71-linux-x64` on clean
  `b115d71ac10eda0abc00a9012d05de3c30b45dbe`, 2026-12-30 16:50:08 UTC.
- [Raw samples, commands, definition and DLL hashes](data/REPO-PACK-001-20261230-004/results.json).
  Repeat using the linked protocol. The offline audit accepts this data directory.
- Linux x64 overlay, AMD EPYC 9V74, shared four-CPU quota and 32 GiB memory
  ceiling, .NET SDK 10.0.204, runtime 10.0.8, Release JIT with tiering off.
  Python 3.14.10 and libzstd 1.5.7. No concurrent lab benchmark.
- Small generated frames exercise count limits. They do not simultaneously
  hit byte ceilings, simulate real storage or bound worst-case memory.
  Keep [full platform checks](REPO-PACK-001-EVIDENCE-20261230-002.md)
  open. For #145, account separately for build scratch, returned locations,
  resident segment columns and cached per-pack metadata before increasing scale.
  Avoid extrapolating the current flat rebuild to one billion entries.
