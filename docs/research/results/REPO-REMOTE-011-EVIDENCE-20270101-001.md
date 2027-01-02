# Exact remote reads from a live publication receipt

**REPO-REMOTE-011/EVIDENCE-20270101-001** · Refs #13, #148 · 2027-01-01 · **ADOPT the local interoperability test**

[Protocol and reproduction](../../../tools/repository-remote-range-lab/README.md) ·
[Admission contract](../../architecture/REPOSITORY-REMOTE-METADATA-13.md#one-exact-range-after-verified-publication) ·
[Full publisher control](REPO-REMOTE-006-EVIDENCE-20270101-001.md) ·
[Independent full clients](REPO-REMOTE-007-EVIDENCE-20270101-001.md)

## Question and rule

Can a verified publisher reuse its live receipt for one exact byte range on both local
services, fail closed on a ref change and resume from a newly verified publication?
Require all checks in the [frozen protocol](../../../tools/repository-remote-range-lab/README.md#frozen-protocol)
on both services and equality of all non-timing counters. Adopt only the local test on
success. Incomplete evidence defers the decision. A reproducible correctness failure
rejects that profile. No latency threshold applies.

## Run

[REPO-REMOTE-011/RUN-20270101-001-d4e83ea-linux-x64](data/REPO-REMOTE-011-20270101-001/receipt-range.json)
ran from 22:52:07.745526 to 22:52:28.553660 UTC on a clean tree. One pair, no
excluded runs, no application retries. Each service had one private, disposable
directory and one managed process. SeaweedFS mini 4.60 ran first, then Miniflare
5.20261217.1 with workerd 1.20261217.1. All requests used literal loopback and
ephemeral local credentials. The process retained its own publication receipts.

| Input | Value |
|---|---|
| Protocol commit | `5e174ec08e3ca52af3d1a46753b061bebd8d2460` |
| Measured commit | `d4e83ea2a03598a8b3a6bf454c216a5a28052a46` |
| Definition SHA-256, 182 files | `e5c8178f64b9dca93616c294f26fa165ed7e352553be2aa39a3d22f29bec6ed1` |
| Provider definition SHA-256, 11 files | `996e11ea4046b04254a014218fa4eef446fd9f114a94a65b1498bd9953c3fe63` |
| Synthetic content SHA-256 | `bf183d74979d35c75ecad41d0058f094ccf982125812be59838e2e0fdfea0d1e` |
| Raw JSON SHA-256 | `58cbaa48e1e00a307aa50d1c86c1c73cff1c8c6a0d8bca58aecbd02da3b52bfe` |

Debian 13, Linux 6.18.64 x64, AMD EPYC 9V74, affinity CPU 1, one managed logical
CPU, SDK 11.0.101, .NET 10.0.16 Release JIT, CPython 3.12.14, botocore 1.45.11
and Node.js 24.22.3. The [commands](../../../tools/repository-remote-range-lab/README.md#reproduction)
used sequence 1, cached dependencies and offline restore. The record pins both service
binaries, the three measured assemblies, `local-receipt-range-v1` and each timer.
Other builds and tests shared the host. One-minute load averages at the launch
wrapper boundaries were 13.21 and 14.93. Wall time was 20.808 s for the recorded
pair. Single observations with shared load and fixed order cannot rank speed.

## Byte and request ledgers

Both services agreed on all 18 result rows and the 110 grants over 17 ordered phases
per service, excluding elapsed times. The source was the 524,365-byte first input
from 006. One Raw pack held six distinct SHA-256 chunks. One indexed CSM described
the full source. A second forward-only CSM referenced the same first chunk. The
layout deliberately isolated every key in its own direct A segment.

| Admission for offset 13, length 257 | Immutable hits / GETs | Ref GETs | GIC + GIX bytes | Metadata body bytes | Including one useful pack GET |
|---|---:|---:|---:|---:|---:|
| Full G1, empty 16-file cache | 0 / 11 | 2 | 2,172 | 4,020 | 155,091 |
| Exact G1, empty five-file cache | 0 / 5 | 2 | 1,002 | 2,424 | 153,495 |
| Exact G1, reopened with replay receipt | 5 / 0 | 2 | 0 | 256 | 151,327 |
| Exact G2 after invalidation and clearing | 0 / 5 | 2 | 1,002 | 2,424 | 153,495 |

All caches used an 8 MiB disk limit. A cold exact admission retained the whole
192-byte generation, 328-byte root, 768-byte catalog, 646-byte selected CSM and
one 234-byte GIX. It omitted five GIXs and the other 426-byte CSM. The two
128-byte ref checks remain mandatory. The resulting 1,596-byte saving represents
39.7% of cold metadata. Including one useful pack GET the saving is 1.03%.
Each restore fetched the entire 151,071-byte first frame at pack offset 64 and
delivered the requested 257 bytes, about 588 payload bytes per output byte.
The metadata cache stores no pack payload. No bootstrap HEAD, one-byte probe or
outboard proof was needed.

G1 publication created all 12 immutable objects and verified 528,657 body bytes.
Idempotent replay reverified all 12 with zero writes. Rebuilding the index changed
the namespace. G2 created eight objects, retained both manifests, the root and pack,
and verified the complete 528,657 bytes again. The table excludes the publication
cost, HTTP framing, failed controls and local disk reads. The application grant
counts describe authorized operations, independently of any internal transport
or service work.

## Failure controls and proof boundary

* Four invalid receipt or ref combinations failed before authorization. A shifted
  start, shorter length and other manifest failed without binding a pack, emitting
  bytes or installing a file.
* A deliberately wrong pack version yielded HTTP 412 on one permanent attempt
  with zero accepted body bytes and no installed file.
* During G1 admission, a real G2 publisher completed between the five immutable
  GETs and the final G1 ref authorization. The admission failed and released its
  pins. After clearing, the stale G1 receipt failed on the first ref GET. Ref
  failures are recorded at the metadata boundary without inferring an HTTP status.
  The new G2 receipt restored the range after removal of the local writer tree.
* The [independent oracle](../../../tools/repository-remote-range-lab/scope.py)
  regenerated source bytes, checked the CSM chunk keys, direct A offsets and
  lengths, matched cached files to grants and compared every output byte. The
  [offline controls](../../../tools/repository-remote-range-lab/test_scope.py)
  exercise counter changes, request budgets and the sanitized result channel.

Keep direct A, Fixed24 and defaults unchanged. This test covers a positive,
in-process, single-receipt read under retained history. Independent readers still
require full admission. The result cannot establish existence or completeness of
unrequested remote objects, grant writer authority or justify deletion. It cannot
predict savings with overlapping segments or qualify hosted S3, R2, WAN, CDN,
credential renewal, durability, other architectures, NativeAOT or production scale.
