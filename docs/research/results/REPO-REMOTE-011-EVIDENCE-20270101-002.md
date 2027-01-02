# Exact receipt reads after the local provider update

**REPO-REMOTE-011/EVIDENCE-20270101-002** · 2027-01-01 · Refs #13, #148 · PR #681

[Original 001 result](REPO-REMOTE-011-EVIDENCE-20270101-001.md) ·
[Frozen workload](../../../tools/repository-remote-range-lab/README.md#frozen-protocol) ·
[Runtime lock](../../../tools/repository-remote-lab/providers/README.md#lab-runtime-update) ·
[Admission contract](../../architecture/REPOSITORY-REMOTE-METADATA-13.md#one-exact-range-after-verified-publication)

## Question and decision rule

Do the exact-range controls and observed bytes survive replacement of the
local provider runtime? Accept the local check only if each provider passes
the existing 011 publication, receipt, authorization, scope, range and movement
controls. Keep every failure. Compare both providers and the previous 001
record on the complete grants and every non-timing column. A missing result
defers the decision. Reject a repeatable correctness failure. No performance
threshold applies.

## Source and launch

Run `REPO-REMOTE-011/RUN-20270101-002-8acb6fe-linux-x64`
[records the complete observations](data/REPO-REMOTE-011-20270101-002/receipt-range.json).
The isolated measured source pins the provider subtree of
`b5d556ce0a80ffe056a99b615fb20507c73a83f0` on top of
`b2b04589456d24b621e23adaf39e36fd2643d04f` before applying the 011 changes.
Use the measured commit to recompute the full definition. It covers both
remote labs, Core, Repository and the root build and package properties.
Changes to unrelated full-client documentation or scripts also change that digest.

| Input | Value |
| --- | --- |
| Provider staging commit | `ac9ee84a00f2bb03719df333716232e893942b4a` |
| Measured clean commit | `8acb6fee17079f6da4b7ac1ecb2ea1b76b5dd599` |
| 182-file definition SHA-256 | `3e65795ca7206d1df94f7c72acea996050ff8646c31a4265487aa274af45d7a7` |
| 11-file provider SHA-256 | `0b3596b10042791c2f7bbda4c5561d389684f8754d475dfc84757cca57a53419` |
| npm lock SHA-256 | `e3932baeadaa6bca0f573b7002041ba0d0cc173ff9f854205458d404866f5911` |
| Synthetic source SHA-256 | `bf183d74979d35c75ecad41d0058f094ccf982125812be59838e2e0fdfea0d1e` |
| Raw JSON SHA-256 | `67a2359ffcc25164cc0783b0faa9ba7c1364d3bacc1aab4222087cd254ec0556` |

SeaweedFS mini 4.60 and Miniflare 5.20261217.1 with workerd 1.20261217.1
used literal loopback, disposable stores and ephemeral credentials. The new
provider lock requires ws 8.23.4. The runtime supplies short-lived service
configuration through a sealed Linux memory descriptor. Source and binary
digests, tool versions and environment matched the
[005 service control](data/REPO-REMOTE-005-20270101-002/local-s3.json) and
[006 publisher control](data/REPO-REMOTE-006-20270101-002/local-commit.json)
on the shared provider fields except CPU affinity.

Use the [reproduction commands](../../../tools/repository-remote-range-lab/README.md#reproduction)
at the measured revision, an unused output path and a new RunId serial. This
capture used sequence 2, affinity CPUs 2 and 3, offline NuGet restore and
two processors for the build. Each managed worker retained one logical CPU,
one range slot and one attempt. SDK 11.0.101, .NET 10.0.16 Release JIT,
CPython 3.12.14, botocore 1.45.11 and Node.js 24.22.3 ran on Debian 13,
Linux 6.18.64 x64, AMD EPYC 9V74.

The single pair ran 23:31:11.876362–23:31:37.814531 UTC on 2027-01-01,
25.938 s total. SeaweedFS ran first (14.568 s), then Miniflare (11.280 s).
One-minute host load averaged 12.23 at wrapper start and 11.97 at finish.
Timings include application checks and local I/O. Fixed order, process startup
and concurrent work preclude a speed comparison. No service attempt was
excluded or retried. A preliminary build based on the staging commit was
cancelled before launch. The measured build passed with zero warnings and
errors and all three assembly revisions matched the measured commit.

## Checks and observations

**ADOPT the updated local regression control.** The 18 rows and 110 grants
over 17 ordered phases per service reproduced every non-timing column of 001.
The old record lacks a ws field. The offline oracle admits its exact historical
record under the old provider digest. New execution requires the updated
digest, lock and ws version before either service starts.

The fixture held six Raw SHA-256 chunks, two manifests and six one-key
direct A segments. G1 verified all 12 immutable objects and 528,657 bytes.
Repeating G1 verified them again with zero writes. Advancing to G2 replaced
the index namespace, wrote eight new objects and reverified all 12. Both
services reconstructed the 257 bytes at offset 13 exactly under all four pins.

| Admission | Immutable hits / GETs | Ref GETs | Metadata body B | With one pack GET, B |
| --- | ---: | ---: | ---: | ---: |
| Full G1 | 0 / 11 | 2 | 4,020 | 155,091 |
| Exact G1 cold | 0 / 5 | 2 | 2,424 | 153,495 |
| Exact G1 warm | 5 / 0 | 2 | 256 | 151,327 |
| Exact G2 after invalidation | 0 / 5 | 2 | 2,424 | 153,495 |

Cold scoped admission omitted five unrelated GIXs and the other CSM.
It saved 1,596 metadata bytes (39.7%), or 1.03% including the single
151,071-byte frame. Warm admission still fetched both 128-byte refs.
The table excludes publication, failed controls and HTTP framing.

Four invalid receipt or ref combinations failed before authorization.
Three out-of-scope restores failed before binding or writing. A wrong pack
version returned HTTP 412 once with zero accepted bytes and no installed
file. Moving the ref before the final GET invalidated the pending admission.
The stale receipt failed at its first ref read. A new receipt then restored
the same output after clearing the cache and removing the writer tree.

Both captures pass `scope.py` offline. Recomputing both source digests from
Git and all three assembly digests matched the record. Independent file checks
rejected 16 altered fixture files. Separate mutations of each requested grant
and invariant counter rejected 149 cases per service. Six runtime substitutions
also failed, including an old provider digest paired with the new ws version.

The live receipt only authorizes the exact same-process read. It establishes
no coverage for omitted objects and grants no cleanup authority. An unrelated
client still needs full admission. Real cloud behavior, credentials, WAN,
overlapping segments, durability, other architectures, NativeAOT and scale
remain separate. Direct A, Fixed24 and logical identity semantics are unchanged.
