# Repository reconstruction qualification

**2027-01-02 · [#148](https://github.com/definitely-stable/ChunkShift/issues/148) · Internal acceptance**

**ADOPT** the staged internal planner and verified executor. **DEFER**
automatic transport and replica policies, deployment qualification and a
public API. **REJECT** inferring whole-pack trust from partial reads.
This decision covers the internal implementation of #148. Keep
[#13](https://github.com/definitely-stable/ChunkShift/issues/13)
open for the remaining
[distribution requirements](REPOSITORY-DISTRIBUTION-QUALIFICATION-13.md).

[Staged restoration](https://github.com/definitely-stable/ChunkShift/pull/668),
[interval admission](https://github.com/definitely-stable/ChunkShift/pull/682),
[service trials](https://github.com/definitely-stable/ChunkShift/pull/686),
[mandatory coverage](https://github.com/definitely-stable/ChunkShift/pull/690)
and [verified progress](https://github.com/definitely-stable/ChunkShift/pull/694)
share the same pinned reader contract. Each measurement describes its own
recorded revision.
The boundaries follow [RFC-0001 §12.8](RFC-0001-target-architecture-2026.md),
[PLAN §13](../../PLAN.md) and the [roadmap](../../ROADMAP.md).
[Direct A](REPOSITORY-GLOBAL-INDEX-QUALIFICATION-145.md) and
[Fixed24](PACK-V1-CANDIDATE.md) remain the baseline. This review changes
no persisted field, logical identity, dependency or public surface.

## Acceptance

The rows follow the issue checklist in order. All fifteen are covered
for pinned, bounded restores. Row 15 covers normal dense bulk layouts.
Fragmented placements and incompatible endpoints have explicit counterexamples
to any universal request reduction.

| # | Criterion | Implementation and check |
|---:|---|---|
| 1 | staged planner types/boundaries are documented. | [One operation](REPOSITORY-RECONSTRUCTION-148.md) separates logical windows, input probes, pinned lookup, placement, transfer jobs, verification and assembly. [ManifestRestore](../../src/ChunkShift.Repository/Verification/ManifestRestore.cs) rejects a mismatched generation even on an empty interval. |
| 2 | #134 output feeds the planner without transport coupling. | [CSM ranges](CSM-LOGICAL-RANGES-134.md) feed [ManifestWindows](../../src/ChunkShift.Repository/Verification/ManifestWindows.cs). Each slice carries the suite-qualified key, whole length, chunk-relative bounds and target offset. [Tests](../../tests/ChunkShift.Repository.Tests/Verification/ManifestWindowTests.cs) restore repeated and partial occurrences under a pin. |
| 3 | unique fetch requirements are separated from target occurrences. | [FetchWindow](../../src/ChunkShift.Repository/Verification/PackFetchPlan.cs) groups all uses by key, rejects contradictory lengths and preserves every output position. [VerifiedRangeTests](../../tests/ChunkShift.Repository.Tests/Verification/VerifiedRangeTests.cs) exercise repeated offsets. Keys may recur in later windows. |
| 4 | source resolution distinguishes corruption/failure from miss. | [RestoreInputs](../../src/ChunkShift.Repository/Verification/RestoreInputs.cs) distinguishes verified hit, miss, corruption, temporary unavailability, permanent failure and cancellation. [Controls](../../tests/ChunkShift.Repository.Tests/Verification/RestoreInputsTests.cs) require explicit observation before eligible fallback and preserve unresolved failures per key. A probe cannot attest to its own bytes. |
| 5 | BatchLocate is used for repository lookups. | [CatalogRangeReader](../../src/ChunkShift.Repository/Verification/CatalogRangeReader.cs) sorts distinct remaining keys and calls [BatchLocate](../../src/ChunkShift.Repository/Indexes/GlobalIndex.cs) once per nonempty miss set. It binds eligible packs once per window. All-input hits skip execution lookup. Earlier [scoped admission](../../src/ChunkShift.Repository/Remote/RemoteRangeAdmission.cs#L35-L80) still checks every key. The private raw-pack fixture has a separate locator. |
| 6 | multi-location selection has measured deterministic baselines/heuristic. | [Candidate ordering](../../src/ChunkShift.Repository/Verification/VerifiedRangeReader.cs) and [selection](../../src/ChunkShift.Repository/Verification/PackFetchPlan.cs) compare first eligible with greedy coverage, then cost and PackId, with optional local priority. [004](../research/results/REPO-REMOTE-004-EVIDENCE-20270101-001.md) measures both. [#146](REPOSITORY-LOCALITY-146.md) keeps ingest duplication separate. |
| 7 | PackFetchPlan is transport-neutral and supports disjoint ranges. | [RangePack, FetchRange and PackFetchPlan](../../src/ChunkShift.Repository/Verification/PackFetchPlan.cs) bind generation, PackId, PackDigest, suite, extent, frame count and requested frame descriptors. Credentials, HTTP headers and handles stay outside the plan. [Execution tests](../../tests/ChunkShift.Repository.Tests/Verification/MultipartRangeTests.cs) exercise several intervals per pack. |
| 8 | coalescing follows endpoint cost policy. | [RangeBudgetTests](../../tests/ChunkShift.Repository.Tests/Verification/RangeBudgetTests.cs) reserve mandatory bytes across packs before buying gaps. [Proof controls](../../tests/ChunkShift.Repository.Tests/Verification/RangeProofBudgetTests.cs) include alignment in mandatory coverage. [013](../research/results/REPO-REMOTE-013-EVIDENCE-20270101-001.md) measures both request and byte costs. |
| 9 | local reads, single ranges and multipart use a shared plan structure. | [FetchJob.Group](../../src/ChunkShift.Repository/Verification/PackFetchPlan.cs) uses endpoint capabilities after selection. [OnePlanSupportsLocalSingleCoalescedAndOutOfOrderMultipartReads](../../tests/ChunkShift.Repository.Tests/Verification/MultipartRangeTests.cs) uses an in-memory local baseline and equivalent plans for each reader, with reversed parts and bounded grouping. [Mixed file and HTTP reads](../../tests/ChunkShift.Repository.Tests/Verification/VerifiedRangeTests.cs#L459-L479) exercise real positional I/O. Changing the gap policy changes the ranges. [MIME validation](../../src/ChunkShift.Repository/Verification/MultipartRanges.cs) precedes delivery. |
| 10 | concurrency is bounded and endpoint-scoped. | [HttpRangeSource](../../src/ChunkShift.Repository/Verification/HttpRangeSource.cs) shares one origin's connection and admission state across bound packs. [Tests](../../tests/ChunkShift.Repository.Tests/Verification/HttpRangeSourceTests.cs) check the cap, decrease on throttle, gradual recovery and release on cancellation. [Publication](REPOSITORY-REMOTE-PUBLICATION-13.md) uses a separate serial lane. |
| 11 | retry classifier + zero-progress watchdog are tested. | [HTTP controls](../../tests/ChunkShift.Repository.Tests/Verification/HttpRangeSourceTests.cs) cover resets, timeouts, 429/503 and permanent failures. [Batch controls](../../tests/ChunkShift.Repository.Tests/Verification/MultipartRangeTests.cs) distinguish unsupported multipart, malformed responses and a single scoped authorization renewal. [012](../research/results/REPO-REMOTE-012-EVIDENCE-20270101-001.md) measures cancellation and stalls. |
| 12 | seekable output can complete out of network order. | [PrivateFileCanCommitOutOfOrderAtExplicitOffsets](../../tests/ChunkShift.Repository.Tests/Verification/VerifiedRangeTests.cs) checks disjoint positional writes. [File staging](../../src/ChunkShift.Repository/Verification/ManifestRestore.cs) checks extent, flushes, validates the profile on a complete file and installs without replacing a destination. |
| 13 | forward-only output memory is explicitly bounded. | [Window limits](../../src/ChunkShift.Repository/Verification/RestoreWindow.cs) and [one active window](../../src/ChunkShift.Repository/Verification/ManifestRestore.cs) cap reordering at 256 occurrences and 8 MiB. The reader waits for all verified slices before one ordered write. [Blocked sink and cancellation controls](../../tests/ChunkShift.Repository.Tests/Verification/VerifiedRangeTests.cs) cover that write. |
| 14 | remote bytes are verified before publication/output. | [Private snapshots](../../src/ChunkShift.Repository/Verification/VerifiedRangeReader.cs) undergo extent and optional proof checks, [stored CRC32C and Raw verification](../../src/ChunkShift.Repository/Verification/VerifiedPackSession.cs) or [bounded decoding and exact key verification](../../src/ChunkShift.Repository/Packs/PackDecoder.cs). [Dictionary rejection](../../tests/ChunkShift.Repository.Tests/Verification/CatalogPackSessionTests.cs) and [out-of-slice corruption](../../tests/ChunkShift.Repository.Tests/Remote/ScopedRangeRecoveryTests.cs) prevent installation. |
| 15 | no per-chunk HEAD/GET in normal large reconstruction. | [Cold binding](../../src/ChunkShift.Repository/Remote/RemotePackRanges.cs) learns a validator on the first useful GET. [Tests](../../tests/ChunkShift.Repository.Tests/Remote/ColdRangeTests.cs) forbid requests for unselected packs and cover cancellation during binding. [010](../research/results/REPO-REMOTE-010-EVIDENCE-20270101-001.md) restored 168 occurrences across two windows with four pack GETs and no HEAD or LIST. See the limits below. |

## Bounds and failure behavior

A single consumer holds one window. Parallel jobs may overlap fetch,
verification and placement inside it. Each job waits for its entire range
or batch. The stream waits for the full window. No dynamic priority is
assigned by target offset. The 8 MiB output and 8 MiB distinct
decoded limits are separate. A window admits up to 4,096 candidate locations
and 4,096 bindings including misses. A pass has 16 MiB for required plus
optional payload, 1–8 workers, at most eight parts per group and a 4 MiB
request ceiling reduced by any lower endpoint cap. Recovery can exclude
a corrupt pack and try at most two further plans. These limits apply per
window and pass. Transport retries, MIME framing, private snapshots, proof
data, decoder state and index images need separate accounting. Process RSS includes
additional memory.

An HTTP session permits 1–16 concurrent requests and 1–8 application attempts
per request. Admission is shared within that session. Callers must bound the
number of sessions. A lower-level HTTP handler can replay an early disconnect.
Each [new verified key](REPOSITORY-RECONSTRUCTION-148.md#verified-progress)
resets the watchdog once per window before output. The first wait starts
in the first reader. The longest wait is the maximum within a window.
These observations omit inter-window pauses, cache admission before
the reader and the final drain. Repeating the same key,
receiving headers or retrying a request does not count. Sources and sinks
must honor cancellation. A stream may expose a verified prefix before a
later failure. Discard incomplete results. A private file can survive a
process exit before installation. No power-loss guarantee follows.

The [first three additional cases](../../tests/ChunkShift.Repository.Tests/Remote/ScopedRangeRecoveryTests.cs)
cover two cache reopenings, with and without a CSM index, and one
cancel/retry sequence. A reopened cache still needs a receipt for a scoped
read. Full admission rejects a damaged omitted segment, then fetches it
again after repair. A 503 followed by cancellation sends no retry. A fresh
operation can retry, and a later transport-successful frame corrupted
outside the slice leaves no file. The other
[four proof cases](../../tests/ChunkShift.Repository.Tests/Verification/RangeProofBudgetTests.cs)
test zero, one byte short, exact and endpoint-limited overfetch. Only
fetched proof blocks must authenticate. A changed byte in a fetched gap
rejects the window.

## Request accounting

| Controlled input | Decision evidence |
|---|---|
| [004 protocol](../../tools/repository-verification-lab/RECONSTRUCTION.md) and [results](../research/results/REPO-REMOTE-004-EVIDENCE-20270101-001.md) | Each successful series restored the same 3,830,718-byte slice 44 times with 40 occurrences and 32 keys. On eight packs, 32 individual GETs became eight multipart GETs with 1,879 MIME bytes, or eight joined GETs with 1,600,865 extra payload bytes. A deliberate covering replica took one GET. The 16 lookup controls compare point and batch calls. One order reversal and a shared host do not establish latency percentiles. |
| [013 protocol](../../tools/repository-gap-lab/README.md) and [results](../research/results/REPO-REMOTE-013-EVIDENCE-20270101-001.md) | Reserve the union of complete frames and proof coverage, then use the smaller of remaining space and `ExtraBytes`. The inclusive `GapBytes` threshold permits a tie. A join must reduce calls after splitting at the effective request cap. For 32 sparse keys, exact reads took 32 GETs and 2 MiB. A 2 MiB allowance gave 30 GETs and 4,063,232 B. The full remainder gave 18 GETs and 15,859,712 B. A 1 MiB request cap prevented all joins. |
| [009 protocol](../../tools/repository-static-lab/README.md) and [results](../research/results/REPO-REMOTE-009-EVIDENCE-20270101-001.md) | Local nginx served 29 disjoint frames via 29 singles, four multipart calls or one join. A cold proxy could return 200. The client discarded it and remembered the downgrade. Two unsuccessful probes on the limited endpoint discarded 4,676,890 B. The [follow-up](../research/results/REPO-REMOTE-009-EVIDENCE-20270102-002.md) reproduced the cold 200 with a smaller discarded body. Count server traffic separately from accepted payload and application sends. |
| [012 protocol](../../tools/repository-progress-lab/README.md) and [results](../research/results/REPO-REMOTE-012-EVIDENCE-20270101-001.md) | Eight one-key cases, 14 observed GETs, six retries. Repeated 429 or 503 stopped at the four-second watchdog during a requested 30 s backoff. The five failures made zero sink calls. This measures a single-key stall, leaving the distribution of inter-key progress under concurrent load open. |
| [014 protocol](../../tools/repository-static-lab/SHAPED.md) and [results](../research/results/REPO-REMOTE-014-EVIDENCE-20270102-001.md) | Two short screens, 24 verified files, 380 GETs and 52,272,520 body B. Under one 8 MiB/s ceiling and at least 20 ms per GET, multipart won seven of eight restore comparisons. Singles gave earlier first verification in seven. [Timing controls](../../tests/ChunkShift.Repository.Tests/Verification/VerificationProgressTests.cs) share the watchdog event. The longest interval includes initial waiting and excludes inter-window pauses. |

**ADOPT** explicit gap budgets and opt-in multipart on compatible origins.
**DEFER** a universal price. A zero price still unions touching intervals.
No request is required per occurrence. On a fragmented layout the
default single-range policy with zero gap budget still spent 29 GETs
on 29 separate frames even without retries. A low transport cap can
force multiple requests for one frame. Greedy choice can miss a feasible
cover. [008 assumptions](../../tools/repository-cost-model/README.md) and
[results](../research/results/REPO-REMOTE-008-EVIDENCE-20270101-001.md)
show why fewer requests can cost more. The model prices 004 and the original 006. It does
not price the static server or shared-link runs.

## Provider scope and remaining M7 work

[Full admission and exact interval admission](REPOSITORY-REMOTE-METADATA-13.md)
have different authority. An independent client starts with an authenticated
expected head and freshness policy. [PinRangeAsync](../../src/ChunkShift.Repository/Remote/RemoteRangeAdmission.cs)
additionally requires a live verified publisher receipt. It fences both
ref reads and verifies the relevant direct A segments for exactly one
manifest, start and length. [Admission tests](../../tests/ChunkShift.Repository.Tests/Remote/RemoteRangeAdmissionTests.cs)
cover limits, aggregate work limits, scope, cancellation and revalidation.
A scoped positive result cannot certify absence, recover an entire
generation, authorize publication or permit deletion. Whole-pack reuse
obeys the [separate #139 contract](REPOSITORY-READER-VERIFICATION-20270101.md).

* [005 service controls](../../tools/repository-remote-lab/providers/README.md)
  ([original](../research/results/REPO-REMOTE-005-EVIDENCE-20270101-001.md),
  [updated](../research/results/REPO-REMOTE-005-EVIDENCE-20270101-002.md))
  and [006 publication](../../tools/repository-remote-lab/README.md)
  ([original](../research/results/REPO-REMOTE-006-EVIDENCE-20270101-001.md),
  [updated](../research/results/REPO-REMOTE-006-EVIDENCE-20270101-002.md))
  exercise two different races. The former releases competing conditional
  PUTs together. The latter interleaves [publication attempts](../../tools/repository-remote-lab/Program.cs#L134-L160)
  and checks retained generations. Both use the SeaweedFS S3 gateway and
  Miniflare's experimental local R2 S3 endpoint backed by workerd.
* [007 independent clients](../../tools/repository-remote-lab/COLD.md)
  ([original](../research/results/REPO-REMOTE-007-EVIDENCE-20270101-001.md),
  [integration](../research/results/REPO-REMOTE-007-EVIDENCE-20270101-002.md),
  [updated runtime](../research/results/REPO-REMOTE-007-EVIDENCE-20270101-003.md))
  read the same 917,535 payload bytes in two 4 MiB-capped GETs or
  fifteen 64 KiB-capped GETs. Twelve seed hits removed all pack GETs.
* [010 protocol](../../tools/repository-pin-screen/README.md) and
  [results](../research/results/REPO-REMOTE-010-EVIDENCE-20270101-001.md)
  distinguish metadata from payload. On a 52-segment fixture the
  12,582,802-byte restore used 59 cold full or 51 cold scoped metadata
  GETs, two warm ref GETs and the same four pack GETs. The 59 distinct
  keys required 115 window-local reads.
* [011 scoped service protocol](../../tools/repository-remote-range-lab/README.md)
  ([original](../research/results/REPO-REMOTE-011-EVIDENCE-20270101-001.md),
  [updated](../research/results/REPO-REMOTE-011-EVIDENCE-20270101-002.md))
  verifies 257 bytes at offset 13 on both local services, rejects stale
  receipts and resumes under a new one. Cold metadata fell from 4,020
  to 2,424 B. Both paths still needed a 151,071-byte frame.

**ADOPT** these local controls. **DEFER** hosted deployment. Qualify actual
CDN cache behavior, S3-compatible endpoints and Cloudflare R2 separately
under #13. Check authorization, conditional writes, retention, consistency,
timeouts, throttling and wire amplification with representative workloads.
Local clocks, loopback and emulated services cannot establish those
properties. Storage-specific NVMe, NAS, WAN and cost measurements remain
open. Use [the publication prerequisites](REPOSITORY-REMOTE-PUBLICATION-13.md)
before permitting writes.

## Optional execution experiments

* **E1 · DEFER** automatic vectored I/O. [Protocol](../../tools/repository-local-ranges/README.md)
  and [Linux trace](../research/results/REPO-REMOTE-001-EVIDENCE-20270101-001.md)
  distinguish scatter at one offset from disjoint reads. Eight islands
  needed eight `preadv` calls. A single `pwritev` avoided a 212,766-byte
  assembly copy. The [three-host comparison](../research/results/REPO-REMOTE-001-EVIDENCE-20270101-002.md)
  found opposite gather results on Linux and Windows. Contiguous reads
  won all 21 median comparisons against vectored reads. Representative
  devices and native traces on each platform remain necessary for selection.
* **E2 · DEFER** automatic proof caching. The [experiment](../../tools/repository-verification-lab/RESTORE.md)
  and [results](../research/results/REPO-REMOTE-002-EVIDENCE-20270101-001.md)
  cover 16, 64, 256 and 1,024 KiB blocks. Even 16 KiB added 34% sparse
  payload. The optional [outboard](../../src/ChunkShift.Repository/Verification/RangeOutboard.cs)
  needs an independently trusted root. Without one use normal frame
  verification, or fail closed when proofs are required.
* **E3 · DEFER** automatic clone and sparse output. [Protocol](../../tools/repository-sparse-lab/README.md)
  and [results](../research/results/REPO-REMOTE-003-EVIDENCE-20270101-001.md)
  report four unsupported clone attempts with correct dense fallback,
  524,288 allocated bytes saved by fresh sparse output and 21 process
  interruption checks. Successful cloning and subsequent shared-extent
  writes still require a capable filesystem.

The [experiment index](../research/EXPERIMENT-INDEX.md) retains the
[batch lookup](../research/results/REPO-INDEX-005-EVIDENCE-20261230-006.md),
[placement](../research/results/REPO-LOC-001-EVIDENCE-20261227-001.md)
and [verification](../research/results/REPO-VERIFY-002-EVIDENCE-20270101-002.md)
controls. [Delta A0](../research/results/REPO-DELTA-001-A0-EVIDENCE-20261227-001.md)
is historical research under #151. Its record lacks a RunId and contributes
no decision data here. This review introduces no new measurement.
