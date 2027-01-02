# Conditional reads and competing writers on two local S3 endpoints

**REPO-REMOTE-005/EVIDENCE-20270101-001** · 2027-01-01 · **ADOPT for local testing only**

Refs [#13](https://github.com/definitely-stable/ChunkShift/issues/13) and
[#148](https://github.com/definitely-stable/ChunkShift/issues/148) ·
[lab implementation](../../../tools/repository-remote-lab/providers/) ·
[raw observations](data/REPO-REMOTE-005-20270101-001/local-s3.json)

## Question and decision rule

Can a local S3 service and the official local Cloudflare R2 simulation both exercise
exact single-range GETs and competing conditional writes? The
[frozen protocol](../../../tools/repository-remote-lab/providers/README.md#frozen-hypothesis-and-decision-rule)
requires byte-exact reads, fail-closed missing and stale conditions and exactly one
winner in every two-writer trial. Adopt both as fixtures only if all checks pass,
defer an incomplete run and reject a service for this profile on any correctness
violation. Retain status differences and the repeated-content ETag control.

## Retained run

`REPO-REMOTE-005/RUN-20270101-001-4ec663f-linux-x64` ran at 2027-01-01 20:00:21 UTC
from clean commit `4ec663f1356b0881b0afc82278b0a1da3bb6b02a`. Definition SHA-256
`996e11ea4046b04254a014218fa4eef446fd9f114a94a65b1498bd9953c3fe63`.
The [sample file](data/REPO-REMOTE-005-20270101-001/local-s3.json) includes binary
digests, per-lane start times, per-operation statuses, S3 error codes, response body
sizes, successful range headers, writer outcomes and checks. Its SHA-256 is
`0586c5d092b1bb6f83cc7f59414bbf908bf308570fcc647f7a8a32165d7e2e46`.

Linux x64, Debian 13, AMD EPYC 9V74, CPUs 0–3, four CPU quota, 32 GiB memory
cgroup. CPython 3.12.14, botocore 1.45.11 and Node.js 24.22.3. Each lane used a
fresh single-server process group with disposable storage, synthetic credentials,
path-style addressing, HTTP/1.1 and separate loopback connections. Both writers
connected before a barrier released the PUTs. One signed request headers and the
other used a conditional presigned URL. No requests were retried.

| Lane | Server | Region | Setup |
|---|---|---|---|
| Baseline | SeaweedFS mini 4.60 | `us-east-1` | One signed CreateBucket |
| Candidate | Miniflare 5.20261217.1 and workerd 1.20261217.1 | `auto` | Preconfigured local R2 binding and experimental S3 endpoint |

`local-s3-v1` creates 8,193 deterministic bytes from successive SHA-256 blocks of
the ASCII strings `local-0` through `local-256`, truncated after byte 8,193.
Fixture SHA-256 `9f1cfd6c0d07e209c6a108d2249ea01a7f93629c1f633b68128e1c9431b8db94`.
Other bodies are small distinct synthetic values defined in the protocol code.

To reproduce from the measured commit with a fresh private lab directory, run

```sh
lab=/tmp/chunkshift-local-lab
bash tools/repository-remote-lab/providers/prepare.sh "$lab"
export PYTHONPATH="$PWD/tools/repository-remote-lab:$lab/site"
taskset -c 0-3 python3 -B -m providers.compare --tools "$lab" --output "$lab/run-001.json" --sequence 1
```

## Results

| Observation | SeaweedFS | Miniflare local R2 |
|---|---:|---:|
| Checks passed | 33/33 | 33/33 |
| Requests including bucket setup | 87 | 86 |
| Successful trial response body bytes | 16,741 | 16,741 |
| Exact conditional 206, header and URL signing | 2/2 | 2/2 |
| Stale range / range past EOF | 412 / 416 | 412 / 416 |
| Ref CAS with missing key | 404 NoSuchKey | 412 PreconditionFailed |
| Anonymous GET | 403 AccessDenied | 400 InvalidArgument |
| Concurrent create, one 200 and one 412 | 6/6 | 6/6 |
| Concurrent replacement, one 200 and one 412 | 6/6 | 6/6 |
| Initial ETag reused after restoring initial bytes | Yes | Yes |

All four successful range reads returned exactly 4,097 bytes and
`Content-Range: bytes 7-4103/8193` with the original validator. None returned
an object version ID. Every winning body and ETag matched both the immediate GET
and the GET after a rejected stale write. The missing target stayed absent.
The A → B → A control demonstrates why a ref must carry a trusted generation
and publication sequence. ETags alone cannot distinguish the two observations of A.

An exploratory pilot expected a uniform 403 for anonymous requests and exposed the
400 response in the local R2 simulator. The frozen rule records both denials and
retains the exact difference. Exploratory setup and API checks had no decision
RunId. No final trials or failed responses were excluded.

## Decision and limits

**ADOPT** both for local regression testing of these operations. Preserve the exact
status and provider code on errors. Require independent immutable content checks
and advance the publication sequence on real ref updates. Keep the signer separate
from semantic planning and treat presigned URLs as credentials.

This checks single-host transport semantics with synthetic objects. There is no
measurement of latency, throughput, memory, replication, loss of a durable write,
full catalog visibility or a complete repository restore. The probe does not run
ChunkShift JIT or NativeAOT code and changes no persisted format, placement, identity,
public API or defaults. GlobalIndex A and Fixed24 remain unchanged.

The [local R2 endpoint](https://developers.cloudflare.com/r2/local-development/#serve-buckets-over-the-s3-api)
is experimental. It lacks SSE-C and STANDARD_IA support and restricts host and origin.
The [R2 consistency model](https://developers.cloudflare.com/r2/reference/consistency/),
[R2 conditional operations](https://developers.cloudflare.com/r2/api/s3/conditional-operations/)
and [AWS conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)
describe additional deployment cases, including conflicting deletes and policy locks.
Real provider qualification and end-to-end generation tests remain separate work under
#13 and #148.
