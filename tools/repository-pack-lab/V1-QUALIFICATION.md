# Direct A validation with catalog generations

Refs #11, #145 and #146. Use a disposable private directory on Linux x64,
the SDK from global.json, the .NET 10 runtime and Python 3.14. Retain the
source version, any overlays, command lines and output fingerprints. Do
not publish worker directories as live catalogs.

## REPO-LOC-002

Compare warm BatchLocate over exactly the same synthetic direct A addresses.
[Multilayer worker](V1Multilayer.cs) · [Paired driver](v1_multilayer.py) ·
[Evidence](../../docs/research/results/REPO-LOC-002-EVIDENCE-20270101-001.md)

Use one stable layer as a control. For the other profiles use two L0 deltas
and two stable levels. The first delta, second delta, L1 and L2 take every
127th, 79th, first and 257th key for sparse, every 2nd, 3rd, first and 5th
for overlap and all keys for ties. Distinct PackIds disambiguate copies.
Each batch selects evenly spaced ranks from 131,072 ordered keys, changing
every seventh query to a known miss. Check full physical hits in layer
order before timing. Prime the delegate, then time three samples per size.
Each sample executes max(2, 131072 / size) calls. Time includes the
position and ordinal accumulator. Exclude generation, initial image
verification and oracle work. All segment images must open exactly once.
No payload, network, cold-read or publication time is measured.

Run four fresh workers in base, candidate, candidate, base order on the
same allowed CPU. Check identical catalog digests, counts, witnesses,
image capacity, query positions and repetitions. Compare the median
sample in each worker to its paired counterpart, never the fastest
samples. Retain both orders, all controls and unsuccessful candidates.
The runner expects clean worktrees and freshly built binaries. It records
the tested revisions and worker hashes. Use a different serial range for
each experiment run.

```bash
lab=tools/repository-pack-lab
out=$(mktemp -d)
# Set base and candidate to absolute paths of the two clean worktrees.
for name in base candidate
do
    (cd "${!name}" && dotnet build "$lab" -c Release --artifacts-path "$out/$name")
done
taskset -c 0 python3.14 -B "$lab/v1_multilayer.py" \
    --base "$base" "$out/base" --candidate "$candidate" "$out/candidate" \
    --out "$out/new" --first 1
python3.14 -B "$lab/v1_multilayer.py" --audit "$out/new/results.json"
```

The offline replay reconstructs the count and aggregate ordinal witness
from the strides and validates all recorded cells. It does not substitute
for the exact per-hit descriptor checks in the live worker.

## REPO-PUBLISH-004

[Worker](V1LifecycleRepository.cs) · [Python decoder](v1_lifecycle_repository.py) ·
[Evidence and commands](../../docs/research/results/REPO-PUBLISH-004-EVIDENCE-20270101-001.md)

Require a fresh path. Run `repo-lifecycle <freshDir> <unique> <lookups>`
with a positive whole number of repetitions. The fixture contains distinct
8-byte inputs and real SHA-256 Fixed24 frames. Require the exact output
file, physical maps, root and generation transitions. Use the independent
decoder before disposing of the worker directory. Its ceiling is one
million distinct locations. Repetition measures repeated index work and
output reconstruction, with one validated private payload block per pack.

## REPO-INDEX-007

[Worker](V1Billion.cs) · [Python oracle](v1_billion.py) ·
[Evidence and commands](../../docs/research/results/REPO-INDEX-007-EVIDENCE-20270101-001.md)

Run `index-billion <freshDir> <segments>` with 1 to 2,000 ranges.
Each contains 500,000 unique synthetic keys. Authenticate, parse and
check every image through the production direct reader. Reject incorrect
rows, wrong hit order, skipped ranges, repeated image loads and excess
memory. The Python oracle checks the entire catalog, output witness and
every column of the retained sample images. Temporary GIX files are removed
as the reader advances. This is a scale check of indexed metadata.
It has no retained pack payload and leaves an intentionally incomplete
index directory.
