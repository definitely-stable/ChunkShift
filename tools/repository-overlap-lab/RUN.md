# Running the managed overlap lab

See the [frozen protocol](README.md) for the question, fixture and gates.
Use a clean Linux x64 checkout with .NET SDK 11, the net10.0 runtime and
CPython 3.14 with `compression.zstd`. The local process protocol expects
Linux EWOULDBLOCK (11) and the existing cooperative filesystem semantics.
Run in a private scratch directory on a supported local filesystem.
No credentials, service or network endpoint are involved.

From the repository root, build the private executable and run one cell.

```sh
export DOTNET_PROCESSOR_COUNT=2
lab=tools/repository-overlap-lab
out=/absolute/path/to/new-external-output
dotnet restore "$lab" -m:2 -p:UseSharedCompilation=false --disable-build-servers
dotnet build "$lab" -c Release --no-restore -m:2 -p:UseSharedCompilation=false --disable-build-servers
taskset -c 0-3 python3.14 -B "$lab/capture.py" 2 50 forward 1 "$out"
taskset -c 0-3 python3.14 -B "$lab/check.py" check "$out"
```

The capture takes writer count (2 or 4), overlap (50 or 100), release
order (`forward` or `reverse`), a fresh RunId sequence (1–999) and a new
external output directory. Set CPU affinity to your host. It launches
one seed process, one process per writer and two fresh recovery processes.
The 60-second safety limit covers process execution, gate inventories and
the private pre-recovery copy. It excludes compilation, environment
metadata, the detached Python replay and packaging. Capture once per
cell and preserve interruptions, stderr and incomplete outcomes separately.

The replay checks the original files, full pack bodies, recovery receipts
and gate inventories, accepted lineage and every direct-address segment
through the existing Pack v1 and repository process oracles. It writes
`record.json.gz` without overwriting an earlier result. Replay from the
same source revision as capture. The compact record includes raw process
phase deltas, all sampled relative names and lengths, report hashes and
the exact logical corpus digest in seed then ascending writer order,
including each submitted duplicate. Identifiers of physical packs and
workspaces are intentionally fresh on every capture.

To check the retained controls without the temporary fixture run
`python3.14 -B tools/repository-overlap-lab/check.py matrix DIRECTORY`
on a directory containing one `*.json.gz` record per successful cell.
This checks structural and measurement invariants. It cannot replace
the physical replay on the local files from the same capture.
