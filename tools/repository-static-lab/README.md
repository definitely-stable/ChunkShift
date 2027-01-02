# REPO-REMOTE-009 · static files and a caching HTTP proxy

Does the ordinary #13 read path work with an unmodified static server?
How do request count and the bytes sent by an edge compare with the
bytes it fetches from its origin? This bounded functional check also
exercises #148. It grants no authority to publish or delete objects.

## Protocol

Run on Linux x64 with .NET 10 under the SDK in global.json, Python
3.14 and an operator-supplied trusted nginx binary. All listeners bind
literal IPv4 loopback on ephemeral ports. Each case uses a private
temporary directory, one unprivileged foreground worker and a new edge
cache. Use no external endpoints, credentials or user files.

Generate exactly 2 MiB + 77 bytes as the prefix of concatenated SHA-256
digests of consecutive little-endian 64-bit counters from zero. Make one
FastCDC CSM with SHA-256 and BIDX, appending one distinct 8,192-byte
unrequested frame after each logical chunk. Use one Raw Fixed24 pack,
direct A and a genuine local generation. A fresh reader per case receives
the trusted head independently of HTTP. It reopens the same generation
twice in that process, verifying the whole staged file each time. Check
both files independently in Python.

1. Direct static files, simple requests for every disjoint range, as a
   diagnostic upper baseline.
2. Same files, coalesce across the 8,192-byte gaps. Expect one range.
3. Same files, independent multipart jobs up to eight intervals. Expect
   one response per job and no extra logical payload.
4. Static server allowing only one range. The first one or two parallel
   capability probes can return 200. Discard these bodies. Require only
   exact single ranges subsequently, even on a new pin in the same process.
5. The same multipart strategy through an empty nginx reverse-proxy cache.
   Bypass mutable refs. Cache immutable keys for five minutes on this
   private fixture, serialize concurrent fills and serve ranges from the
   cached object. Require one full pack fill across both passes.

Limit concurrency to two, one 30-second cancellation budget per client
and an outer 40-second process deadline. Each client uses two fresh
private destinations. The transport must receive the full requested
intervals under valid strong range validators. Verify every frame and
manifest independently of HTTP caching. Record physical pack bytes,
logical payload, declared ranges, bytes acknowledged by the client and
nginx response-body counts, including observed discarded replies. Report
network headers and aborted, unread response costs separately from the
accepted body ledger. No HEAD, special handler, server chunk lookup, retry
or hidden fallback outside case 4. Every run includes the source revision,
input pins, nginx digest, environment and UTC interval. Keep failures.
A single pass qualifies only the local interoperability test. It cannot
establish WAN latency, a specific CDN's guarantees, a target storage
tier or a generally preferable request policy.

## Reproduction

Build from a clean checkout. Use a new output and serial each time.
Keep the capture outside the repository. The CLI uses the PackLab friend
assembly name. The projects have separate output paths.

```sh
lab=tools/repository-static-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/run.py" /absolute/path/to/nginx /private/output.json 1
python3.14 -B "$lab/audit.py" /private/output.json
```

## Follow-up after the initial gate rejected run 001

Run 001 used nginx 1.26.3. The audit expected a missing log variable
to render as a hyphen. JSON log escaping emits an empty string. Correct
this representation. Replaying the original four direct controls is
separate from the decision on the fifth cell. The cold proxy returned
200 on the initial multi-range cache miss. The client discarded that
response and remembered the capability mismatch. This fails the
original no-fallback requirement for the cold proxy. Preserve that
negative result, including simultaneous in-flight successful parts.

For the next run retain the original four direct controls and their
gates. Capture the proxy behavior as a separate cold compatibility test
with a counterexample expected on the first multipart attempt. Require
exactly one full upstream fill, a single 200 MISS to the client, only
exact 206s for data taken, exact interval coverage, no further 200s
for packs, and exclusively single intervals on repeat. Report the cost
of all discarded replies. This case cannot qualify cold multipart.

Use a separate, initially empty edge cache to try the one contiguous
joined request instead. Require a single 206 on both passes. After each
proxy test, keep the same nginx worker running but start a new client
with fresh local metadata, process and connections. Try multipart twice
on the primed cache. Require only exact multipart responses and no
additional immutable fills. Even this warm case must contact the
origin for every mutable ref read. The new trial distinguishes the
response on fill, connection/session state and edge storage.

The protocol does not measure TCP or HTTP header bytes. The per-response
nginx counter for an interrupted 200 can be smaller than the full object.
Account for this separately and also record the whole-object upper bound.
