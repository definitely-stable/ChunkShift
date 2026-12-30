# CORE-VERIFY-004 — sequential integrity on ordinary files

Registered 2026-12-30 before building or measuring the sequential
reduction. Refs #186 and #152. The [first protocol](CORE012-PAIR-PROTOCOL.md)
and CORE-VERIFY-003 retain their original decisions. This is a separate
question about the same proposed API. It does not qualify a positional
file implementation.

## What justifies this question

The [ownership and pressure checks](../research/results/CORE-VERIFY-004-EVIDENCE-20261230-501.md)
and screens 601–604 found a cost to using four positional workers.
On the Windows 732 and 742 file controls the BLAKE3 single-file speed
against strict verification exceeded 4×. The upper CPU cost bounds
against sequential integrity were over 1.19×. One worker still uses a
producer, queue and positional reads. The existing sequential stream
implementation does none of those. Measure it on ordinary files as well.

The intended consumer is a launcher checking installed bytes against a
trusted manifest. No assumption about the declared chunk boundaries
or origin follows from those bytes. Applications requiring the profile
must continue to use strict verification.

## Candidate and mandatory contracts

Use the reduced pair with pending-file cleanup, scalar scanner, original
read and buffer sizes, writer A, unchanged pool policy, managed Blake3
3.0.2 and ZstdSharp.Port 0.8.8. Include both proposed API members. Use the
fixed sequential implementation on all inputs. Remove the positional
branch and its private machinery in an isolated source snapshot. Pin
before and after digests. Preserve every sequential method and all strict
methods. No public setting, environment switch, change to engineering
defaults or worker-count tuning.

Require API compatibility, assembly and dependency checks and the same
36 pilot cases per framework before comparing. Run the entire applicable
contract suite. Replace tests of absent worker internals with ordinary
file tests that observe actual leases at the same thresholds. Exercise
the public calls, D1, fallback, cancellation, ownership, failed reads,
growth, long records, nonzero positions, EOF and both hash suites.
Verify that ordinary bounded records have no positional leases or
background jobs. A sequential buffer may grow under the existing rules.
Count the old and new arrays together during a replacement. Preserve
the existing bounds and the 16 MiB per-call working buffer ceiling.
Report descriptors and allocations separately.

## Measurement and decision

Use exactly the original verify matrix. Two passes over 256 MiB or
eight independent 32 MiB files per timed observation, both suites,
strict, wrapped and direct arms. Only the direct integrity arm's file
implementation changes. Wrapped remains a FileStream subclass using the
existing sequential path. Set thirty complete blocks per case on each
GitHub-hosted Linux x64, Linux ARM64 and Windows x64 runner, separately
for .NET 10 and .NET 8. This larger sample helps distinguish within-path
variation between file types. Use the same alternating orders, fresh
processes, warm-up, pre-read and interval calculation. No trimming or
optional stopping. Keep local screens separate.

* Require direct versus strict BLAKE3 256 MiB speed ≥1.05 with lower
  bound >1.00 on every hosted TFM and platform.
* Protect all four cases for direct versus strict and wrapped versus
  strict. For the same verification semantics also protect direct versus
  wrapped on both sizes and suites. In each comparison require **both**
  wall and CPU upper bounds ≤1.05. Keep this control even though neither
  path can now use positional workers.
* Reject a contract change. Defer missing evidence, excess cost or an
  inconclusive guard. A pass still requires the separate paired 0.1.1
  confirmation and all final integration checks. If this path does not
  qualify, retain the original verification surface in the transfer set.
