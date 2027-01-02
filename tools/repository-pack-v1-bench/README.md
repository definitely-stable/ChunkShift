# Repository Pack v1 benchmark

Lab-only runner for [REPO-PACK-001](../../docs/research/REPO-PACK-001-FIXED24-PROTOCOL.md)
and #144. Its alternative table layouts never enter the production parser.
The shared controls and inputs address #138 and provide evidence for #145.
The [Pack lab](../repository-pack-lab/) owns independent decoding and fuzzing.

## Running

Use Python 3.14, the .NET SDK allowed by the checkout and the local NativeAOT
toolchain. Run in a quiet, clean checkout. Use a fresh directory outside
the checkout for each output and a new three-digit serial for each run.
The driver selects a matching host RID, builds Release with warnings as
errors, runs children serially with tiered compilation disabled and audits
the results. Supported hosts are Linux x64 and ARM64, and Windows x64.

From the repository root, a small Linux wiring check is

```bash
python3.14 -B -m unittest discover -s tools/repository-pack-v1-bench -p "test_*.py" -v
python3.14 -B tools/repository-pack-v1-bench/run.py --mode smoke --engine jit --serial 901 --out /tmp/pack-smoke-jit
python3.14 -B tools/repository-pack-v1-bench/run.py --mode smoke --engine aot --serial 902 --out /tmp/pack-smoke-aot
```

For retained data, run each lane separately. Replace the storage description
with the actual configuration. On Windows use the same arguments with a
native Python 3.14 executable and a fresh path under the user temp directory.

```bash
python3.14 -B tools/repository-pack-v1-bench/run.py --mode full --engine jit --serial 001 --out /tmp/pack-full-jit --storage "Linux cloud overlay"
python3.14 -B tools/repository-pack-v1-bench/run.py --mode full --engine aot --serial 002 --out /tmp/pack-full-aot --storage "Linux cloud overlay"
python3.14 -B tools/repository-pack-v1-bench/audit.py /tmp/pack-full-jit --output /tmp/pack-jit-summary.json
```

Allow several GiB for generated data, SDK artifacts and transient files,
and up to several hours per full engine. No administrator access, cache
drop or network storage endpoint is needed. A section subset is useful for
local investigations, e.g. `--sections micro,matrix`. Identify exclusions
in any evidence record. Smoke runs have one round, reduced workloads and
64 probes and are ineligible for a decision. A full lane has six rounds,
384 path workers, 72 one-pack file-size checks, six micro workers and one
preparation worker. Starts are independent processes. A failed gate stops
the driver. Preserve failure details before rerunning with a fresh serial.

## Measurement receipts and hosted replay

The [manual workflow](../../.github/workflows/repository-pack-v1.yml)
reserves [seven serials per attempt](../repository-pack-lab/PACK-V1.md#manual-long-campaign-and-receipt).
The hosted job adds `--hosted`. It checks the checked-out SHA, workflow
dispatch, attempt, serial, runner image, architecture and engine together.
A complete lane validates all 463 worker records. Accelerated lanes on
the selected hosts require `sse42-x64` or `arm64-crc`. A local portable
fallback remains useful for diagnostics.

Once the initial manifest exists, [the driver](run.py) records the current
stage and cell outside the timed process. An ordinary failure preserves
the count of successfully validated cells, the error type, a child exit
code when available and SHA-256 digests of the files that survived.
A rejected observation can be present in the raw log without counting as
completed. Cancellation, host or storage loss can leave no receipt at all.
Only a passed receipt with all files is eligible. Keep failed attempts
separately. Never concatenate rows from different attempts.

Use the successful workflow logs as an independent source of the seven
`receipt.json SHA-256` values. Retain the artifact ZIP digests separately.
Extract each selected artifact outside a clean checkout at the reviewed
commit into a directory named exactly like the artifact. Use the same
`GITHUB_RUN_ID`, checkout and first serial for all seven. A partial rerun
can supply a **whole** replacement lane from another attempt. The
selection is explicit and the verifier never chooses an attempt for you.

| Position | Artifact prefix | Expected engine |
| ---: | --- | --- |
| 0 | `pack-v1-ubuntu-24.04-jit` | Linux x64 JIT |
| 1 | `pack-v1-ubuntu-24.04-aot` | Linux x64 NativeAOT |
| 2 | `pack-v1-ubuntu-24.04-arm-jit` | Linux ARM64 JIT |
| 3 | `pack-v1-ubuntu-24.04-arm-aot` | Linux ARM64 NativeAOT |
| 4 | `pack-v1-windows-2025-jit` | Windows x64 JIT |
| 5 | `pack-v1-windows-2025-aot` | Windows x64 NativeAOT |
| 6 | `pack-v1-differential` | Linux x64 Python and JIT |

Append `-attempt-N` using the corresponding attempt number. Supply
`selection.json` outside the checkout with this structure. Replace every
placeholder with a trusted value. Numbers are decimal strings.

```json
{
  "dispatch": "<run ID>",
  "head": "<full commit SHA>",
  "first_serial": "<first serial>",
  "selected": [
    {"attempt": "1", "sha256": "<receipt 0 digest>"},
    {"attempt": "2", "sha256": "<receipt 1 digest>"},
    {"attempt": "1", "sha256": "<receipt 2 digest>"},
    {"attempt": "1", "sha256": "<receipt 3 digest>"},
    {"attempt": "1", "sha256": "<receipt 4 digest>"},
    {"attempt": "1", "sha256": "<receipt 5 digest>"},
    {"attempt": "1", "sha256": "<receipt 6 digest>"}
  ]
}
```

```bash
python3.14 -B tools/repository-pack-v1-bench/campaign.py "$artifacts" "$selection"
```

[Replay](campaign.py) checks the selected receipts and their raw files,
runs the schedule and accounting audit for each engine, reproduces every
summary and checks the differential receipt. The build mode, worker filename, executable hash entry, runtime and seeds
must match the declared job. The locked inputs, logical map hashes and
probe digests must match [the existing 005 schedule](../../docs/research/results/data/REPO-PACK-001-20261230-002/README.md)
on every runner. Only the logical witnesses are compared across encoders. Replay also
requires increasing worker timestamps, positive durations, distinct
worker responses and the protocol's forward and reverse order within
a round. These checks detect accidental reuse. They cannot establish
independent timing on an untrusted runner.
Fresh assembly inputs and probe results must agree within each identical
set of binary hashes. Different assemblies stay in separate groups.
A successful replay establishes consistency with those trusted digests.
It cannot attest to an endpoint, reproduce a measurement, prove that a
workflow was authorized, or approve a format decision. The historical
005 and 006 captures predate these receipts and remain historical.

## Lanes and inputs

| Lane | Work |
| --- | --- |
| `p0` | Historical private raw writer and verifying opener |
| `raw` | Candidate v1 Raw, portable CRC32C |
| `z3` | Candidate v1, zstd L3 with 500 bps minimum savings including the 60-byte entry |
| `rawh`, `z1h`, `z3h` | Candidate with requested accelerated CRC and Raw, L1 or L3. Record the effective backend in `Host.Crc` |
| `p0size`, `rawsize`, `z1size`, `z3size` | Single-file P0 and v1 measurements for A2.4d recalculation. Use strictly-smaller compression and exclude these timings from repeated results |

**micro** uses matched logical records, checked 64-bit Fixed32 controls and
full-key search, including misses. A scan consumes metadata only.
`scan-keys` also consumes 32 bytes of key per physical record. Direct
hash-sorted rows and split-column variants retain physical access through
a reverse map. The materialized control stores widened records. The CRC
inputs match the byte counts of each domain. They are synthetic in-memory
fixtures.

**matrix** uses the pre-freeze FastCDC mixed workload at four physical
targets. **stress** adds a one-byte final chunk, low entropy and incompressible
FastCDC inputs and 65,537 declared unique eight-byte objects. The last case
forces rotation at the count limit. All four FastCDC inputs, including
mixed, are rescanned during forward write. At 32 MiB mixed,
`Ingest` separately times the direct coordinator and new ingest through their
respective completion points. The latter includes a disk flush, a second
verification and atomic installation.

**replay** uses the unchanged A2.4d generator, first-occurrence deduplication,
disjoint holdout and CSCLAB03 writer through linked sources. The path worker
consumes the resulting ordered, declared objects. Synthetic sizes and
payload and ordered-key hashes are pinned by [corpus-lock.json](corpus-lock.json).
Fresh .NET binaries come from five Release assemblies of the compression lab
in the original order, with fresh digests in each run. They depend on the
revision, build configuration and SDK. The runner requires all five.

For fixed boundaries, CSCLAB03 bytes are stored payload plus 200 + 68N + 32G.
The two pack models charge 168 + 68N or 168 + 60N and add 32G only for the
grouped counterfactual when G differs from N. `savings68` and `savings60`
use matched measured raw denominators. `savings60_vs_p0` keeps the historical
P0 denominator. `actual_v1` and `actual_savings` come from separate real v1
files at levels 1 and 3. Encoder output is allowed to vary. Grouped results
have no wire-format status. Replays use regenerated data and cannot recover
historical observations from rounded figures.

## Reading the evidence

Keep `manifest.json` and `raw.jsonl.gz` together. The former binds run, host,
build, source, binaries, corpus generation and raw digest. The latter stores
the complete ordered schedule, counters and unrounded times. Ticks are in
`Host.Frequency` units unless the field names say otherwise. Retain the
manifest hash printed by the driver. `build.log` is diagnostic.
`summary.json` is regenerable with `audit.py` from the measured revision.

* The summary uses `[median, min, max]` over the six independent rounds,
  including ratios taken **within** matched rounds. Read the protocol
  before interpreting intervals. Times are seconds, microseconds or
  nanoseconds as indicated. Allocations and peak memory are bytes.
  CPU uses 100 ns ticks in the raw data. Quantiles are nearest ranks of
  individual warm verified reads. Batch means appear only as means.
* `write_gibs`, `ingest_gibs` and restore rates use original bytes.
  Verify and rebuild use physical bytes. Transfer rates use source stored
  bytes and charge transfer writing alone. Transfer totals also include
  separate source preparation and destination verification. The copy
  lane checks exact stored bytes, identical per-frame metadata with
  fixed boundaries and zero encoder and decoder invocations during copy.
* `file` uses production positional I/O for v1. `mmap` supplies read-only
  views to its general stream path. P0 first open includes verification.
  P0 ordinal access uses an already extracted physical array. All probes
  begin with the owning pack known. Repeated
  tail and structural-open timings use only v1. First-open totals include
  handle setup for all packs. The first frame per pack is read after
  opening. Per-file Linux eviction and residency checks record cache
  state before first access and after warming. Other hosts explicitly
  report unsupported cache control.
* A separate stream wrapper checks exact intervals on every pack for tail,
  structural open and last-frame read. Its API read counts can exceed the
  logical request count on short reads. No syscall count is inferred.
  The #148 remote estimate assumes known lengths, one header, suffix and
  index request per touched pack, then one stored range per request.
  Fetch and decode amplification divide stored and decoded frame bytes by
  requested logical bytes. Raw counts towards materialized decode bytes.
  Codec counters distinguish actual zstd calls.
* The process peak includes warmup, buffers, runtime, diagnostic journal,
  GC, OS and mapped pages. `write_peak` samples the process high-water mark
  after writing. Open, restore and rebuild report further cumulative peaks.
  These process samples include prior operations. Separate per-frame
  backing-array sizes follow directly from the measured physical maps,
  including the maximum simultaneous stored and raw verification arrays.
  Writer metadata and candidate scratch are independent v1 backing-store
  high-water measurements including growth. The v1 writer
  sorts in place. The P0 writer exposes no corresponding metadata counter.
  Per-index storage includes a 4N reverse map. The preparing process and
  the auditor are outside the path worker's allocation measurements.
* The binary profile isolates per-frame CRC, logical key verification and
  verification with fresh versus reused decoders. It uses preloaded bytes
  of the first largest frame and shared output scratch. Its measurements
  inform investigation of a regression, separate from file-read latency.

Publish conclusions only in a reviewed evidence record with exact run
identifiers, platform limitations and failed or omitted lanes.
