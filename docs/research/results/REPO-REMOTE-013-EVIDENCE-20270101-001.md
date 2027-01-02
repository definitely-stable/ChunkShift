# REPO-REMOTE-013 · Required frames before optional gaps

**REPO-REMOTE-013/EVIDENCE-20270101-001** · Refs #148 and #13

**ADOPT** reserving mandatory coverage before filling positive gaps.
Keep zero as the unpriced policy. **DEFER** a universal remote price or
overfetch allowance. No Fixed24, direct A or transport default changes.

[Protocol](../../../tools/repository-gap-lab/README.md) ·
[Trace](data/REPO-REMOTE-013-20270101-001/trace.json) ·
[Run and input hashes](data/REPO-REMOTE-013-20270101-001/run.txt)

## Failure and correction

A policy allowing each inexpensive bridge could reject a valid window.
The earlier planner charged optional gaps in each pack before it knew
how many mandatory bytes remained in the same or another pack. The
new `OptionalGapsCannotStarveRequiredFrames` regression failed in all
three cases on the implementation at `cf52ee5` on .NET 10. The single
and two-pack greedy cases and the two-pack primary case all reported
`Transfers exceed the window`, despite only 2 MiB of required bytes.
This regression used geometry without sending payload requests.

Reserve the complete union of required intervals, including any proof
alignment. In a separate pass spend the spare bytes across the selected
packs in deterministic order. The caller can set `ExtraBytes` below the
available remainder. A positive gap has to save at least one request
after endpoint splitting. Combining touching runs before pricing is
significant. A gap that looks cheap for a one-byte neighbor can save
nothing when the neighbor has a contiguous tail.

Regression coverage also checks zero budget, one byte below the gap,
exact fit, an invalid ceiling, the contiguous tail, an interrupted
binding before dispatch and a forbidden dictionary flag on a range
with a matching stored CRC. Focused Release results were 282/282 on
both .NET 10 and 11. The dictionary and cancellation controls produced
no output. The dictionary case was rejected before decoder invocation.

## Actual single-range GETs

Each row requested the same 32 unique keys in one 2 MiB window against
a newly opened loopback session and the same two immutable packs. The
4 MiB read cap allows four useful frames at most. A 1 MiB cap cannot
fit two, even though its size is greater than the 960 KiB gap. All
seven rows reached concurrency two with zero retries.

| Profile | GETs | Fetched bytes | Fetched / useful |
| --- | ---: | ---: | ---: |
| Exact | 32 | 2,097,152 | 1.0000 |
| Price one byte below one gap | 32 | 2,097,152 | 1.0000 |
| Exact price, no extra bytes | 32 | 2,097,152 | 1.0000 |
| Exact price, 2 MiB allowance | 30 | 4,063,232 | 1.9375 |
| Exact price, whole remainder | 18 | 15,859,712 | 7.5625 |
| Exact price, 1 MiB read cap | 32 | 2,097,152 | 1.0000 |
| Repeat 2 MiB allowance | 30 | 4,063,232 | 1.9375 |

Fourteen 983,040-byte gaps fit after reserving the useful bytes.
A fifteenth would exceed 16 MiB. Buying every locally eligible gap
would cost 24.5 MiB including the useful data. Even a valid plan can
waste bandwidth when the per-request price is optimistic. Prefer a
measured price, an explicit budget and, where qualified, a disjoint
transfer strategy. These results are specific to single-range reads
on this deliberately sparse placement.

## Reproduction and limits

`REPO-REMOTE-013/RUN-20270101-001-131f20b-linux-x64` used a clean tree
with SDK 11.0.101, .NET 10.0.16, CPython 3.14.10 and CPU 2 on a shared
Linux x64 host. The process took 1.194 s wall and 1.149 s CPU, peak RSS
148,460 KiB under a 384 MiB managed heap limit. These measurements
describe the capture and do not rank the policies by speed. Download
counts exclude headers, initial publication and local index admission.

```sh
lab=tools/repository-gap-lab
dotnet build "$lab" -c Release
DOTNET_PROCESSOR_COUNT=1 DOTNET_GCHeapHardLimit=18000000 \
  timeout 90s taskset -c 2 dotnet "$lab/bin/Release/net10.0/ChunkShift.Repository.VerificationLab.dll" > trace.json
python3.14 -I -S -B "$lab/check.py" trace.json
python3.14 -I -S -B "$lab/check.py" docs/research/results/data/REPO-REMOTE-013-20270101-001/trace.json
```

The independent replay regenerated both complete physical pins, the
logical digest and the expected spans without invoking .NET. It rejected
12 trace mutations. Keep the ordering and the two byte budgets separate
from the chosen test topology. This experiment cannot establish the
network cost of R2, WAN latency, a general replica-selection optimum or
the memory usage of arbitrary deployments.
