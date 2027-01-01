# Patching delivery and scanner validation · 2027-01-01

[Program #1](https://github.com/definitely-stable/ChunkShift/issues/1) ·
[Next work](../../ROADMAP.md#immediate-work-order)

This checkpoint reconciles existing results with the engineering milestones.
It changes no package, format, benchmark decision or API. The reviewed tree
is [8000df9](https://github.com/definitely-stable/ChunkShift/tree/8000df904513f0714553a704d78b79324fd5babb).
The linked CI jobs describe their own test commits.

## #7 · Exact Patching workflow

The first product loop is complete. A clean consumer can compare, create
and apply a self-contained CSP against a base, verify the target and publish
it without a Repository. Core and Patching 0.1.1 shipped on 2026-11-23.
The CLI is available in engineering. Its distribution is separate.

| Requirement | Evidence |
| --- | --- |
| Plan, base lookup, reuse and self-contained creation | [Shipped API](../../src/ChunkShift.Patching/PublicAPI.Shipped.txt), [plan cases](../../tests/ChunkShift.Patching.Tests/PlanTests.cs), [creation](../../tests/ChunkShift.Patching.Tests/Creation) |
| Exact reconstruction, repeated chunks, bounded execution, wrong base, corruption, interruption and destination safety | [Apply implementation](../../src/ChunkShift.Patching/Application/CspApplier.cs), [application tests](../../tests/ChunkShift.Patching.Tests/Application), [CLI](../../tests/ChunkShift.Cli.Tests), [cleanup #632](https://github.com/definitely-stable/ChunkShift/pull/632), [decoder parity #635](https://github.com/definitely-stable/ChunkShift/pull/635) |
| Frozen CSP v1 and first-release scope | [Wire contract](CSP-V1-CANDIDATE.md), [independent decoder and fixtures](../../tools/csp-fixtures), [#251 decision](PATCHING-FIRST-RELEASE-RESEARCH-FREEZE-20261117.md) |
| Product comparison and memory | [CSP, full delivery and xdelta3](../research/results/PATCH-PREFREEZE-001-EVIDENCE-20260928-001.md), [Apply and creator budget](../research/results/PATCH-APPLY-001-EVIDENCE-20260929-001.md), [experiment history](../research/EXPERIMENT-INDEX.md) |
| Consumer and binary baseline | [Patching package smoke](../../tests/ChunkShift.Patching.PackageSmoke), [#647 baseline](https://github.com/definitely-stable/ChunkShift/pull/647), [JIT and NativeAOT comparison](https://github.com/definitely-stable/ChunkShift/actions/runs/53176116698/job/164673256463) |

Keep the default boundary check. #182 tracks the remaining Apply cost.
Changes to the accepted stream contract or additional transports need
their own validation. They do not reopen the first delivery decision.

## #137 · Scanner property and differential validation

The validation gate is complete. [CORE011-FUZZ-001 and -002](../research/EXPERIMENT-INDEX.md)
have two complementary checks.

* The [property matrix](../../tests/ChunkShift.Tests/Fuzzing/ScannerPropertyMatrixTests.cs)
  and [differential suite](../../tests/ChunkShift.Tests/Fuzzing/ScannerDifferentialFuzzTests.cs)
  cover P1–P9 where applicable. These include ordered exact reconstruction,
  full contiguous coverage, lengths and IDs, segmented reads, callback
  ordering, borrowed bytes, cancellation and source or handler failures.
  The [reference implementation](../../tests/ChunkShift.Tests/Fuzzing/ScannerDifferentialOracle.cs)
  provides a separate comparator. The cases include both suites, boundary
  edits, periodic and composite input.
* [#629](https://github.com/definitely-stable/ChunkShift/pull/629) made the
  [heavy runner](../../tools/reference/run_scanner_fuzz.py) observable.
  Reproduction inputs and execution details travel with each target's
  evidence. The [workflow](../../.github/workflows/heavy-validation.yml)
  runs the extended tier apart from the ordinary smoke suite. It compares
  semantic output for shared inputs while keeping platform-specific
  dispatch evidence separate.

The [original matrix](https://github.com/definitely-stable/ChunkShift/actions/runs/53152888085)
and the later [Linux x64](https://github.com/definitely-stable/ChunkShift/actions/runs/53176116698/job/164669002766)
and [Linux ARM64](https://github.com/definitely-stable/ChunkShift/actions/runs/53176116698/job/164669003057)
jobs passed. [Cross-architecture comparison](https://github.com/definitely-stable/ChunkShift/actions/runs/53176116698/job/164673256463)
checked the scanner semantic reports. The full scanner matrix uses JIT.
NativeAOT smoke covers the package consumers independently.

## #186 · Research disposition and release handoff

The [confirmation](../research/results/CORE-VERIFY-003-EVIDENCE-20261227-002.md)
supports opt-in `VerifyContentIntegrityAsync`. Its result exposes
`ContentBoundariesVerified`. Keep strict `VerifyAsync` as the default.
An integrity-only result cannot attest that the profile chose those cuts.
The [consumer review](../research/results/CORE-BOUNDARY-SOURCE-EVAL-20261230-001.md)
defers the additional public boundary and input APIs.

[#634](https://github.com/definitely-stable/ChunkShift/pull/634) addressed
lease return, cancellation and read errors. The two additions remain [unshipped](../../src/ChunkShift/PublicAPI.Unshipped.txt).
#152 retains the package comparison, compatibility and release review.
Keep the 0.1.1 shipped surface and the 0.1.0 compatibility fixtures.
Any port requires its own review in the publication repository.

## Repository work

The current private implementation uses [direct GlobalIndex A](GLOBAL-INDEX-V1-CANDIDATE.md),
[immutable generations](REPOSITORY-GENERATIONS-CANDIDATE.md),
[physical verification](REPOSITORY-READER-VERIFICATION-20270101.md)
and [collection](REPOSITORY-COLLECTION-147.md). The [qualification
checklist](REPOSITORY-PACK-QUALIFICATION-10.md) records remaining Pack v1
gates. Fixed24 stays unchanged. Production freeze, remote provider support
and power-loss guarantees remain separate decisions.
