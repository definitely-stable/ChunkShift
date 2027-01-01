# Repository locality trials with a pinned generation

Status — internal prototype for #146. [REPO-LOC-001](../research/results/REPO-LOC-001-EVIDENCE-20261227-001.md)
compares strict ingest, ingest bridging, repack and a hybrid over multiple versions.
The adopted capability is sparse physical multiplicity. Normal ingest remains strict.
Automatic duplication and automatic retirement stay off.

## Evaluate a proposed copy

[Locality.Compare](../../src/ChunkShift.Repository/Placement/Locality.cs) takes one
pinned read view, one observed restore window and one staged pack already
verified against its descriptor. Every proposed frame must cover a live key
in this window with the same logical length. An existing PackId cannot be
proposed again. The copy may have a different supported independent encoding.

The trial resolves distinct keys through the view's BatchLocate, including
all alternate rows. It runs the same greedy cover and gap merging as
[verified range restores](REPOSITORY-VERIFIED-RANGES-20270101.md), first with
active locations alone and then including the proposed pack. Ties use the
same byte order on PackId. The trial uses all matching sources, no proof
alignment and the default request cap. It does not model retries, timeouts,
remote prices, upload, index growth or decoder CPU. This is a planning
estimate. Publication and restore must still validate their own inputs.

For each plan, logical bytes include repeated output occurrences. Copy
counts cover the window's unique keys across all matching packs. Physical
ranges count runs of adjacent selected frames. Coalesced ranges may include
gaps. Requests also count splits under the transport cap. Fetched bytes
include gaps and use stored frame lengths. The reader bounds apply to both
plans, including 256 slices, 8 MiB decoded, 64 sources and 4,096 candidates.
Split larger workloads outside the trial.

The trial checks the pinned view's root membership, physical and location
budgets, per-key segment limits and per-pack range decode ceilings. Exceeding
a hard limit fails the trial. A later publication still performs full
admission, including work outside the requested window.

A recommendation requires both of these conditions.

* The entire new pack including its metadata fits the remaining extra-byte
  budget. For every proposed key the number of current copies, including
  the primary, equals the resulting alternate count and must fit the cap.
* The transfer bytes saved plus requests avoided times an explicit
  byte-equivalent request cost exceed the full new pack size.

The zero budget disables recommendations. A positive trial reserves no
space and grants no right to publish. The maintenance caller owns the
repository-wide ledger including concurrent reservations. Recompute the
trial and budget on a changed head before publishing a proposal. Cost and
access observations are disposable.

## Test a retirement set

[Locality.VerifySurvivorsAsync](../../src/ChunkShift.Repository/Placement/Locality.cs)
consumes a sorted, distinct stream of reachable keys and expected lengths
from an external mark phase. The caller must supply complete marks and
keep the retirement set constant. For every window of at most 256 keys,
select one active location per key outside the entire retirement set.
Group by PackId, open one pinned pack at a time, verify its descriptor and
payload, compare each selected frame with the pack index and read verified
logical bytes. Missing, inconsistent or corrupt survivors fail closed.
Even if another copy could work, a failed selected survivor vetoes this
attempt. A caller may reassess the retirement set and repeat verification.

This preflight only covers the supplied marks in one generation. It does
not discover roots or delete files. A GC implementation must include all
retained roots, separately publish a durable replacement generation and
protect concurrent writers and pinned readers through the grace period
under [RFC-0001 §12](RFC-0001-target-architecture-2026.md).

[Tests](../../tests/ChunkShift.Repository.Tests/Placement/LocalityTests.cs)
compare the forecast to actual range reads before and after append,
compaction and rebuild, and exercise missing and corrupt survivors.

## Multiple retained versions

[MultiversionRestoreTests](../../tests/ChunkShift.Repository.Tests/Placement/MultiversionRestoreTests.cs)
creates three real CSMs for a synthetic 768 KiB image with two successive
4 KiB page changes, once per hash suite. Each ingest only adds unseen
chunks. The latest image uses three packs under strict deduplication.
A verified alternate for that version lets the same restore use one pack
and one range. The image is intentionally small enough for one window.
It exercises the decision boundary at exactly the proposed pack size and
one byte below it. It does not calibrate a repository-wide budget.

The tests compare every output byte for the three versions after append,
compaction and reconstruction of the index. Readers pinned before the
alternate still use their original one, two and three packs. An absent
endpoint is excluded. Damage to a selected frame stops restoration unless
a retry from independent sources is explicitly enabled.

Checking only the latest manifest would approve retirement of all original
packs. The sorted union of the three versions rejects that proposal. A
damaged alternate cannot serve as sole survivor even for the latest image.
The original packs can still cover all retained versions together.

The decision from REPO-LOC-001 stands. Preserve sparse alternate locations
and strict default ingest. Keep speculative online duplication disabled.
The earlier experiment covers five workloads across eight versions and
compares strict ingest, bridging, repack and bounded hybrid policies.
The generation tests exercise the real direct index and restore planner.
