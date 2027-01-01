# REPO-PUBLISH-003 · Size sort runs to known frame counts

The [measured candidate](../../docs/research/results/REPO-PUBLISH-003-EVIDENCE-20270101-001.md)
at `56a28a3` missed the elapsed-time threshold. Use that revision to
reproduce the experiment. The production tree retains the fold lane.

Refs #11, #139 and #145. This is a separate, short follow-up to
[REPO-PUBLISH-002](V1-SERIES.md) after observing the cost of reserving
65,536 sort rows for an append of two physical locations.

Use the same mixed seed, inputs, CPU affinity, limits, child process
warm-up, measurement boundaries, independent generation checks and
explicit final compaction as in that experiment. Run 32 steps each for
`spread` and `local`. Initialize each worker from the same pinned
seed and a separate mutable head. Rotate the three lanes cyclically
so each occupies each position once per profile.

| Lane | Repository assembly |
|---|---|
| control | `86cdfc55cab22543765cf443119fd3c9970c0f9a`, before admission and L0 changes |
| fold | `6a6ea356372e6040d97d5a88d81aaf4f0aa6af1b`, exact structural reuse and L0 fold |
| candidate | Current measured revision with a smaller first sort run when the row count is known |

Use the same driver for all lanes. Only the comparison with `fold`
isolates the allocation change. Keep the original control for context
on the end-to-end effects.

## Decision fixed before collection

Verify all pins, physical coverage and byte accounting. Compare all
relative file names and SHA-256 values in each repository after the
explicit compact and full scrub. Require one reproducible directory
digest per profile across the fold and candidate lanes. Require a
reproducible digest separately for the original control. A mismatch
invalidates the comparison.

Require a mean reduction of at least 5 MiB of managed allocations per
publication against `fold` in **each** paired sequence. Include all
32 writes. Require aggregate sequence time including final compaction
for each profile to stay within 115% of `fold` and each append worker
to remain below or at 1 GiB peak RSS. Otherwise defer. Report individual
ordinary steps separately using the same ordinals across all lanes,
excluding step one and the union of rotation steps. Keep all valid
observations. The sample does not establish a tail-latency guarantee.

## Reproduction

Use a clean checkout of the recorded candidate on Linux x64 with .NET 10
and Python 3.14. Generate the mixed seed once. The control builds require
the corresponding history.

```sh
lab=tools/repository-pack-lab
scratch=$(mktemp -d)
cpu=$(python3.14 -c 'import os; print(min(os.sched_getaffinity(0)))')
git worktree add --detach "$scratch/control" 86cdfc55cab22543765cf443119fd3c9970c0f9a
git worktree add --detach "$scratch/fold" 6a6ea356372e6040d97d5a88d81aaf4f0aa6af1b
for branch in control fold
do
    dotnet build "$scratch/$branch/src/ChunkShift.Repository" -c Release -t:Rebuild
done
dotnet build "$lab" -c Release -t:Rebuild
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
dotnet "$dll" v1-scale prepare mixed "$scratch/mixed"
dotnet "$dll" repo-series seed mixed "$scratch/mixed" "$scratch/basis-mixed" 3 16 \
    > "$scratch/seed-mixed.json"
python3.14 -B "$lab/v1_series.py" "$scratch/run" --seeds "$scratch" --cpu "$cpu" \
    --control "$scratch/control" --sequence 001 \
    --fold-control "$scratch/fold/src/ChunkShift.Repository/bin/Release/net10.0/ChunkShift.Repository.dll"
python3.14 -B "$lab/v1_series.py" "$scratch/run/results.json" --audit --verify-source
```

The seed namespace is random. Directory digests are compared within
a run. The offline audit checks retained observations and fingerprints.
Fresh physical verification requires rerunning the trial.
