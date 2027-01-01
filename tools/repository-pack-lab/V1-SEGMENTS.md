# REPO-INDEX-006 · Direct immutable segments, recovery and scale

Refs #145. This short Linux x64 Release JIT experiment tests the
[direct A candidate](../../docs/architecture/GLOBAL-INDEX-V1-CANDIDATE.md).
Fixed24, the full key and digest, sparse alternate locations, structural
checks and bounded sorting stay enabled. There is no comparison with B
or a claim about a frozen repository format.

## Decision rule

Before retaining any measurements, require exact reference answers, all
independent checks and byte equations, at most one segment open per touched
stable range in a sorted batch, and no reopened image for repeated local
point reads. Reject a correctness failure. Record a failed resource gate
even when every answer is correct. The short screen passes only with
physical 1M, 10M and 100M synthetic indexes and all of the following.

* At most 64 bytes per primary before auxiliary tables and copies, per R0.
* At most 72 bytes per distinct key including tables, all segment and
  catalog framing and up to 10% copies **in the local synthetic layouts**.
  Report pack-table fan-out separately, including the case that exceeds 72.
* At most 64 MiB of simultaneously active image bytes in these workers and
  peak process RSS at most 1 GiB **per C# worker**. Include query storage,
  managed runtime, garbage awaiting collection and measurement harness in
  that RSS. The separate Python decoder has its own limits. It retains up
  to one million reference frames for a full map comparison.
* Rebuild writes no more than 92 scratch bytes per input row on these
  profiles, with at most 16 readers. Report the separate admission pass.
  Multiple merge passes for larger sets have different costs.

This is a functional and resource gate. A single measured operation per
cell cannot select a production latency policy. Production adoption and
format freeze remain DEFER even if the screen passes.

## Execution

Use a clean checkout, Python 3.14 and .NET 10. Run from the repository root.
Keep at least 9 GiB free outside Git. Every study worker starts in a fresh
process with `DOTNET_TieredCompilation=0`. Use a new sequence for a new run.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_index_process.py"
root=$(mktemp -d)
python3.14 -B "$lab/v1_segments.py" "$root/run" --sequence 001
python3.14 -B "$lab/v1_segments.py" "$root/run" --audit
```

Optionally pass `--packs <existing V1-SCALE root>` for identical prebuilt,
explicitly numbered inputs. Pin SHA-256 over concatenated pack SHA-256s in
numeric order before and after the study. The generator and exact pins
are in [V1Scale.cs](V1Scale.cs) and [the driver](v1_segments.py).
All timings exclude Python. Save raw costs, memory, checks, environment
and source fingerprints. The offline audit recomputes accounting, limits
and cross-worker relationships from the record. It does not rerun I/O.

## Recovery

Rebuild the [scale fixtures](V1-SCALE.md) in deterministic shuffled order
(seed 145), one worker per row. Use the actual Pack v1 verifier, external
sort with 65,536-row runs and fan-in 16, immutable segment writer, flush
and catalog writer. Record wall time, process CPU, managed allocations,
runs, peak concurrent scratch bytes, total writes and maximum readers.
Reopen the catalog and time structural admission independently. Validate
each physical location against independently decoded packs with
[v1_segment_oracle.py](v1_segment_oracle.py) after the workers finish.

| Profile | Suite | Packs | Frames | Additional copies | Max locations per segment |
|---|---|---:|---:|---:|---:|
| blake | BLAKE3 | 16 | 4,000 | 400 | 1,000 |
| mixed | SHA-256 | 128 | 64,000 | 6,400 | 8,000 |
| ceiling | SHA-256 | 1,024 | 1,000,000 | 0 | 250,000 |

For mixed, rebuild even and odd packs into a separate directory. Add odd
segments as L0 over even L1, select both generations, time metadata-only
compaction and require the complete ordered list of output descriptors
to equal the clean rebuild. Count selected input bytes and new output
segment bytes excluding catalogs, control files and physical file-system
amplification. Recheck all compacted answers independently.

## Scale and queries

Generate **metadata only**. Rank r has big-endian prefix `r << 34` and a
deterministic 24-byte tail. Tags in the low prefix bits distinguish an
exact key (0), in-between miss (1), pack identity (2) and descriptor digest
(3). A synthetic Raw frame has both lengths 1, CRC32C of a zero byte and
offset 64 plus ordinal. No logical payload or authenticated content claim
attaches to these placeholders. Group 4,000 adjacent ranks per pack.

Run one cumulative series, 500,000 sorted keys per segment. Write 2, then
18, then 180 *new* immutable images. Time each increment including its
new full catalog. Count one active generation each time. Cross-check
logical size, allocated filesystem blocks and every range endpoint.
Stop at 10M if elapsed time there plus ten times the second increment's
build and spread cost plus five seconds exceeds 90 seconds. If stopped,
mark 100M unmeasured and fail the physical scale gate. No latency or RSS
projection is allowed.

* Time a fresh catalog open. Time one successful point on an empty
  application view, prime a miss, then record 256 individual operations
  at `7919 × i mod 500000` with every fourth key absent. Check every
  result after timing. Report nearest-rank p50 and p95 of the warm samples.
* On fresh views request 1,000, 10,000 and 1,000,000 distinct sorted keys
  in the same first million ranks. Use rank `floor(i × 1000000 / Q)` and
  make each fourth key absent. Require 75% hits and exactly two opens.
* On another fresh view spread 1,000 keys evenly over all S ranges. Use
  first and last keys and evenly spaced interior hits plus a miss just
  past each last key. Require 1,000 − S hits and exactly S opens. This
  exercises every physical image once per snapshot with full integrity
  and structure checks. Its hit rate differs from the local workload.
* Prepare queries outside timing. Batch timings include validation, file
  access and a streaming sink checking result positions, identities and
  every physical field against the formula. No output array is retained.
  Empty application views can benefit from warm OS pages. No cache drop,
  memory mapping, remote requests or NAS are involved. Linux process minor
  and major faults cover all mappings and runtime activity. Resident bytes
  of mapped segment files are inapplicable here.

Use another worker for 1M keys with an additional location on no keys or
on ranks divisible by 1,000, 100 or 10. Keep two ranges. Pack the copies
into separate packs of up to 4,000 per range. Check all 1M queries and
every extra address. Require byte-identical zero-copy catalogs across
workers. Measure exact coverage and image bytes.

## Billion-key projection

For 2,000 ranges and 250,000 packs of 4,000 frames, project
`96 + 208S + 62N + 34C + 76ΣPᵢ`. Compare 125 local packs per range
with all 250,000 packs in each range. The latter is feasible when every
pack contributes exactly two frames to every range. Physically construct
and open only its **last** range in a separate worker, check all 500,000
point addresses at ordinals 3,998 and 3,999 and independently sample
its column boundaries. Never publish this incomplete set. Both full 1B
numbers are analytical estimates.
