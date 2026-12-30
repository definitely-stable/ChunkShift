# Core and Patching consumer checks

Read the [paired protocol](../../docs/benchmarks/CORE012-PAIR-PROTOCOL.md)
and [additional comparisons](../../docs/benchmarks/CORE012-SECONDARY-PROTOCOL.md).
The tests below build private, unpublishable experimental packages. They
never edit an existing checkout, update the version train or publish a feed.
Run at a clean revision in a full clone. Use a fresh directory **outside**
the checkout and a unique batch for each package build. Keep all failed runs.

## Setup

Install SDK 10.0.405 (allowed by `global.json`), .NET 8.0.34, Git and Python 3.14
with `compression.zstd`. Linux NativeAOT needs a system compiler and the
usual linker and zlib development files. The paired collector and evaluator
also run under Python 3.12. Record the SDK, actual runtime patch versions,
CPU model, processor limit, OS, memory limit and storage before comparing.
The workflow captures the application graph, JIT diagnostics, program outputs,
source digests and raw measurement rows. Never run other builds or experiments
alongside a timed block.

```bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
work=$(mktemp -d)
d=benchmarks/core012
python3.14 -m unittest discover -s "$d" -p 'test_*.py'
python3.14 -m unittest discover -s tools/release-compat -p 'test_*.py'
python3.14 -m unittest discover -s tools/csp-fixtures -p 'test_*.py'
python3.14 "$d/feed.py" --out "$work/feed" --nuget
```

The feed pins ILLink and the 8.0.34 reference packs, including the Windows
desktop targeting pack. Keep the online compiler restore audited. Its
ILCompiler and runtime graph must match 10.0.16. Historical screens using
SDK 10.0.204 are separate data and do not qualify a current AOT build.
The older runtime package used as input below supplies data bytes only.

For offline use replace `--nuget` with `--mirror /flat/nupkg/directory`.
The immutable control is the two signed packages from nuget.org, version
0.1.1. Keep the two runtime packages used as corpus inputs in the mirror.
The tool checks SHA-256 of every staged archive. The actual consumer is
built from the same C# source in isolated directories. Exact package
versions, single-source copies, private caches, assets, lock files and
loaded runtime DLL paths and digests are validated independently.

## Reduced combination

```bash
python3.14 "$d/qualify.py" --mode contract --scope cleanup \
  --rid linux-x64 --out "$work/check" --batch test01 --mirror "$work/feed"
```

By default NativeAOT can restore compiler packs from nuget.org. Use
`--compiler-feed /path/to/offline-compiler-packs` for offline execution.
The JIT client uses the pinned input feed and the selected local pair.
The supported RIDs are `linux-x64`, `linux-arm64` and `win-x64`. See the
[manual workflow](../../.github/workflows/core012-consumers.yml) for the
4 GiB source, no-swap cgroup and comparison between hosts. It has read-only
permissions and no publication step. Windows runs JIT. The two Linux hosts
also run the trimmed NativeAOT clients and the real delayed write fault.

| Scope | Composition |
| --- | --- |
| `cleanup` | Pending-file cleanup only, old scanner and verification surface |
| `dispatch` | Also enable automatic FastCDC dispatch, old I/O |
| `integrity` | Also enable the integrity method and its boundary flag, scalar scanner |
| `sequential-integrity` | The same additive API with the sequential implementation on all streams |
| `dispatch-integrity` | Both options, old I/O |

All four use the 0.1.1 API validation baseline, Blake3 3.0.2 and
ZstdSharp.Port 0.8.8. The composition selects reviewed blobs from the
engineering history and records every changed, removed and retained source.
The test-only encoder hooks and the extra assembly-level internal access
for benchmarks are absent. Each library keeps access for its test assembly.
The historical pipeline is accepted
only with the later ownership fix. Unreviewed product tree IDs stop the
build. `pair.json` and `sources.json` identify what was built. A reduction
is a rehearsal, never an instruction to copy an existing project.

The pilot compares 36 outcomes per TFM and pair, including short reads
and delayed handlers. The separate [compatibility harness](../../tools/release-compat/README.md)
checks 12 producer, client and TFM combinations including the unrecompiled
client. A net10.0 direction requires all 24 scans, 48 CSMs, four plans
and 112 Apply outcomes. Every Linux launch reproduces the 56 failures
on the old implementation and requires zero residual temporary files
after the same 56 failures on the local pair.

To measure a single comparison on a dedicated host set `--mode` to `pair`,
`patch`, `dispatch`, `encoder` or `verify` and supply a fresh `--number` (1–999) and
`--tfm net8.0` or `--tfm net10.0`. Use a new output and batch. Patching
requires net10.0. Verification requires a scope containing integrity.
Dispatch confirmation requires exactly `dispatch` and prepares a second
scalar build of the same revision. The driver runs the consumer contracts
before measuring. Only a complete successful workflow including
the cross-host comparison can count toward hosted confirmation.

The [encoder comparison](../../docs/benchmarks/CORE012-WRITER-PACKAGES.md)
requires `--scope cleanup`. A is `selected`, B and C are experiment-only
packages. All three are built from the same commit and must pass the
36-case pilot against the published pair. Only A runs through the full
smoke, producer/consumer and staged source checks in this comparison.
Any transfer of B or C requires separate full qualification.

For the [sequential-only comparison](../../docs/benchmarks/CORE012-SEQUENTIAL-VERIFY.md)
use `--scope sequential-integrity --mode verify`. This composes the
existing sequential path on every stream in a fresh source copy. Each
framework requires thirty blocks, also specify `--n 30` if calling
`collect.py` separately. The [two reviewed diffs](../experiments/core012-sequence/README.md)
pin source and test changes. The default `integrity` scope keeps both
paths and the original worker tests. Retain its observations separately.

## Exercising the same source as the packages

After qualifying the pair, use the same clean checkout and its completed
output directory. Run this outside all timing windows. The hosted check
uses the workflow run number on every architecture.

```bash
python3.14 -B "$d/check_stage.py" --work "$work/check" --run-number 137
```

For an offline test dependency mirror add `--feed /flat/nupkg/directory`.
The driver reconstructs the source, checks it against the package build,
and creates a temporary solution for Core, Patching and their test suites.
It records exactly which tests refer to absent experimental hooks or options.
It restores the earlier strict-only cases and scanner read-size assertions
when the corresponding implementation is selected. A scalar-only package
requires the JIT positive control and forbids any vector resolver hits.

The driver checks the requested scope against the source and package
record. A passing TRX must include the applicable scanner and verification
classes, all six Patching suites, both destination states for the close
faults and the competing deletion fault. It checks scanner agreement across
both TFMs and ISA settings, seeded CSM and CSP dumps, 16 created patches
and 10,000 actual frame observations per seed. Each dumped input needs a
unique verdict in the same seed. The two independent CSP
interpreters and the frame decoder all run even if an earlier CSP comparison
fails. Keep the staged summary, TRX files, JIT records, SHA-256 values and
commands in `evidence/staged`. Keep the fresh source and dumps for debugging
any failed local run.

## Component screens

Use the exact base and harness from a run record. For example, the following
isolates the initial factors. For a first run set `revision` to the product
revision in the result and `batch` to a new lower-case alphanumeric label
beginning with a letter. Prepare the real public pair first. B and C require
their own [writer checks](../experiments/core012-writer/README.md) before
timing. Add C only after the short-session and GC gate.

```bash
python3.14 "$d/corpus.py" --root "$work/corpus" --runtime-feed "$work/feed"
python3.14 "$d/pack.py" --revision "$revision" --batch "$batch" --out "$work/packs" \
  --feed "$work/feed" --writer-patches benchmarks/experiments/core012-writer \
  h0 os oa ns na full touched w1 w2 b
python3.14 "$d/hosts.py" --hosts "$work/hosts" --packs "$work/packs" --feed "$work/feed" \
  --corpus "$work/corpus" published h0 os oa ns na full touched w1 w2 b
python3.14 "$d/collect.py" --hosts "$work/hosts" --corpus "$work/corpus" \
  --out "$work/run" --number "$number" --group scanner --tfm net10.0 --selected na
python3.14 "$d/evaluate.py" "$work/run"
```

| Group | Lanes or methods |
| --- | --- |
| `hash` | h0 3.0.2, os 3.1.0, old I/O and scalar |
| `scanner` | os, oa, ns, na. First letter old/new I/O, second scalar/automatic |
| `clear` | na unmodified, full array, touched prefix |
| `writer`, `small` | na writer A vs B, then B vs C |
| `verify` | Strict, sequential wrapper, direct read-only file |
| `workers` | Sequential wrapper, one, two or four positional workers |
| `pair`, `patch` | 0.1.1 and the named exact local pair |

All factor lanes use the same fixed product revision, ZstdSharp.Port 0.8.8
and managed Blake3 3.1.0 except h0. Use the wrapper as a separate sequential
control. A single positional worker still pays producer/queue overhead.
Whole-process ISA overrides belong exclusively to correctness checks.

### Raw buffer diagnostics

Follow the [separate protocol](../../docs/benchmarks/CORE012-BUFFER-RETURN.md).
Start with the three-arm experimental integrity scope in a new directory.
Use the ordinary integrity contract check for `selected`, with the original
I/O policy and Blake3 3.0.2. Add the two arms below using the same revision
and corpus. Run the independent lease tests on disposable copies first.
Measure on otherwise idle hardware only after the pilot and tests pass.

```bash
for entry in wipeall/full wipeprefix/touched; do
  lane=${entry%/*}
  python3.14 "$d/compose.py" --revision "$revision" --batch "$batch$lane" \
    --integrity --buffer-return "${entry#*/}" --out "$work/packs/$lane" --feed "$work/feed"
done
python3.14 "$d/hosts.py" --hosts "$work/hosts" --packs "$work/packs" --feed "$work/feed" \
  --corpus "$work/corpus" wipeall wipeprefix
python3.14 "$d/collect.py" --hosts "$work/hosts" --corpus "$work/corpus" \
  --out "$work/run" --number "$number" --group hygiene --tfm net10.0 --selected selected
python3.14 "$d/evaluate.py" "$work/run"
```

For ready-record timing use the isolated source snapshots from the package
builds. Add `--with-c` only with a checked C lane.

```bash
python3.14 "$d/records.py" prepare --packs "$work/packs" --build "$work/lab" --feed "$work/feed"
python3.14 "$d/records.py" measure --build "$work/lab" --tfm net10.0 \
  --number "$number" --out "$work/ready"
```

## Evidence

Each complete job has `spec.json`, `samples.jsonl`, `complete.json` and
`summary.json`. Check the recorded hashes before aggregation. The first
name in each comparison key is the baseline. Speed is candidate throughput
divided by baseline throughput. Wall and CPU ratios are costs in the opposite
direction. Saved B/op is baseline minus candidate. Peak working set is
observed at the end of timing. Natural idle is sampled after one second and
can exceed that earlier peak. Startup ends at the consumer's first line,
before corpus preparation. First delivery measures callback, first reader
batch or first sink write and excludes opening the source. Times are seconds
unless labelled otherwise. The p95 of ten samples is the maximum.

```bash
python3.14 "$d/evidence.py" "$work/comparison.zip" --collect "$work/run" "$work/ready" --repeat
python3.14 "$d/evidence.py" "$work/comparison.zip" --repeat
```

Replay checks the seals and recalculates the entire summary from the raw
rows without executing files in the ZIP. Keep diagnostic, rejected and
historical outcomes separate from promotion evidence.
