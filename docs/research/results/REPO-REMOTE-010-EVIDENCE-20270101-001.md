# Selective remote admission for one exact restore

**REPO-REMOTE-010/EVIDENCE-20270101-001** · 2027-01-01 · [#13](https://github.com/definitely-stable/ChunkShift/issues/13)
· **DEFER automatic selection and hosted qualification**

## Question and decision rule

Can a reader holding a [verified publication receipt](../../architecture/REPOSITORY-REMOTE-METADATA-13.md)
admit fewer remote objects than a full pin while restoring the exact
same bytes? The [protocol](../../../tools/repository-pin-screen/README.md)
was committed as `e38bc9c` before the worker. Require exact output,
the expected intersection of keys and segments, no duplicate downloads,
both conditional ref reads, no warm immutable transfer and refusal at
the declared limits. Compare request and body counts only.

One clean archive of `ffabd9a44be36e1e5aed1d182449b83d2093a6b7`
on `cf52ee5397237f62e993236b0bf004494bd56c7f` produced
`REPO-REMOTE-010/RUN-20270101-001-ffabd9a-linux-x64`.
No attempts or rows excluded. [Run record](data/REPO-REMOTE-010-20270101-001/runs.json)
· [raw trace](data/REPO-REMOTE-010-20270101-001/trace-001.jsonl)
· [audit](data/REPO-REMOTE-010-20270101-001/audit-001.txt).

## Matched comparison

A single RemotePublisher publication contained 103 distinct frames in
two raw Fixed24 packs, 52 direct-A GIX files and two SHA-256 CSMs. The
publishing tree was removed. Both readers used the same exact head and
strong validator at the same loopback origin. PinRangeAsync additionally
required the publisher's in-process receipt. Each pair began with a new
private cache and repeated with the first pin closed. Each cache had
32,710 bytes including the selector reservation and 57 immutable slots.
The largest GIX was 372 bytes, also the per-view image limit.

| Restore | Cold full GETs / B | Cold scoped GETs / B | Scoped GIX | Warm GETs / B, either mode | Pack GETs / B, each restore |
| --- | ---: | ---: | ---: | ---: | ---: |
| Indexed, one byte at 17 | 59 / 32,838 | 7 / 13,550 | 1 | 2 / 256 | 1 / 80,421 |
| Forward, 61 bytes crossing a cut | 59 / 32,838 | 8 / 9,494 | 2 | 2 / 256 | 1 / 146,987 |
| Indexed, 12,582,802 bytes | 59 / 32,838 | 51 / 28,792 | 45 | 2 / 256 | 4 / 8,639,592 |

Metadata body bytes include both 128-byte refs. Pack bodies use real
HTTP 206 responses from a separate loopback listener serving the same
objects. Every successful restore checked frame integrity and the output
SHA-256. No HEAD, LIST or retries occurred in the read path. No pack
traffic is saved by selecting metadata. Even the one-byte request
needs a whole verified frame. Partial restores establish no new whole
PackDigest. The summary's Authenticated field measures optional outboard
proof bytes and is zero for this frame-verified path.

The larger indexed CSM costs 6,478 bytes even for a single byte. The
forward CSM costs 1,974. Both require the entire 5,920-byte GIC. The
large restore used 168 occurrences, 59 distinct keys and 115 key reads
across two windows. Reuse spanned 56 keys. Every selected GIX was
acquired only once. The request reduction fell from 88.1% for the
single byte to 13.6% for the large interval. These deliberately tiny
segments emphasize request count. Warm request counts were identical.

## Admission limits and controls

* The exact five-slot, 13,422-byte cache admitted the indexed byte.
  Full admission failed cold and while the scoped pin was live. A
  different interval was refused before binding a pack. The admitted
  byte remained readable. One less byte or slot rejected the scoped pin.
* The 371-byte view failed. The complete decoded generation and largest
  decoded pack measured 7,591,016 and 4,445,288 bytes respectively.
  Reducing either by one or removing the receipt failed before any GET.
* Corruption of the selected GIX rejected admission. Corruption of the
  omitted CSM allowed the scoped restore and blocked full admission.
  A positive scoped result cannot authorize other reads or prove the
  whole closure available. The 11 expected rejections are retained.
  Nested rejections appear before their enclosing tight restore row.
* One active restore kept at most 8,321,265 logical output bytes in a
  window. The admission bitmap has 52 entries. Two index views can
  coexist. Their image caps exclude transient parsing, the root,
  catalog, manifest, HTTP buffers and decode scratch. The cache's byte
  limit measures file lengths. The single process, including both
  servers, source and publication, peaked at 253,186,048 working-set
  bytes by .NET. Process-wide allocations during cold pinning ranged
  from 5,197,920 to 5,203,936 bytes for full and 1,058,104 to 3,862,432
  for scoped admission. These include server work and runtime effects.

## Reproduction and limits

The [independent audit](../../../tools/repository-pin-screen/audit.py)
regenerates SHAKE256 inputs, scalar FastCDC cuts and chunk hashes. It
decodes both CSMs, checks the captured object graph and GIX rows against
raw ordinals, offsets, sizes and CRCs, then derives GET sets, HTTP ranges,
window totals and expected output. It rejected 15 trace mutations.
Python 3.12.14 and 3.14.10 reproduced the archived audit.

```sh
data=docs/research/results/data/REPO-REMOTE-010-20270101-001
python3 -B tools/repository-pin-screen/audit.py "$data/trace-001.jsonl" --mutate
```

Linux x64, one CPU, SDK 11.0.101, .NET 10.0.16 Release JIT. The entire
worker took 5.397 s elapsed, 3.576 s user and 1.432 s system on a shared
host. A single functional run cannot establish latency percentiles.
No hosted credentials, alternate locations, large segments, overlapping
levels or independent receipt transfer were tested here. Keep the
operation explicit. Follow up under #13 with representative fanout,
reader lifetimes and independent provider qualification.
