# ChunkShift ecosystem expansion roadmap — 2026-12-08

Status: **PLANNED RESEARCH / CONDITIONAL PACKAGE CANDIDATES**.
Baseline: engineering main @ 0d3dc9678f7590fbdb05e36f366dbc76b16c4b4c.
Sources reviewed: 2026-12-08. This is sequencing and research intent, not an
accepted RFC, API freeze, dependency adoption, production qualification or release authorization.

## 1. Authority and scope

[RFC-0001](RFC-0001-target-architecture-2026.md),
[RFC-0002](RFC-0002-embedded-sdk-aspnet-core.md),
[RFC-0004](RFC-0004-core-0.1-deferred-product-concerns.md) and
[RFC-0006](RFC-0006-patching-distribution-trust-boundary.md) remain normative.
[PLAN](../../PLAN.md), [program roadmap](../../ROADMAP.md) and
[Repository execution](REPOSITORY-EXECUTION-ROADMAP-20261125.md) retain their
existing critical path. No new dependency on a future package is introduced.
R1-C.3c.6c.8e (#593) is pending independent acceptance; no change to its gates.
Authority NONE / ACK UNKNOWN / Production DEFER remain unchanged for R1-C.
No production witness, updater, signing authority or protected rollback floor
is selected here. RFC-0006 explicitly defers first-party trust/updater
implementation; reopening it requires a named consumer, a new accepted RFC,
separately versioned contracts and adversarial evidence. #184 first-release
tree extensions were deferred, not approved by issue closure.

Product purpose: embedded content transformation, immutable content storage,
large artifact/game/desktop distribution and verified application-owned
updates. Not a generic backup/sync platform, universal package manager,
remote execution service, filesystem driver suite or proprietary CDN protocol.
Keep Core/Patching independent of Repository, network, DI, trust and host SDKs.
CSM/CSP v1, persisted identity and published APIs unchanged. Release handoff
remains engineering -> publication, never publish here.

## 2. Candidate inventory and dependency order

| Package / capability | Disposition | Entry gate |
| --- | --- | --- |
| ChunkShift / ChunkShift.Patching | RETAIN shipped boundary | Normal compatibility and evidence gates |
| ChunkShift.Repository | ACTIVE M5–M6 | #10/#11/#12 and current R1-C gates |
| ChunkShift.Repository.S3 | PLANNED M7 | #13/#134/#148 and applicable #139/#145/#147; real provider qualification |
| ChunkShift.AspNetCore | CONDITIONAL #18/M4A | Demonstrate reusable behavior beyond standard typed ASP.NET endpoints; may precede M7, no Repository dependency required |
| ChunkShift.Updater | PRIORITY RESEARCH, package DEFER | Named consumers, new RFC reopening #184/RFC-0006, qualified host trust and publisher |
| ChunkShift.Cache | PRIORITY RESEARCH, extraction DEFER | #139/#145/#147/#148; shared verified cache semantics and measured reuse |
| ChunkShift.Trust | CONDITIONAL INTEGRATION RESEARCH, package DEFER | RFC-0006 reopening; maintained external trust client and explicit host-owned roots/state |
| ChunkShift.Delta | RESEARCH ONLY, extraction DEFER | Existing Patching research and REPO-DELTA-001; named non-Patching consumer, measurable standalone value |
| ChunkShift.VirtualFileSystem | EXPLORATORY, package DEFER | Stable pinned read views, verified ranges/cache, real read-only workload; new RFC |
| ChunkShift.Repository.Azure / ChunkShift.Repository.Gcs | DEMAND-GATED DEFER | M7 reference backend, real consumer and provider-specific tests |
| ChunkShift.Cli | Engineering integration/diagnostic tool | Separate existing publication gate; no new publication commitment |

Names of unapproved packages are placeholders. The capability may stay
internal, in samples, or be REJECTed as a standalone package.
No new public interface family to make the graph look symmetrical.
Proposed post-M7 research phases (not new numbered release milestones):
E0 = named consumers and problem baselines; E1 = read/cache and remote
composition; E2 = external authorization + staged update pilot; E3 =
conditional extraction; E4 = lazy read and additional providers on demand.
#18 and consumer discovery can proceed independently without blocking R1-C.
No time/effort allocation or release dates committed.

## 3. M7 remote distribution and S3

Build the transport-neutral #148 planner inside the existing boundary first:
logical range -> exact occurrence mapping -> unique fetch requirements ->
BatchLocate -> source/pack selection -> coalesced ranges -> bounded execution
-> decode and exact ChunkId verification -> assembly. HTTP/static CDN is a
read path, not a mutable remote publication authority. No per-chunk HEAD/GET
default; no special server required. Add a dedicated S3 SDK adapter only after
the concrete substitution is shown, keeping SDK dependencies outside Core.
Prefer maintained provider SDK; test selected version, credentials lifecycle,
NativeAOT/trim and cancellation. Treat ETag/version as opaque transport
validator, not ChunkId or whole-PackDigest. Verify Content-Range, exact bytes,
range/encoding/length bounds, object version consistency, malformed 206/416
and ignored Range (bounded fallback). Do not infer full-pack integrity from
a partial response.

Immutable uploads first (conditional create, compare exact identity on
collision); conditional ref update last, with operation-specific unknown
outcome reconciliation, no blind retry or hedging of mutations. Conditional
multipart completion must be verified separately from upload initiation.
Classify 409/412, 429/503, auth, integrity, timeouts, cancel and unknown outcomes;
cap attempts, total deadline, in-flight bytes, endpoint concurrency and
verified-zero-progress interval. Prevent nested SDK/retry amplification.
Keep credentials least-privileged, separate read/publish/delete permissions,
abort abandoned multipart safely; LIST only for repair. Retention and
stale-writer enforcement require provider evidence, not merely CAS.
Test real AWS S3 or selected S3-compatible service, R2 and static HTTP/CDN;
local emulator useful but not proof of provider behavior. Record request/byte
amplification, p50/p95/p99, cost assumptions, throughput and failure traces.
No claim of provider independence or physical durability from API success.

## 4. Cache: derived, verified and disposable

Start as internal verified local source for #148, not a second Repository.
Cache key binds exact HashSuite/ChunkId/raw length (and physical identity/
encoding/dictionary context for encoded entries). Never infer verification
from filename or unrelated previous copy. Verify before admission; verify on
read unless #139 explicitly qualifies the exact immutable handle/context.
Use bounded byte quotas including in-flight/temp reservations; single-flight
per key with failure/cancel convergence, reader pins, bounded admission,
eviction and crash rebuild. Metadata may be disposable SQLite/index files,
never authority or protected high-water. Prefer simple byte-weighted LRU
baseline; evaluate segmented LRU/TinyLFU or cost-aware admission only against
real traces (small hot chunks, sequential scan pollution, skew, cold/warm
updates). Separate tenant/trust namespace and permissions; do not expose
cross-tenant existence or dedup side channels. Avoid mandatory global daemon,
cross-user sharing, encryption assumptions or generic distributed cache API.
Gates: exact hits/misses/corruption distinction, bounded RSS/disk/high-water,
pinned eviction denial, multi-process races, orphan cleanup and no verified
output regression. Compare against direct seed reuse and Repository-backed
cache. Extract only if at least two concrete use cases require same boundary.

## 5. Updater: content orchestration, not a replacement installer

High-value target: large game/application version trees with reusable bytes
across versions, and desktop release distribution. Baselines: full download,
per-file CSP, bounded delta chains, direct-to-target CSP, Repository
multi-source reconstruction, established installer/tool integration. Compare
total bytes, requests, time to verified target, apply CPU/RSS, peak additional
disk, interrupted resume waste and failure recovery, not just patch size.
Prefer exact verified seed/cache/remote reuse; source selection and fallbacks
must stay within authorized release plan. Delta-chain depth and aggregate
cost bounded, no mandatory intermediate installed versions.

Reopen #184 for canonical tree/update-set identity and OS publisher semantics:
normalized path encoding with collision rules, file kinds, modes, links,
empty dirs, path escapes, reparse points, case/Unicode aliases and platform
limits. Start with per-file CSP and a detached host-owned release descriptor;
no new CSM/CSP field. A maintained external trust client authenticates exact
physical artifact length/digest, expected base/target and channel/version
policy before use as authority; host owns bootstrap, trusted time, downgrade,
offline policy and independent rollback state when required. An adapter must
not accept a caller-supplied boolean as cryptographic proof.

Private staging on qualified volume, complete target verification, explicit
publish/reconcile state machine, generation pinning and retention. Keep user
data separate; never modify only valid base in place. Process/file locks,
cross-volume moves, symlink/reparse races, full disk, access denied, crash
before/after publication and unknown outcomes need platform-specific gates.
Distinguish installation rollback (availability) from unauthorized security
downgrade. Health check/relaunch is host policy, not automatic permission to
downgrade. No universal atomic directory swap or power-loss claim. Host
controls elevation, code signing, launch and installer integration; no bundled
GUI, auto-elevation, daemon, driver or updater self-replacement initially.
Gate: named game/desktop consumers, reproducible representative >RAM workload,
fault matrix Windows/Linux, exact tree verification, meaningful comparison
with existing installer and no trust boundary regression. If a library adds
nothing beyond sample integration, do not extract it.

## 6. Trust: external authorization integration

RFC-0006 selects host-owned TUF-compatible trust for authenticated delivery,
not first-party cryptography. TUF 1.0.37 (2026-10-08) is reference; choose and
qualify a maintained interoperable implementation and POUF only in a new RFC.
Root/targets/snapshot/timestamp verification, threshold/key rotation,
expiry, target hash/length, rollback/freeze/mix-and-match and bounded
metadata parsing belong to that external protocol. Initial roots, policy,
time and durable trusted client state are host-owned. A valid signature,
provenance attestation or transparency inclusion is not current authorization.
Sigstore/in-toto/SLSA can supply build provenance policy inputs, not replace
TUF/installation or prove locally protected state.

Repository witnesses address a different boundary (checkpoint/commitment
continuity). Keep their authority separate from release authorization.
R1-C evidence is lab-only; Merkle consistency, C2SP witness cosigning,
quorum intersection, external deployment and resource-side fencing must
retain independent qualification and explicit joint-rollback nonclaims.
No new signing service, key format, protected counter, generic ITrustProvider,
or public crypto package. Test malformed/canonical encodings, wrong scope,
wrong policy, stale metadata, key compromise/rotation, expiry, lost reply,
split view and complete rollback negative controls; reject on unknown trust.
Extraction only after real host integration demonstrates a reusable narrow
adapter with independently reviewed trust inputs; consider no package.

## 7. ASP.NET Core

Follow #18, RFC-0002; ordinary static files/typed Minimal API first.
Candidate value: exact immutable artifact resolver, range/conditional handling,
bounded streaming, cancellation, ownership, authorization/rate-limit endpoint
metadata and separate immutable vs mutable cache rules. No hidden DI/service
locator, assembly scan, custom auth or bespoke chunk endpoint. Do not claim
Range on a nonseekable stream or use logical ManifestId as physical strong ETag.
Use RFC 9110 and HTTP caching semantics; distinguish authenticated/private
content from public immutable CDN assets. Test 200/206/304/416, HEAD,
If-Range/If-Match, aborted/slow consumers, malformed ranges and cache isolation.
.NET 10 LTS baseline; .NET 11 STS compatibility lane when justified; do not
force migration or remove shipped targets in this roadmap. AOT/trim clean
consumer with real streaming. Reject package if conventional host code suffices.

## 8. Delta research

Use existing Patching labs and REPO-DELTA-001, not a parallel competing CSP
implementation. Compare xdelta/VCDIFF (RFC 3284), HDiffPatch, bsdiff-class,
zstd dictionary/prefix and exact CDC reuse on source-locked executable,
compressed, moved/renamed, sparse and adversarial workloads. Bound base search,
decoder window/output, CPU/memory, work amplification, dictionary and base
dependency lifetimes. Exact decoded bytes and expected identity; hostile
parsers, independent decoder, truncation/fuzz/mutation and >RAM tests.
Separate transport delta from physical Repository encoding; one-hop storage
research only until recovery/GC/locality costs justify it. No delta chains in
Pack v1 by default, no CSP revision or new dependency by this roadmap.
Extraction needs a standalone consumer and evidence superior to existing
Patching or an established codec; otherwise retain internal primitives.

## 9. Virtual file access

E4, only after pinned CatalogGeneration and #134/#148 verified ranges.
First expose internal read-only seekable/RandomAccess view, then a sample
prefetch/hydration layer, then consider OS adapters separately. Compare
eager reconstruction, bounded lazy reads and trace-driven prefetch (Nydus,
eStargz). No writable overlay, generic sync, kernel driver or game execution
guarantee initially. Windows ProjFS targets fast stores; Cloud Files API may
fit slow hydration but is not a drop-in generic VFS. Linux FUSE has distinct
page-cache/direct-I/O/mmap semantics. Test exact EOF/offsets, overlapping
reads, version pinning, offline failure, request cancellation, backpressure,
cache eviction, stale/changed remote objects and mmap/execute behavior before
any claim. Fail explicitly on unavailable/corrupt data, never substitute zeros.
Measure time-to-first-byte/use, p95/p99 read stalls, bytes fetched and
prefetch waste, peak memory/disk, warm/cold random and sequential reads.
No mount API/package unless a real read-only consumer benefits; no special
support for anti-cheat/protected titles without explicit compatibility evidence.

## 10. Additional cloud adapters and CLI

Azure uses provider ETag/conditional semantics; GCS generation and
metageneration preconditions are distinct from S3 ETags. Qualify per backend,
not a lowest-common-denominator facade. Repeat M7 tests for condition
enforcement, unknown outcome, versioned read, multipart/resumable cleanup,
retention and authorization. Demand gate: named consumer, real service test
access and measurable value over S3 or static delivery. No provider SDK in Core.
CLI remains engineering integration/diagnostics: inspect/verify, dry-run plans,
exact failure classes, structured bounded diagnostics, repair/rebuild only
under explicit scope. No destructive default, credential leakage or automatic
release from engineering repository.

## 11. Shared promotion and stop gates

Every candidate: issue + owner/consumer and threat model -> preregister
baseline, bounds and decision thresholds -> narrow private prototype ->
independent oracle and failure/negative controls -> source-locked real
corpus and raw evidence -> exact-head applicable hosted gates -> accepted
RFC for public/security/persisted boundary -> clean consumer/API review and
AOT/trim/compatibility -> publication handoff if accepted.
Linux x64/ARM64 and Windows coverage according to capability; real OS/provider
tests distinct from models. Pin dependencies/versions and evidence identities,
record provenance, license and vulnerability review; opt-in diagnostics with
no secret/path/key leakage. Use .NET runtime-supported primitives first.
Avoid duplicate scheduler, cache, parser and trust authority implementations.
ADOPT / DEFER / REJECT explicitly, no schedule-driven automatic promotion.
Stop if a sample or existing library suffices, gates cannot be reproduced,
security assumptions lack infrastructure, or gains fail preregistered rules.
Current Repository execution and prior CI gates are unaffected.

## 12. External design references (reviewed 2026-12-08)

Versioned normative references where possible; mutable docs are design inputs,
not source-locked experiment evidence. Re-pin actual implementations for labs.
No external results are claimed as ChunkShift performance or qualification.

- [TUF specification 1.0.37, 2026-10-08](https://theupdateframework.github.io/specification/latest/)
- [RFC 9162](https://www.rfc-editor.org/rfc/rfc9162.html), [C2SP witness v1.1.0](https://c2sp.org/tlog-witness@v1.1.0)
- [Sigstore threat model](https://github.com/sigstore/docs/blob/main/content/en/about/threat-model.md), [SLSA v1.2](https://slsa.dev/spec/v1.2/)
- [Velopack integration](https://docs.velopack.io/integrating/overview), [deltas](https://docs.velopack.io/packaging/deltas), [OSTree deployments](https://ostreedev.github.io/ostree/deployment/)
- [AWS conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html), [multipart integrity](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity-upload.html)
- [R2 conditional operations](https://developers.cloudflare.com/r2/api/s3/conditional-operations/), [consistency (2026-11-10)](https://developers.cloudflare.com/r2/reference/consistency/), [S3 capability matrix](https://developers.cloudflare.com/r2/api/s3/api/)
- [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html), [.NET HTTP resilience](https://learn.microsoft.com/en-us/dotnet/core/resilience/http-resilience), [.NET lifecycle](https://learn.microsoft.com/en-us/lifecycle/products/microsoft-net-and-net-core)
- [ASP.NET Core static files](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/static-files?view=aspnetcore-10.0), [NativeAOT](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/native-aot?view=aspnetcore-10.0)
- [Bazel remote cache](https://bazel.build/remote/caching)
- [RFC 3284 VCDIFF](https://www.rfc-editor.org/info/rfc3284/), [xdelta](https://jmacd.github.io/xdelta/), [HDiffPatch releases](https://github.com/sisong/HDiffPatch/releases)
- [Nydus](https://github.com/containerd/nydus-snapshotter), [eStargz](https://github.com/containerd/stargz-snapshotter/blob/main/docs/estargz.md)
- [Windows ProjFS](https://learn.microsoft.com/en-us/windows/win32/projfs/projected-file-system), [Cloud Files API](https://learn.microsoft.com/en-us/windows/win32/cfapi/cloud-files-api-portal), [Linux FUSE I/O](https://kernel.org/doc/html/latest/filesystems/fuse/fuse-io.html)
- [Azure concurrency](https://learn.microsoft.com/en-us/azure/storage/blobs/concurrency-manage), [GCS preconditions](https://docs.cloud.google.com/storage/docs/request-preconditions)
