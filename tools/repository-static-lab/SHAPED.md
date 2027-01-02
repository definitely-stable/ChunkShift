# REPO-REMOTE-014 · Static reads over a shared local link

**#13 and #148 · Protocol before acquisition.** Test whether the three
[REPO-REMOTE-009](README.md) plans still deliver exactly the same bytes
under a GET delay and a shared bandwidth ceiling. Fewer requests may
reduce waiting. Reading all the gaps may delay the first verified key.
Keep direct A, Fixed24, client verification and production defaults.

## Frozen screen

Use the [009 follow-up](../../docs/research/results/REPO-REMOTE-009-EVIDENCE-20270101-001.md)
fixture, its 29 frame lengths and the same nginx 1.26.3 binary. Generate
one new private repository with `make`. Give each reader the accepted
head out of band. Keep one unmodified nginx static origin alive. The
[launcher](shaped.py) binds literal IPv4 loopback only. No edge cache,
credentials, system traffic controls, external service or uploads.

Run six fresh .NET 10 Release JIT clients in this order, without retries
of failed cells. **singles, join, multipart, multipart, join, singles**.
Each client restores twice through the same metadata cache and HTTP
source to independent new files. Cold and warm refer to the client state.
The host page cache is uncontrolled. Each pass must yield 2,097,229
logical bytes and the exact output digest. The writer and all twelve
outputs are checked separately from HTTP accounting.

| Plan | Gap B | Intervals | Pack GETs | Pack response body B | Peak active GETs |
|---|---:|---:|---:|---:|---:|
| singles | 0 | 29 | 29 | 2,097,229 | 2 |
| join | 8,192 | 1 | 1 | 2,326,605 | 1 |
| multipart | 0 | 29 | 4 | 2,100,622 | 2 |

Singles is a diagnostic control. Multipart groups at most eight intervals.
The joined body includes 28 fillers. Every pass must also use two
128-byte ref GETs. A cold pin downloads five immutable objects too,
for 6,150 total metadata bytes. A warm pin reuses all five. Expect 190
GETs overall, no HEAD, fallback, discarded packs, retries or redirection.

## Schedule and accounting

The relay forwards HTTP/1.1 bytes unchanged between paired connections
to this fixed origin. It accepts only the seven fixture paths. Every
complete GET incurs at least 20 ms before forwarding. Delays can overlap.
One FIFO serves **all** connections, including metadata and multipart
framing. Response headers and requests are outside the body budget.

Times are monotonic nanoseconds relative to one start. Each GET records
arrival, forwarding, header receipt, response status, ranges, length,
MIME type, body SHA-256 and digests of the strong ETag and any If-Match.
Each `charges` tuple records the zero-based GET number in that cell,
body bytes, ready, service start, write and drain completion. Charge
32 KiB at a time with an exact final remainder. Hold the link through
drain. A slice of `n` bytes cannot be written until at least
`ceil(n × 10^9 / 8,388,608)` ns after its service starts. No idle credit
or catch-up. The 8 MiB/s ceiling applies to scheduled service. Actual
socket writes are discrete. Timer rounding, loopback scheduling and
contention can reduce achieved throughput.

The [offline checker](shaped_audit.py) reconciles nginx's per-connection
records with the relay and [009 client ledger](audit.py). It independently
reconstructs the ref, requested raw bytes, fillers and nginx MIME bodies.
Other metadata hashes are compared against recorded writer pins. It
checks complete, nonoverlapping charges, FIFO, GET delay and active
counts from arrival through last drain. It requires the stated peaks
on each pass. The reader reports 100 ns ticks. `firstVerifiedTicks`
starts at reader entry after pin and CSM window acquisition.
`longestWaitTicks` includes that first wait and subsequent waits for
a new verified key. `restoreTicks` covers `pin.ToNewFileAsync` through
return. The last two counters exclude time before their respective
operations. The reader must receive at least one complete
pack response before verifying a key. The restore fits between release
of the final ref body and the next pass or process end. It cannot
finish before release of the final pack body. Socket timestamps bound these durations
without locating verification events inside the client.

## Reproduction and decision

Use a clean checkout containing the instrumented client and a fresh
external capture name. Supply the trusted executable and a private
directory. Record CPU affinity, SDK, installed runtimes, Python, kernel,
binary and source hashes including this protocol, revision and UTC times.

```sh
lab=tools/repository-static-lab
dotnet build "$lab" -c Release
python3.14 -B -m unittest discover -s "$lab" -p test_shaped.py
python3.14 -B "$lab/shaped.py" "$nginx" "$private/run-001.json" 1
python3.14 -B "$lab/shaped_audit.py" "$private/run-001.json"
```

Keep the 30 s client cancellation, 40 s per process and a 90 s collection
cutoff within a 100 s acquisition budget. Measure collection through
the last client, then `elapsedNs` through cleanup and the input recheck.
The UTC end and `auditedNs` include the semantic audit and exclude JSON
serialization. The exact [initial record](../../docs/research/results/data/REPO-REMOTE-014-20270102-001/run-001.json)
has only the UTC end for the latter bound. Preserve any incomplete capture
as rejected. Require every gate above before accepting this functional
screen. Compare first-key waits, longest waits and restore durations in
launch order alongside observed request and byte costs. Report every
cell. Two trials per mode cannot select a default or predict WAN, CDN,
S3 or Cloudflare R2 behavior. The [synthetic controls](test_shaped.py)
exercise the ledger and in-memory relay only.

For the second capture use serial 2 with the same order, binaries and
affinity after the local solution test has finished. The first run's
joined cold transfers took very different times at the same charged
rate. Check how much of that variation recurs and report both trials.
This is a sensitivity check on a shared host. It cannot isolate CPU
contention or qualify an endpoint policy.
