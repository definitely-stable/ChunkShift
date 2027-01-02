# Repository distribution qualification

**2027-01-02 · [#13](https://github.com/definitely-stable/ChunkShift/issues/13) · M7 remains open**

**ADOPT** the internal verified restore path and conditional publication
tests on the specified fixtures. **DEFER** hosted deployment, automatic
selection of a transport or cost policy, and public provider interfaces.
**REJECT** inferring provider guarantees from a local emulator or
accepting a full-body 200 as evidence of a requested range.

The [generation review](REPOSITORY-GENERATION-QUALIFICATION-11.md)
and [collection contract](REPOSITORY-COLLECTION-147.md) define local
authority. Distribution adds a second commit point. An independent party
supplies a trusted expected head and a freshness policy. An ETag is a
transport validator. The repository still requires physical checks and
full logical identities. Direct A, Fixed24, CSM and CSP are unchanged.

## Exit criteria

The rows follow the M7 issue in order. All measurements refer to the
source revisions in the linked records. A check on one test origin
does not transfer authority to another deployment.

| # | Gate | Current evidence and limit |
|---:|---|---|
| 1 | Logical range plan | [#134](CSM-LOGICAL-RANGES-134.md) supplies ordered, bounded slices from forward input or a checked BIDX. |
| 2 | Reconstruction | [#148 acceptance](REPOSITORY-RECONSTRUCTION-QUALIFICATION-148.md#acceptance) covers all 15 internal criteria, including input failure classes, bounded stream reordering and request grouping for dense layouts. |
| 3 | Normal lookup | [Independent readers](../research/results/REPO-REMOTE-007-EVIDENCE-20270101-003.md) restored 917,535 B in two pack GETs with a 4 MiB cap. Twelve verified seed hits needed none. No routine HEAD, LIST or request per occurrence. The [fragmented fixture](../research/results/REPO-REMOTE-009-EVIDENCE-20270102-002.md) still took 29 GETs for 29 frames under the default zero-gap policy. A small cap can require more calls. |
| 4 | Immutable cache | [Admission](REPOSITORY-REMOTE-METADATA-13.md#immutable-objects-and-validation) rechecks bytes on load and on reuse. Ref GETs stay outside the immutable cache. [Scoped reads](../research/results/REPO-REMOTE-011-EVIDENCE-20270101-002.md) require a live receipt and exactly one permitted interval. |
| 5 | Batch lookup | [CatalogRangeReader](../../src/ChunkShift.Repository/Verification/CatalogRangeReader.cs) sends distinct unsatisfied keys to [direct A](REPOSITORY-GLOBAL-INDEX-QUALIFICATION-145.md) before selecting packs. |
| 6 | Placement | [Locality](REPOSITORY-LOCALITY-146.md) and [44 restores](../research/results/REPO-REMOTE-004-EVIDENCE-20270101-001.md) compare first eligible, greedy coverage, a covering replica and local preference. Ingest does not automatically duplicate content. |
| 7 | Neutral plan | [PackFetchPlan](../../src/ChunkShift.Repository/Verification/PackFetchPlan.cs) records disjoint ranges and frames. Jobs bind endpoint capabilities separately. No URL, token or open handle is persisted. |
| 8 | Coalescing | [Gap budget](../research/results/REPO-REMOTE-013-EVIDENCE-20270101-001.md) reserves mandatory reads across packs first. [Shared-link results](../research/results/REPO-REMOTE-014-EVIDENCE-20270102-001.md) show that first-key latency and file completion favor different plans. |
| 9 | Concurrency | [HTTP session](../../src/ChunkShift.Repository/Verification/HttpRangeSource.cs) shares a bounded controller across its packs. Throttling and timeouts reduce admission. Publication is serial. Callers must bound the number of sessions. |
| 10 | Retry and progress | [Eight fault cases](../research/results/REPO-REMOTE-012-EVIDENCE-20270101-001.md) include repeated 429 and 503, cancellation and corrupt input. Only a new verified key resets the [window timer](REPOSITORY-RECONSTRUCTION-148.md#verified-progress). Stalls before a window and in a noncooperative sink need separate limits. |
| 11 | Verification | [Reader](../../src/ChunkShift.Repository/Verification/VerifiedRangeReader.cs), [stored-frame checks](../../src/ChunkShift.Repository/Verification/VerifiedPackSession.cs) and [publisher preflight](../../src/ChunkShift.Repository/Remote/PublicationContent.cs) enforce verified output and publication. Partial reads cannot certify an entire pack. |
| 12 | Provider matrix | **Open.** Static nginx, its caching proxy, SeaweedFS and Miniflare passed the scoped checks below. There is no live R2 or hosted CDN result. Capabilities and traffic must be measured on each intended endpoint. |
| 13 | Protocol | Standard GET, Range and conditional PUT are sufficient on the tested services. A caller supplies trusted heads and [scoped authorization](../../src/ChunkShift.Repository/Remote/RemoteGrant.cs). No dedicated ChunkShift server is required. |

## Service boundary

| Fixture | Verified behavior | Deployment limit |
|---|---|---|
| nginx 1.26.3, direct | [Static recheck](../research/results/REPO-REMOTE-009-EVIDENCE-20270102-002.md) restored 29 disjoint frames in 29 singles, one joined GET or four multipart GETs. | Read-only. A service restricted to one range answered multipart probes with 200. Client disposal can still cost two full response bodies. |
| nginx caching reverse proxy | A cold MISS returned 200 while an overlapping 206 succeeded. Existing readers downgraded. New readers could use four multipart GETs against primed immutable data. Both ref reads remained uncached. | Read-only. Establish the behavior of each edge and origin separately, including cold fills, transformations and stale refs. |
| SeaweedFS mini 4.60 | [Service checks](../research/results/REPO-REMOTE-005-EVIDENCE-20270101-002.md) released competing conditional PUTs together on a loopback S3-compatible service. [Publication](../research/results/REPO-REMOTE-006-EVIDENCE-20270101-002.md) installed two generations and checked interleaved publishers and stale readers. | The fixture retained its complete history. No multi-region or AWS S3 guarantee follows. |
| Miniflare 5.20261217.1 and workerd | The experimental local R2 S3 endpoint passed the same conditional publication and fresh-process checks. [Interval reads](../research/results/REPO-REMOTE-011-EVIDENCE-20270101-002.md) fenced both refs, rejected stale receipts and admitted a new generation. | This verifies the emulator on loopback. Live Cloudflare R2, its S3 endpoint and any CDN in front need independent qualification. |

The [52-segment comparison](../research/results/REPO-REMOTE-010-EVIDENCE-20270101-001.md)
shows why metadata needs separate accounting. For a one-byte slice, full
admission needed 59 metadata GETs and 32,838 B, scoped admission seven
and 13,550 B. The payload remained 80,421 B. On an independent reader
without a publisher receipt, budget for full admission. A scoped hit
cannot prove absence, grant collection authority or replace a scrub.

The [cost model](../research/results/REPO-REMOTE-008-EVIDENCE-20270101-001.md)
prices response bodies, GETs and PUTs in 004 and the original 006
under two stated assumptions.
Replace those rates and include cache fills, failed probes, retransmits,
storage duration and applicable charges before estimating a deployment.
No provider bills or WAN latency estimates were collected here.

## Failure coverage and decision to enable writes

[Transport cases](../../tests/ChunkShift.Repository.Tests/Verification/HttpRangeSourceTests.cs)
and [multipart cases](../../tests/ChunkShift.Repository.Tests/Verification/MultipartRangeTests.cs)
cover truncation, ignored ranges, stale validators, malformed parts,
throttling, authorization renewal and cancellation. [Binding cancellation](../../tests/ChunkShift.Repository.Tests/Remote/ColdRangeTests.cs#L229)
leaves no scheduled pack GET. A [dictionary-bearing frame](../../tests/ChunkShift.Repository.Tests/Verification/CatalogPackSessionTests.cs#L567)
with a consistent stored checksum is rejected before use. [Reopening](../../tests/ChunkShift.Repository.Tests/Remote/ScopedRangeRecoveryTests.cs)
still requires cache and receipt checks. A failed whole-file restore cannot
replace a destination. A stream can already have emitted a verified prefix.

[Publication tests](../../tests/ChunkShift.Repository.Tests/Remote/RemotePublicationTests.cs)
exercise interrupted uploads, competing writers, lost acknowledgements
and superseding commits. Use [reconciliation](REPOSITORY-REMOTE-PUBLICATION-13.md#recovery)
after ambiguity. Publication installs immutable dependencies before a
conditional ref update. Reclamation is separate. This protocol retains
all remote history and issues no delete.

Before enabling a deployment, apply the
[publication prerequisites](REPOSITORY-REMOTE-PUBLICATION-13.md#deployment-prerequisites)
to an authorized, isolated test namespace.

1. Record service, version, region, cache rules, authorization scope,
   quota and freshness policy. Keep credentials and signed URLs out of
   evidence. Start a cold client without shared publisher files.
2. Repeat singles, joined and multipart reads on cold and warm caches.
   Record status and range headers, validators, requests at each layer,
   discarded bytes, response bodies, logical bytes, verified waits and
   end-to-end file completion. Exercise cancellation and partial transfer.
3. For write-capable origins, verify conditional create, two competing
   ref updates with exactly one winner, stale precondition failure,
   restart after interruption and loss of acknowledgement. Require
   read-after-write visibility of every dependency. A reader pinned to
   the previous generation must still be able to finish.
4. Retain all attempts and the [research identifiers](../research/README.md)
   with source hashes, limits and service receipts. Keep an unqualified
   endpoint read-only. Disable it entirely if its responses cannot be
   verified under the read contract.
