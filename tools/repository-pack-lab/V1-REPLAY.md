# REPO-INDEX-005 · Original 1M replay

Refs #145, #148. Run 011 checks whether the two compact losses from
[009](../../docs/research/results/REPO-INDEX-005-EVIDENCE-20261230-005.md)
and the one repeated Frame32 win from 007 and 008 recur in the same
four-way comparison. These three cases were selected for their earlier
outcomes. They are controls, not a random sample of all lookups.

Use the original `ceiling` fixture, with its one million keys, 1,024
packs and 1,024-entry pack table. Replay the [run 005](V1-STAGES.md)
windows for 32,000 stripes, 32,000 spread across 512 packs and 48,000
spread across 64 packs, in that order. Require that every ordered
answer and group histogram equal the corresponding decoded run 005
oracle, after checking the new physical rebuild against that source.
Pin its raw file by SHA-256. Independently generate the sorted query
and hit-mask digests for these three requests.

Use the [run 010](V1-LAYOUTS.md) full-cache schedule with exactly the
same clock boundaries, modes, per-probe allocation counters and eight
balanced blocks. Each B cache starts with all 1,024 indexes, charged
at 64,172,032 bytes per cache. The first lookup moves the touched packs
to the end of the LRU in ascending order. Subsequent requests keep
this order. Require zero further opens or evictions and a complete
order check at each step. The reported minimum counts occupied groups.

Apply the same paired 1.10 and 7/8 screen within this run. Keep each
previous outcome intact. Report whether its direction was reproduced
without pooling runs, inferring the effect of pack count from different
selections, or merging this 1M replay with the fixed-key series.

Use a clean Release build, Python 3.14 and the previously generated
[scale directory](V1-SCALE.md) to keep the check short.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
dest=$(mktemp -d)
python3.14 -B "$lab/v1_replay.py" "$dest/replay" --scale "$scale"
python3.14 -B "$lab/v1_replay.py" "$dest/replay" --audit
```
