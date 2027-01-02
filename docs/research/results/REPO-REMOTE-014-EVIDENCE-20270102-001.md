# REPO-REMOTE-014 · time to a verified key on a shared link

**REPO-REMOTE-014/EVIDENCE-20270102-001** · #13, #148 · 2027-01-02

**DEFER** selecting a request strategy. Multipart completed the restore
first in seven of eight matched triples. Singles delivered a first verified
key earliest in seven of eight. Each observation has one fixed layout
and a local nginx origin. There are only two orders per run. A single
joined GET won one cold triple. Choosing solely by GET count, body
bytes or time to first key would give different recommendations.

## Scope and provenance

The [protocol](../../../tools/repository-static-lab/SHAPED.md) reused the
[009 fixture](REPO-REMOTE-009-EVIDENCE-20270101-001.md). Direct A, Fixed24,
one G1 snapshot supplied out of band, 29 useful Raw frames in one pack.
Every client pinned a cold and a warm view and created two new files.
The host page cache was uncontrolled. The relay added at least 20 ms per
GET before forwarding. All payloads, metadata and MIME shared one FIFO
with a ceiling of 8 MiB/s, charged before each 32 KiB slice or remainder.
Both sides used HTTP/1.1 on loopback with persistent connections. The
[unshaped control](REPO-REMOTE-009-EVIDENCE-20270102-002.md) exercises the
same client against a static server and a proxy.

| Capture | Clean checkout | UTC, including audit | Time through cleanup and input checks |
| --- | --- | --- | ---: |
| [REPO-REMOTE-014/RUN-20270102-001-da71e93-linux-x64](data/REPO-REMOTE-014-20270102-001/run-001.json) | `da71e93c6bd9fda4d0c2e93785f21cf836da1dc2` | 01:03:36.053112–01:03:55.802257 | 19.645 s |
| [REPO-REMOTE-014/RUN-20270102-002-eb7968f-linux-x64](data/REPO-REMOTE-014-20270102-001/run-002.json) | `eb7968fefb4a2cd59b89a063eb5bd8ac3978643c` | 01:15:19.880097–01:15:37.634826 | 17.606 s |

Linux x64 6.18.64, AMD EPYC 9V74, CPUs 3 and 4, two logical processors
visible to .NET, SDK 11.0.101, runtime 10.0.16 Release JIT, CPython
3.14.10 and nginx 1.26.3. All five DLLs including the client matched
between trials. The 13 recorded inputs changed in just three places,
the protocol, launcher and auditor. Run 002 included a monotonic time
through audit of 17.755 s. Both UTC intervals end before JSON output.
The following SHA-256 digests identify the captures in order.

- `867a44996af2b2221cf04b9acf8d326c03281b5b305441e0868a489ebebb1df0`
- `9fcaa36481ee29fe6e888a8dd0e742c03cc52d2018bddeb12d388ee6a1b6aeb6`

## Transfer and integrity

Per run, the origin and relay agreed on 190 GETs. All 136 pack replies
were 206. The 54 metadata replies were 200. No retry, discarded reply,
HEAD, fallback or redirect occurred. The 918 service charges account
for 26,136,260 body B, including 38,436 metadata B. Each first pin cost
seven GETs and 6,150 B. Each repeat read both 128-byte refs again.
The HTTP, logical and chunk ledgers give different useful measures.

| Plan per restore | Pack GETs | Pack body B | Extra B over output | Peak active |
| --- | ---: | ---: | ---: | ---: |
| Singles | 29 | 2,097,229 | 0 | 2 |
| Join all 28 gaps | 1 | 2,326,605 | 229,376 | 1 |
| Multipart, up to 8 parts | 4 | 2,100,622 | 3,393 | 2 |

Every output matched the independently generated logical file, SHA-256
`503accfa73333bdc65f8be024488c553b1431a2f48f7709c072ead048dcfb4a9`.
The client verified stored CRCs, full chunk identities and the assembled
file. Offline replay regenerates the named ref, useful payloads,
transferred gap bytes and complete MIME bodies. Other metadata hashes
are checked against writer pins. These captures cannot independently
reconstruct all metadata bytes or certify every unused pack extent.

## Observations in launch order

All durations are ms rounded from 100 ns ticks. First and longest
measure waits for a new verified key in the single reader window,
including planning and excluding sink completion. The first wait
counts toward the longest. Restore spans `pin.ToNewFileAsync` including
window setup, private-file writes, flush, whole-file check and install.
It excludes earlier metadata admission and the later lab readback.
Neither counter identifies the first visible file byte.

| Run | Client | Plan | Pass | First | Longest | Restore |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| 001 | 1 | Singles | Cold | 120.183 | 120.183 | 762.743 |
| 001 | 1 | Singles | Warm | 172.932 | 172.932 | 773.349 |
| 001 | 2 | Join | Cold | 974.235 | 974.235 | 1281.694 |
| 001 | 2 | Join | Warm | 461.288 | 461.288 | 610.664 |
| 001 | 3 | Multipart | Cold | 371.407 | 371.407 | 700.776 |
| 001 | 3 | Multipart | Warm | 174.193 | 174.193 | 406.421 |
| 001 | 4 | Multipart | Cold | 247.920 | 247.920 | 615.982 |
| 001 | 4 | Multipart | Warm | 160.208 | 160.208 | 365.738 |
| 001 | 5 | Join | Cold | 490.521 | 490.521 | 673.837 |
| 001 | 5 | Join | Warm | 418.592 | 418.592 | 441.234 |
| 001 | 6 | Singles | Cold | 270.970 | 270.970 | 1153.553 |
| 001 | 6 | Singles | Warm | 58.263 | 78.403 | 831.277 |
| 002 | 1 | Singles | Cold | 164.444 | 164.444 | 970.400 |
| 002 | 1 | Singles | Warm | 47.487 | 97.402 | 716.817 |
| 002 | 2 | Join | Cold | 488.106 | 488.106 | 646.218 |
| 002 | 2 | Join | Warm | 551.574 | 551.574 | 600.507 |
| 002 | 3 | Multipart | Cold | 352.172 | 352.172 | 747.474 |
| 002 | 3 | Multipart | Warm | 157.539 | 157.539 | 388.769 |
| 002 | 4 | Multipart | Cold | 238.085 | 238.085 | 549.834 |
| 002 | 4 | Multipart | Warm | 159.811 | 159.811 | 375.254 |
| 002 | 5 | Join | Cold | 520.170 | 520.170 | 743.504 |
| 002 | 5 | Join | Warm | 388.208 | 388.208 | 425.420 |
| 002 | 6 | Singles | Cold | 207.667 | 207.667 | 1119.426 |
| 002 | 6 | Singles | Warm | 53.951 | 53.951 | 619.815 |

Each triple compares the same pass in a forward or reversed group
of three clients. The initial interval was longest in 22 of 24 reads.
The two longer inter-key waits were warm singles. The first cold
triple of run 002 took 646.218 ms joined and 747.474 ms multipart.

## Variation and replay

Cold joins in run 001 spent 768.433 and 378.949 ms from pack request
arrival to final relay write. Required service was identical at
277.353 ms. Excess waiting between service start and write accounted
for 344.057 ms of the 389.484 ms difference. Two consecutive charges
alone exceeded their minima by 265.123 ms. The remainder of the
607.857 ms restore spread includes work outside the relay.

The solution test ended before the planned repeat. The two cold relay
intervals in run 002 were 393.888 and 386.575 ms. The restore spread
remained 97.286 ms. Cgroup CPU snapshots bracketing
[001](data/REPO-REMOTE-014-20270102-001/cpu-before-001.txt)
[through completion](data/REPO-REMOTE-014-20270102-001/cpu-after-001.txt)
show throttling in 101 of 201 periods. The corresponding
[002](data/REPO-REMOTE-014-20270102-001/cpu-before-002.txt)
[interval](data/REPO-REMOTE-014-20270102-001/cpu-after-002.txt) had
zero of 184. These are shared cgroup counters. Scheduling, timer
resolution, JIT, buffering and competing work cannot be separated
here. Every observation was retained without adjustment.

[Reader and relay tests](../../../tools/repository-static-lab/test_shaped.py)
replay both files. The [independent checker](data/REPO-REMOTE-014-20270102-001/check.py)
uses only the standard library and pins both captures. See its
[time decomposition](data/REPO-REMOTE-014-20270102-001/report.log)
and [negative controls](data/REPO-REMOTE-014-20270102-001/negative.log).
The [independent review](data/REPO-REMOTE-014-20270102-001/review.md) documents
the stricter admission. At least one complete response must precede the
first verified key. The final ref delay cannot count as restore time.
The 90 s collection and 100 s acquisition limits apply independently.
The original file also passed the stricter checks.

```sh
d=docs/research/results/data/REPO-REMOTE-014-20270102-001
python3.14 -I -S -B -m unittest discover -s tools/repository-static-lab
python3.14 -I -S -B "$d/check.py" "$d"/run-*.json | cmp - "$d/report.log"
python3.14 -I -S -B "$d/check.py" --mutate "$d"/run-*.json | cmp - "$d/negative.log"
```

No hosted CDN, provider pricing, WAN, compressed reads, seed hits,
failover, multi-window stalls or timeout behavior was qualified here.
Direct A, Fixed24 and client defaults are unchanged.
