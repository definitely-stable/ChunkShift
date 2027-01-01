# Verified publication and reconstruction on two local S3 services

**REPO-REMOTE-006** · #13 and #148 · Linux x64 · .NET 10 Release

This experiment connects the actual [publisher](../../src/ChunkShift.Repository/Remote/RemotePublisher.cs),
[metadata cache](../../src/ChunkShift.Repository/Remote/RemoteMetadataCache.cs),
[restore pin](../../src/ChunkShift.Repository/Remote/RemoteMetadataPin.cs) and
[range reader](../../src/ChunkShift.Repository/Verification/HttpRangeSource.cs)
to both disposable [REPO-REMOTE-005 services](providers/README.md).
The [previous transport screen](../../docs/research/results/REPO-REMOTE-005-EVIDENCE-20270101-001.md)
qualifies these specific local fixtures for the conditional operations tested here.
History is retained by construction for the lifetime of a single-server fixture.
There are no cloud accounts, external storage endpoints or public API changes.

## Reproduce

Use the pinned Linux x64 setup from [providers](providers/README.md) with
CPython 3.12, Node.js 24 and npm 11. Build with SDK 11 and an installed
.NET 10 runtime. Use a private, trusted host and short absolute paths outside
the checkout. The installer fetches its pinned toolchain once. The experiment
uses only literal loopback. A prepared tool directory can be reused.

```sh
tools=/tmp/chunkshift-remote-tools
bash tools/repository-remote-lab/providers/prepare.sh "$tools"
lab=tools/repository-remote-lab
export DOTNET_PROCESSOR_COUNT=2
export PYTHONPATH="$PWD/$lab:$tools/site"
dotnet restore "$lab"
dotnet build "$lab" -c Release --no-restore -m:2 -p:UseSharedCompilation=false --disable-build-servers
(cd "$lab" && python3 -B -m unittest -v test_commit)
taskset -c 0-3 python3 -B "$lab/run.py" --tools "$tools" --output /tmp/remote-commit.json --sequence 1
python3 -B "$lab/audit.py" /tmp/remote-commit.json
```

Use a clean checkout, new output path and unique daily sequence 1–999.
`--development` marks a RunId exploratory and excludes it from decisions.
The standalone runner uses the Linux child subreaper facility for retired
service workers. It requires a private tool directory and cannot reuse a
live server. The worker checks that all three .NET assemblies carry the
checkout revision. The definition
digest covers the tracked files in this lab (including `providers`), the
Repository `Remote` and `Verification` directories and its project file.
In sorted repository-relative order hash each ASCII filename, a zero byte
and its binary SHA-256 into a single SHA-256. The record pins the source
commit, provider definition, server builds, application assembly digests,
environment, workload and every scalar observation. Regenerated PackIds
and index namespaces can vary between trials.

## Hypothesis and frozen decision rule

Do both services support the same verified direct A and Fixed24 publication
and restore sequence, including an actual stale ref update after signing
a competing child? Run one fresh SeaweedFS mini 4.60 instance, then one
Miniflare 5.20261217.1 instance with workerd 1.20261217.1 and the local
R2 S3 binding. Each uses an isolated private data directory and one new
.NET process. No retries of failed trials. Retain all decision runs.

Adopt both **as local integration fixtures** only if each passes every check
below and the two sets of semantic counters match. Compare all fields
except elapsed times, first stream write times, peak concurrency and
overlap masks. Defer on incomplete admission, infrastructure failure or
missing evidence. Reject a local
service for this profile on a reproducible correctness failure. No latency
threshold applies. One execution per lane cannot establish speed differences,
long-term durability or hosted provider behavior.

## Fixed data and publication schedule

1. [Generate](Fixture.cs) two deterministic byte arrays. Block **i** is
   SHA-256 of **i** as an unsigned little-endian 64-bit integer. G1 uses
   524,365 bytes starting at block zero. G2 keeps the first 524,288 bytes,
   then uses 393,247 bytes starting at block `2^32 + 16,384`. The scanner
   and CSM writer use the default profile and SHA-256. G1 has BIDX, G2
   exercises forward planning. Write one raw pack for G1 and one for the
   missing keys of G2. Keep G1's manifest and pack when appending G2.
2. [Publish](Program.cs) G1 from its locally verified repository. Require
   six immutable creations and one conditional ref creation. Replay G1
   through a fresh publisher. Require zero writes, full verification of
   all six immutable objects, and a stable ref. For every publication count
   the two ref observations separately. A verified remote body is required
   even for an already present object.
3. Admit a cold G1 metadata closure. Restore a clipped stream. Close and
   reopen the cache and keep a warm G1 pin across publication of G2.
   Allow 8 MiB, 16 immutable files and two live pins. Each successful
   admission checks the mutable ref twice, including on an all-hit reopen.
4. Create an independent valid sibling of G2 by rebuilding a private copy
   of G1. The losing publisher first observes G1, attempts six immutable
   creations and verifies every response body. At the final conditional
   ref grant, run the G2 publisher synchronously to completion. Only then
   sign the losing ref update against the original validator. Require a
   conflict. A second stale publication must stop after one ref observation.
   G2 needs nine immutable PUT attempts, six creations and nine complete
   body verifications. Failed writers may leave immutable staging objects.
5. Remove both local publication trees. Reject new pins for G1 with
   both its old validator and the current G2 validator. The trusted local
   generation and sequence remain authoritative. Admit G2 with two hits
   (unchanged segment and manifest) and five downloads. With both pins
   held, restore G1 and G2 to separate new files. Restore G2 again with
   only the endpoint byte limit reduced. A read of G1 with G2's
   pack validator must fail with HTTP 412 and leave no target or temporary
   file. Close the cache and reopen G2 with seven hits and no immutable
   transfers. Restore a clipped stream crossing both physical packs.

## Exact transfer checks

* [The private signer](run.py) accepts only known repository key shapes
  and conditional operations. It sends a short-lived grant on redirected
  pipes. The worker restricts the address to the same loopback authority
  and path. Server output, child diagnostics and exception messages are
  excluded. Numeric results have a closed schema. No credentials, request
  targets, validator values or raw wire bodies enter the record.
* The publisher returns the **ref** validator. For each new pack obtain
  its own validator via one separate signed byte-zero GET. Require a 206,
  exact content range, declared physical length, strong validator, expected
  first magic byte and EOF. These two bytes are charged separately. No
  per-chunk HEAD, bucket listing or full-pack GET occurs in reconstruction.
* [The reader](Ranges.cs) calls `HttpRangeSource.BindPack` with multipart
  disabled, concurrency two, one attempt, a 4 MiB policy and a zero-byte
  gap. Run `file2` with a 4 MiB endpoint and `split2` with a separate
  64 KiB endpoint using the same pin and signed pack objects. Require two
  requests in the first case. In the second, round each pack interval up
  separately in 64 KiB units and sum. Both must consume exactly the logical
  file length in body bytes. Check every successful attempt for one part.
  Require exact equality of the ordered union of retrieved byte intervals with
  the complete stored extents of the distinct requested frames. Reject
  overlaps, holes and excess bytes. Count selected frames, coalesced
  intervals and individual HTTP calls separately. The production reader
  checks stored checksums and decoded chunk identities before assembly.
  No outboard proof is attached. Report zero outboard-authenticated bytes.
  Full-file assembly also verifies CSM content boundaries before install.
* G1 stream selects offset 13,003 and length 121,003. Let **S** be the
  start of the first new frame in G2. Its stream selects offset
  `S − 50,013` and length 159,734. The C# worker requires byte-exact
  results. [Python](audit.py) independently regenerates the sources and
  compares every file and saved stream byte. It checks raw pack accounting
  (168 fixed bytes plus 60 per frame plus payload), both cache ledgers,
  the two sets of immutable metadata still on disk, index bytes,
  grant counts, request bounds, version rejection and matching lane results.
  [Negative controls](test_commit.py) exercise the arithmetic, altered
  outputs, command validation and diagnostic suppression.

## Accounting boundaries

The measured workload is `local-remote-commit-v2`. Each restore fits one
verified window. `first_write_us` measures entry into the first nonempty
stream write after verification. File results use zero for this unavailable
observation. They become visible after whole-file validation and install.
`elapsed_us` covers the restore through completion, before the independent
byte checks. A set bit **i** of `overlap_mask` marks two active transfers
sampled just after admission of request **i** in zero-based observer
completion order. Unset bits indicate one. These samples do not measure
the duration of overlap. Pin `index_bytes` counts only downloaded GIC and
GIX bodies. Pin `downloaded_bytes` includes those, other missing immutable
metadata and both 128-byte ref responses.

An application grant counts one publication or metadata request, or one
pack-validator probe. Single-range reads reuse grants. Count their sends and
received body bytes at the HTTP range source. Wire-level retries before
response headers and provider-internal operations are outside the counters.
The losing publisher's timer includes the nested G2 publication. The body
verification total counts full immutable GET payloads. The publisher also
hashes the already opened local body again **after** each immutable PUT
grant. Count those local bytes separately for G1, the losing sibling and
G2, including attempts against pre-existing objects. Replay has no PUT.
Initial local inventory hashing, scrubbing, network framing and bytes a
server may decline to read do not enter that additional local read count.

This small correctness exercise has a synthetic single-location layout
with no local seeds, alternate copies, throttling or credential renewal.
Scheduling policy, tail latency, cost per TiB, static CDN and hosted R2
qualification require separate evidence.
