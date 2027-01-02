# REPO-REMOTE-012 · verified progress through throttled reads

**Protocol v1, 2027-01-01.** Refs #13 and #148. Use the private
[reconstruction path](../../docs/architecture/REPOSITORY-RECONSTRUCTION-148.md)
from `cf52ee5`. Test whether a throttle can spuriously count as verified
progress. Keep all completed captures and every failed attempt. No
latency target, tuning, external services or publication to a provider.

## Fixture and decision

Publish one local direct-A generation in a fresh temporary directory.
Store exactly one Raw Fixed24 frame. Use 8,192 bytes with byte `i`
equal to `(37i + 11) mod 256`, SHA-256 identities, PackId equal to
SHA-256 of ASCII `progress-v1` and an indexed CSM. Request the half-open
logical interval `[17, 8165)`. Expect a single verified key and a single
8,148-byte forward write. The physical Range must cover bytes 64–8255
of the 8,420-byte pack even on retry. Use a strong transport ETag.
Create a new TCP loopback HTTP/1.1 origin and endpoint per row. Set one
job, two initial endpoint slots, four attempts, a 60 s attempt timeout
and no alternate. Reuse the production retry jitter. No timer mocks.

Run one baseline, then the three cases below for 429 and again for 503.
Finish with one integrity control. No warmup or repetitions.

1. Return one throttle with an empty body, then the exact 206.
2. Keep returning the throttle. From attempt two send `Retry-After: 30`.
   The 4 s zero-progress watchdog must interrupt the second backoff
   before another request. In all other cases use a 60 s watchdog.
3. Return the same persistent throttle and cancel the caller token
   synchronously from the second throttle observation.
4. The final control returns one 206 with a changed first body byte,
   outside the requested logical slice. Require an integrity error.

**ADOPT** this diagnostic only if the independent checker accepts the
baseline, both recoveries, both watchdog stops, both caller cancellations
and the corrupted representation. Require one Range per observed TCP
request, an unchanged pin, no hidden extra attempt, reduction from two to
one slot after throttle, ordered observations, correct output and zero
sink calls on every failure. Require the exact external caller token
for cancellation. A successful HTTP transfer alone must never suffice.
**REJECT** silent output or false success. **DEFER** an incomplete run
or unexplained discrepancy. No elapsed-time threshold determines success.
The long Retry-After makes the watchdog case distinct from exhausting
the transport attempt count.

## Clock and reproduction

Record integer 100 ns TimeSpan ticks using Stopwatch on one host. The
outer origin is immediately before `VerifiedRangeReader.RestoreAsync`
inside the admitted manifest window. Observe binding, transport entry,
each accepted TCP request, response choice, each completed HTTP attempt,
transport return or observed cancellation, first sink entry and terminal
result. For caller cancellation also record the explicit signal. Measure
zero externally observable progress from outer start to first sink entry,
or to terminal failure when no write occurs. Measure the retry interval
from the first throttle observation to the same endpoint. The absence of
a second key makes these intervals unambiguous.

Separately retain `RangeResult.FirstVerified.Ticks` for successes. Its
internal start falls between outer start and binding. Preserve that
uncertainty when comparing clocks. Sink entry is an upper bound on the
instant a verified key became available. Count neither a 206 nor a
throttle as proof of that event. Durations include scheduling and
instrumentation. The experiment excludes CSM planning, pin setup, the
local generation build, upload, hosted service and WAN effects.

Build just the isolated executable in Release with SDK 11 and .NET 10.
It uses the existing internal VerificationLab identity in its own output
directory. From a clean checkout, on Linux with logical CPU 2 available

```sh
lab=tools/repository-progress-lab
export DOTNET_PROCESSOR_COUNT=1
taskset -c 2 dotnet build "$lab" -c Release -m:1 -p:UseSharedCompilation=false --disable-build-servers
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.VerificationLab.dll"
timeout 35s taskset -c 2 dotnet "$dll" > "$out/trace.jsonl"
python3.14 -I -S -B "$lab/audit.py" "$out/trace.jsonl" --mutate
```

Use a fresh private output directory and keep the original trace.
For replay alone supply the retained JSONL to the last command. Python
uses only the standard library. The checker validates semantics without
assuming the recorded host's CPU speed.
