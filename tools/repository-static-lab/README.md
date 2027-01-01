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
