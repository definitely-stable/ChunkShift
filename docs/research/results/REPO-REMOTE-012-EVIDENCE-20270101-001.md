# REPO-REMOTE-012 · verified progress through HTTP throttling

**REPO-REMOTE-012/EVIDENCE-20270101-001** · 2027-01-01 · Refs #13 and #148

**ADOPT** this one-key diagnostic and its offline replay. Both successful
retries delivered exactly one verified slice. Both persistent throttles
stopped at the reconstruction watchdog. Both caller cancellations
preserved the caller token. All five failed restores made zero sink
calls, including a transport-successful 206 with a changed byte outside
the requested slice. **DEFER** policy changes and latency claims.

[Protocol](../../../tools/repository-progress-lab/README.md) ·
[Worker](../../../tools/repository-progress-lab/Program.cs) ·
[Independent check](../../../tools/repository-progress-lab/audit.py) ·
[Reconstruction contract](../../architecture/REPOSITORY-RECONSTRUCTION-148.md)

## Rule and execution

A throttle or completed HTTP request alone must never count as a verified
key. The [frozen protocol](../../../tools/repository-progress-lab/README.md)
at `dfecdb7` required the eight outcomes, exact Range, unchanged validator,
bounded attempts, reduced concurrency, consistent clocks and exact writes.
An unexplained or incomplete trial defers adoption. Unverified output
rejects the path. No speed threshold. One retained run, no exclusions,
no warmup and no repetitions.

`REPO-REMOTE-012/RUN-20270101-001-147d4d5-linux-x64` ran on the clean
`147d4d580fa7c0f4c3cdde429ca6ee6e151dfa31` tree. Core and Repository
were built at `dfecdb7` with untracked lab files. That initial build stopped
at CA1861 in the worker before execution. The worker's status array was
moved to a static field. After committing, the worker was built with
`--no-restore --no-dependencies` against those same libraries. Product
sources at both builds match `cf52ee5`. The run record pins all assemblies,
source files and source trees. SDK 11.0.101, .NET 10.0.16 Release JIT,
CPython 3.14.10, Debian 13 Linux x64, shared AMD EPYC 9V74, one CPU (2).
The entire process including setup and two watchdog waits took 10.373 s
wall and 1.723 s CPU with peak RSS 62,988 KiB.

One pinned direct-A generation, one indexed CSM and one 8,420-byte
Raw Fixed24 pack. Each restore used a fresh TCP loopback origin and
endpoint. For the logical interval `[17, 8165)` the client requested
`bytes=64-8255` with the same strong ETag each time. The 14 observed
GETs matched 14 application sends including six retries. There were
five 429 and five 503 responses with empty bodies. The four 206 bodies
totalled 32,768 bytes. The endpoint limit fell from two to one on the
first throttle. Only one job was active at any time.

## Observations

All times are milliseconds, retaining the recorded 100 ns ticks. The
outer clock begins immediately before the range reader receives its
already planned slices. **Visible wait** ends on first sink entry or,
if no write occurs, at the terminal exception. **After throttle** uses
that same endpoint but begins at the first throttle observation.
**Until retry** runs from that observation to receipt of the next TCP
request at the origin. It includes scheduling and transport. **End**
is the outer terminal time. A dash means the event did not occur.

| Responses | Result | Until retry | After throttle | Visible wait | End | Output B |
|---|---|---:|---:|---:|---:|---:|
| 206 | verified | — | — | 269.6301 | 276.1231 | 8,148 |
| 429 → 206 | verified | 63.9517 | 65.2492 | 73.9763 | 74.0130 | 8,148 |
| 429 → 429 | watchdog | 60.7485 | 4,008.8116 | 4,012.6034 | 4,012.6034 | 0 |
| 429 → 429 | caller | 58.5626 | 59.2162 | 63.1589 | 63.1589 | 0 |
| 503 → 206 | verified | 65.7450 | 66.7894 | 92.5503 | 92.5884 | 8,148 |
| 503 → 503 | watchdog | 52.8002 | 3,998.5197 | 4,006.4979 | 4,006.4979 | 0 |
| 503 → 503 | caller | 85.5917 | 93.8648 | 107.1889 | 107.1889 | 0 |
| 206 with byte 64 changed | integrity | — | — | 11.9981 | 11.9981 | 0 |

The second persistent throttle requested a 30 s backoff. The 4 s
watchdog covered the wait with no third request. The transport observed
cancellation at 4,007.8642 and 4,006.2476 ms for 429 and 503. The
attempt deadline was 60 s and four attempts were available. In the
separate caller cases, the signal followed the second throttle at
62.8994 and 106.8238 ms. The caller saw cancellation 0.2595 and
0.3651 ms later. No cancelled call returned a successful result.

### What the clocks prove

The reader exposes `RangeResult.FirstVerified` as a duration from an
internal timestamp. Its exact recorded values were **247.5257 ms**
for baseline, **73.9379 ms** for 429 → 206 and **92.5048 ms** for
503 → 206. That timestamp lies between outer start and the first pack
binding. The trace records both bounds, transport completion and sink
entry. Sink entry is the first externally visible verified delivery.

For internal duration `D`, binding time `B`, completed read `R` and
sink entry `S`, the verification event on the outer clock lies between
`max(R, D − 1 tick)` and `min(S, B + D + 1 tick)`. After subtracting
the first throttle observation, this gives **65.2107–65.2492 ms** for
429 and **66.7438–66.7894 ms** for 503. The production API cannot
locate the exact absolute event more closely here. Attempt completion
itself is insufficient. The damaged frame reached HTTP success at
10.9945 ms and failed integrity at 11.9981 ms without output.

## Evidence and offline replay

| Record | SHA-256 |
|---|---|
| [Environment, build and run](data/REPO-REMOTE-012-20270101-001/run-001.json) | `d5e08f0e49e8436c2501282697d347baeba23c89e6d3d7947cb2ca30a20f28e2` |
| [Raw timeline](data/REPO-REMOTE-012-20270101-001/trace-001.jsonl) | `35c69163b1b579c72947017216a27f1de32925e46e785418a6a1f10e6690a241` |
| [Derived ticks and controls](data/REPO-REMOTE-012-20270101-001/audit-001.json) | `548f06c578f10532434123a278a615969cff45c2f18fb83268cb97eec8206e92` |

From the repository root, offline with Python 3.14

```sh
set -eo pipefail
lab=tools/repository-progress-lab
data=docs/research/results/data/REPO-REMOTE-012-20270101-001
python3.14 -I -S -B "$lab/audit.py" "$data/trace-001.jsonl" --mutate |
  cmp - "$data/audit-001.json"
```

The verifier reconstructs the complete pack and damaged variant,
including the Castagnoli checksums, and derives the expected slice
independently. The output SHA-256 was
`5811fe85030a69be3720e221cfaadf58c4ec384dacd2b2c063be076fb2f14173`.
All 22 altered records were rejected by semantic checks alone.

This single-host check isolates the first key. Multiple keys progressing
while others stall, cross-window stalls and hosted endpoints need separate
evidence. The first row includes cold runtime work. Shared scheduling,
retry jitter and instrumentation make these rows unsuitable for tuning
timeouts or comparing speed. No pack format, index, transport policy or
production code changed.
