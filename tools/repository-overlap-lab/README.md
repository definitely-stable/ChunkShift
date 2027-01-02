# REPO-INGEST-006 · managed overlap on a live generation

Pre-execution protocol for #133. Does the managed local writer on
`2be48836ea00f963ccda44b6f5b6cdca72cde896` converge on a single physical
owner per key after stale CAS, retain the original manifest and recover
only its abandoned packs? Measure the extra work of this schedule. Stop
on any mismatch and keep failed attempts. This internal, standalone lab
uses the existing PackLab friend identity in its own output directory.

## Corpus and order

One invocation exercises one new managed `main` directory with zero grace.
Seed generation 1 has one pack of eight keys (0–7) and a live, indexed CSM
for key 0. Each process submits 1,032 distinct objects followed by one
duplicate of 0. Send 0–6, all new keys in ascending order, then 7 and 0,
so one old owner lies beyond the first 1,024 lookups. At 50% intersection
**including** the base, common new keys are 8–515 and each writer `i`
(zero-based) adds 516 keys starting at `516 + 516*i`. At 100% all submit
8–1,031. All numbers used as input are unsigned little-endian 32-bit.
Even objects repeat their number 32 times. Odd objects concatenate
`SHA256(number || j)` for `j` from 0 to 3. Use compression level 1 with
the default savings threshold, expect both Zstd and Raw.

| Processes | Intersection | Suite |
|---:|---:|---|
| 2 | 50% | SHA-256 |
| 2 | 100% | BLAKE3-256 |
| 4 | 50% | BLAKE3-256 |
| 4 | 100% | SHA-256 |

Repeat with **reversed** CAS release order on fresh directories. This is
a fractional design. Do not rank suites, estimate free-running contention
or infer population statistics from these short runs.

## Schedule and gates

1. Run separate writer processes on the same initial head. Gate all
   writers at each of their first two `IngestIntentReady` checkpoints
   and their first `RefStaged`. Sample file lengths at quiescent gates.
   Require exclusive recovery to fail while writers are active.
2. Hold an old read view. Release the first CAS in ascending writer order,
   one at a time through completion. Reverse this order on the repeat.
   Observe every additional replacement intent. Require one stale rebase
   per loser. At 50% each loser must retain 516 new objects. At 100% each
   must finish unchanged. Recheck the old view after publication and require
   recovery to fail with only that reader pinned.
3. Restart, verify the live view, interrupt recovery just after one orphan
   return, then restart again. Complete recovery, check a second pass does
   nothing, rebuild the index from packs and verify again. Compare the
   canonical full projection and CSM bytes across these boundaries.
4. Save an external copy of all installed packs before recovery. Use the
   independent Python 3.14 Pack v1 verifier to decode and compare exact
   original and replacement bytes, check surviving files and reconstruct
   the live projection. No private copy or snapshot grants cleanup rights.

For `n` writers let `m = n-1` at 50% and `m = 0` at 100%. Expect
`1 + 2*n + m` installed packs and `2 + m` survivors, `2*n - 1` orphans,
`1032 + 516*m` live locations and `1024*n + 516*m` copied frames. Check
zero unknown or unproven groups and no residual private journal. Record
any unrelated immutable metadata left behind separately.

## Scope of measurements

Record phase wall and process CPU time with deliberate waits separated,
process allocation deltas and lifetime peak working set. Report logical
file lengths for private and installed packs by role, membership/intent
records, receipts, other files and residuals. Include physical sort scratch
from the view scrub. The largest observed sample is a **lower bound** on
peak file lengths. It misses transients and other sort work. It does not
measure allocated disk blocks, device traffic or joint peak RSS.
Process startup, JIT, instrumentation, fsync, a shared host and forced
serialization preclude a latency or throughput recommendation. The eight
old keys test retention and window boundaries, not a deep or large base.
This is cooperative local access and an injected exception, without
power-loss, network or filesystem portability claims. Keep the existing
Pack v1 Fixed24 and direct-address GlobalIndex contracts unchanged.
