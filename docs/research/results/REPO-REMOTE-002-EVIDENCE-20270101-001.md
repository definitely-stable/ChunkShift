# Authenticated HTTP range restores

**REPO-REMOTE-002/EVIDENCE-20270101-001** · 2027-01-01 · DEFER automatic proof caching

Refs #148, #139 and #13 · [PR #646](https://github.com/definitely-stable/ChunkShift/pull/646) · [execution contract](../../architecture/REPOSITORY-VERIFIED-RANGES-20270101.md).

## Question and decision rule

Can a verified list of physical block digests reduce repeat transfer or
verification cost on immutable remote packs while retaining full frame
verification? The [protocol](../../../tools/repository-verification-lab/RESTORE.md) required identical output
and counters, no more repeat GETs, at most 10% extra repeat payload and
at least 10% lower repeat median paired time and CPU in each workload and
runtime. The speed comparison is against frame-only checks. Separately,
compare caller-priority and greedy direct locations by packs, GETs and
payload. Do not select provider defaults from loopback.

## Retained runs

[Manifest](data/REPO-REMOTE-002-20270101-001/manifest.json) · clean candidate
`57c5dba9b0bdd83a0b77fd2df49e4dda381d7e4f` · isolated direct A and Fixed24 at
`b86e4db1c94929af7c6c977b1b57a65621d11623`. Linux x64, AMD EPYC 9V74,
four logical processors, 32 GiB cgroup. SDK 11.0.101, Python 3.14.10,
Release JIT, tiering disabled. No runs or rows excluded. One warmup pair
per mode and workload followed by seven rotated orders. The manifest
records the binaries, exact definition, pack digests, frame lengths,
trusted roots, clocks, raw files and uncompressed SHA-256 values.

| RunId within REPO-REMOTE-002 | Runtime | Dataset |
|---|---|---|
| [RUN-20270101-001-57c5dba-linux-x64](data/REPO-REMOTE-002-20270101-001/net10.0/ranges.tsv.gz) | .NET 10.0.16 X64 | ranges |
| [RUN-20270101-002-57c5dba-linux-x64](data/REPO-REMOTE-002-20270101-001/net11.0/ranges.tsv.gz) | .NET 11.0.1 X64 | ranges |

The client used strong per-object tags and a pinned provider version
on one actual loopback HTTP/1.1 endpoint. Two concurrent downloads,
4 MiB transfer cap, 8 KiB coalescing gap. Metadata was a local immutable
view with zero index bytes transferred. No local pack payload remained.
Each cold pair opened its own session. The repeated request reused the
verified outboard and connections. Counts on both sides agreed. There
were no retries or failed validations. Times include the stream write.
CPU and allocation include the server in the same process.

## Requests and amplification

The sparse request used 10 slices of 8 unique frames. Mixed used 23 slices
of 18. Primary takes the first eligible pack in caller order, selecting
two half packs. Greedy chose one complete alternative. Frame-only and
the four positive sizes use that single complete pack. The full object
is 1,968,568 bytes. Body bytes exclude HTTP headers. The proof column
is both initial sidecar body and retained leaf bytes. Repeat downloads
zero additional proof bytes. The last column also reflects compression
and duplicate suppression. Counts were identical on both runtimes.

| Work | Policy or KiB | Logical B | Pack body B | vs frame | Proof B | GET first / repeat | Repeat pack / logical |
|---|---|---:|---:|---:|---:|---:|---:|
| sparse | primary | 980,142 | 344,214 | 1.00× | 0 | 7 / 7 | 0.351 |
| sparse | greedy | 980,142 | 344,214 | 1.00× | 0 | 7 / 7 | 0.351 |
| sparse | frame | 980,142 | 344,214 | 1.00× | 0 | 7 / 7 | 0.351 |
| sparse | 16 | 980,142 | 461,240 | 1.34× | 3,872 | 8 / 7 | 0.471 |
| sparse | 64 | 980,142 | 723,384 | 2.10× | 992 | 8 / 7 | 0.738 |
| sparse | 256 | 980,142 | 1,706,424 | 4.96× | 256 | 3 / 2 | 1.741 |
| sparse | 1024 | 980,142 | 1,968,568 | 5.72× | 64 | 2 / 1 | 2.008 |
| mixed | primary | 2,254,423 | 958,739 | 1.00× | 0 | 7 / 7 | 0.425 |
| mixed | greedy | 2,254,423 | 958,739 | 1.00× | 0 | 6 / 6 | 0.425 |
| mixed | frame | 2,254,423 | 958,739 | 1.00× | 0 | 6 / 6 | 0.425 |
| mixed | 16 | 2,254,423 | 1,051,064 | 1.10× | 3,872 | 7 / 6 | 0.466 |
| mixed | 64 | 2,254,423 | 1,182,136 | 1.23× | 992 | 7 / 6 | 0.524 |
| mixed | 256 | 2,254,423 | 1,706,424 | 1.78× | 256 | 3 / 2 | 0.757 |
| mixed | 1024 | 2,254,423 | 1,968,568 | 2.05× | 64 | 2 / 1 | 0.873 |

Even the smallest block option adds 34.0% sparse transfer. Its 9.6%
additional mixed body falls within the byte limit. Large blocks reduce
the number of disjoint ranges at substantial byte cost. At 1 MiB both
workloads cover the whole object. Neither reader promotes such a read
to a whole-pack lease.

## Time and allocation

Times are milliseconds. First is median full first request. Verified is
median time to the first verified unique frame on that first request.
Repeat reports min / p50 / nearest-rank p95, which equals max for seven
samples. CPU and allocated MiB are repeat medians. Last two columns
are medians of within-order repeat ratios to frame-only, except greedy
which uses primary. Absolute medians and paired ratios can differ.

| .NET | Work | Policy or KiB | First | Verified | Repeat min / p50 / p95 | CPU | MiB | Wall ratio | CPU ratio |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 10 | sparse | primary | 3.20 | 1.39 | 1.72 / 3.39 / 4.44 | 5.67 | 2.25 | 0.37× | 0.40× |
| 10 | sparse | greedy | 9.49 | 1.29 | 1.49 / 2.10 / 9.93 | 4.39 | 2.25 | 0.80× | 0.88× |
| 10 | sparse | frame | 5.63 | 2.06 | 2.80 / 6.10 / 25.36 | 12.24 | 2.25 | 1.00× | 1.00× |
| 10 | sparse | 16 | 7.49 | 2.34 | 3.12 / 3.85 / 17.61 | 6.37 | 2.47 | 0.67× | 1.00× |
| 10 | sparse | 64 | 8.08 | 3.41 | 1.81 / 6.53 / 13.04 | 11.93 | 2.97 | 0.61× | 0.79× |
| 10 | sparse | 256 | 9.18 | 4.36 | 3.27 / 4.35 / 18.62 | 6.75 | 4.81 | 0.62× | 0.51× |
| 10 | sparse | 1024 | 6.77 | 5.47 | 4.96 / 9.33 / 15.66 | 9.71 | 5.31 | 1.45× | 1.09× |
| 10 | mixed | primary | 5.97 | 2.27 | 3.08 / 4.62 / 9.33 | 7.51 | 5.15 | 0.53× | 0.53× |
| 10 | mixed | greedy | 5.12 | 1.83 | 3.07 / 4.40 / 20.96 | 8.57 | 5.14 | 1.17× | 1.01× |
| 10 | mixed | frame | 4.91 | 1.62 | 2.73 / 6.75 / 17.45 | 12.73 | 5.15 | 1.00× | 1.00× |
| 10 | mixed | 16 | 8.70 | 3.17 | 2.93 / 4.80 / 12.09 | 8.23 | 5.31 | 0.69× | 0.68× |
| 10 | mixed | 64 | 8.16 | 2.42 | 2.99 / 7.15 / 14.65 | 9.52 | 5.56 | 1.65× | 0.71× |
| 10 | mixed | 256 | 5.41 | 2.44 | 2.72 / 10.02 / 13.16 | 13.40 | 6.54 | 0.87× | 0.81× |
| 10 | mixed | 1024 | 8.65 | 5.89 | 3.61 / 6.71 / 9.96 | 7.91 | 7.04 | 1.32× | 0.89× |
| 11 | sparse | primary | 5.73 | 3.58 | 2.97 / 4.83 / 8.17 | 7.74 | 2.25 | 1.43× | 1.49× |
| 11 | sparse | greedy | 4.95 | 2.06 | 1.59 / 3.59 / 23.77 | 3.95 | 2.25 | 0.64× | 0.63× |
| 11 | sparse | frame | 3.69 | 1.36 | 1.72 / 2.86 / 10.81 | 5.75 | 2.25 | 1.00× | 1.00× |
| 11 | sparse | 16 | 5.44 | 2.98 | 1.65 / 3.21 / 6.75 | 6.08 | 2.47 | 1.01× | 1.06× |
| 11 | sparse | 64 | 6.11 | 2.56 | 3.00 / 5.22 / 31.93 | 8.74 | 2.97 | 2.84× | 1.36× |
| 11 | sparse | 256 | 6.03 | 2.28 | 3.27 / 10.60 / 20.36 | 13.48 | 4.81 | 1.95× | 1.32× |
| 11 | sparse | 1024 | 17.40 | 15.92 | 2.75 / 15.17 / 33.50 | 13.96 | 5.31 | 2.48× | 1.55× |
| 11 | mixed | primary | 4.91 | 1.50 | 2.55 / 3.18 / 10.41 | 6.10 | 5.15 | 0.93× | 0.99× |
| 11 | mixed | greedy | 6.27 | 1.99 | 2.28 / 5.13 / 7.97 | 9.09 | 5.15 | 0.98× | 0.94× |
| 11 | mixed | frame | 5.45 | 2.69 | 2.55 / 4.28 / 9.73 | 6.88 | 5.14 | 1.00× | 1.00× |
| 11 | mixed | 16 | 7.10 | 2.72 | 3.18 / 5.06 / 15.65 | 7.99 | 5.32 | 1.22× | 1.14× |
| 11 | mixed | 64 | 6.18 | 2.25 | 3.52 / 4.25 / 6.64 | 7.42 | 5.57 | 1.19× | 1.15× |
| 11 | mixed | 256 | 6.00 | 3.39 | 3.55 / 4.92 / 7.49 | 8.97 | 6.54 | 1.12× | 0.98× |
| 11 | mixed | 1024 | 7.86 | 4.97 | 3.86 / 6.43 / 13.82 | 9.13 | 7.04 | 1.70× | 0.98× |

## Interpretation

* **DEFER** enabling proof downloads by default. No tested size met the
  full gate. The optional block check independently covers physical bytes,
  including gaps. It cannot remove the mandatory CRC, bounded decode,
  length or logical digest checks. A caller that requires these physical
  checks can fail closed on missing metadata. The extra GET and byte
  costs need to be acceptable under that policy.
* Greedy cover reduced two packs to one with identical stored payload,
  kept seven sparse GETs and reduced mixed GETs from seven to six. Keep
  both choices internal. The experiment has a complete alternative by
  construction and gives no general optimum.
* **REJECT** whole-pack or persistent trust inferred from a partial response,
  matching ETag, a self-reported root or the mere presence of an outboard.

Each logical output was byte-compared against the source slices. Python
reconstructed all 392 plans, including alignment, merging, request counts,
logical hashes, sidecar sizes and amplification. A separate vector from
Python blake3 1.0.12 checks the ordered leaves and parent including the
short tail. HTTP fault tests cover bad lengths and validators, body errors,
throttle, cancellation and retry bounds. Hosted S3/R2, remote metadata,
WAN costs and trusted root distribution remain open under #13 and #148.
The experiment specifies no pack fields, Bao wire contract or provider
guarantee. See the [companion local measurements](REPO-VERIFY-002-EVIDENCE-20270101-002.md)
for independent point and window controls.
