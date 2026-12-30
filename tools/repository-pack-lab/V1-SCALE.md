# Short Pack v1 rebuild scale protocol

REPO-PACK-001 · Refs #144 · Fixed24 · Linux x64 Release JIT

**Hypothesis.** Fragmentation adds per-pack work at fixed frame count.
Memory must accommodate the verified frame arrays and the new flat array
during flattening. Test the actual default limits before planning a larger
index. This experiment has no predetermined RSS or latency budget.

**Decision rule.** Reject a run for a count, digest, order, suite, location
or aggregate guard failure. Report all samples from a valid run. Use them
to size further work only. Retain the current format and defer any freeze,
default change or speed claim. Do not extrapolate RSS to a billion entries.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
root=$(mktemp -d)
python3.14 -B "$lab/v1_scale.py" "$root/scale"
python3.14 -B "$lab/v1_scale.py" --audit "$root/scale"
```

Generate files once outside Git with deterministic test IDs. Use only a
fresh directory on a controlled local filesystem. The driver keeps the
packs for follow-up experiments. It never uses directory listings to infer
membership. The Python decoder verifies every byte before any timing.

| Profile | Suite | Packs | Frames | Additional zstd locations |
|---|---|---:|---:|---:|
| single | SHA-256 | 1 | 65,536 | 0 |
| middle | SHA-256 | 64 | 65,536 | 0 |
| many | SHA-256 | 1,024 | 65,536 | 0 |
| blake | BLAKE3 | 16 | 4,000 | 400 |
| mixed | SHA-256 | 128 | 64,000 | 6,400 |
| ceiling | SHA-256 | 1,024 | 1,000,000 | 0 |

Split counts evenly with remainders in the first packs. Object bytes
are the global zero-based ordinal as LE64. For blake and mixed, every
fifth ordinal within each even-numbered pack uses 1,024 bytes padded
with zeros. The next pack has the same logical bytes at those ordinals,
encoded at zstd level 3. Other frames use Raw.

Run each row once in table order and once in reverse. Each rebuild gets
a fresh process with tiering disabled, shuffled filenames (seed 144),
no warmup and a previously read local filesystem. Time only
`PackRebuilder.RebuildAsync`, including first-call JIT. Report wall,
process CPU and cumulative allocated bytes. Sample whole-process RSS
and peak working set immediately before and after. The peak includes
startup and runtime memory through the second sample. The product of
frame count and the two managed row strides counts only the array bodies.
No cold-device claim or tail estimates. Independently require rejection
of pack 1,025 and of 65,536 locations under a 65,535-location budget.

Compare SHA-256 over a private comparison stream in PackId byte order.
For each descriptor emit PackId and PackDigest (32 bytes each), suite,
physical bytes and frame count (LE16/64/32). Then for each physical
ordinal emit ChunkId (32 bytes), ordinal, offset, raw length, stored
length, CRC32C and encoding (LE32/64/32/32/32/16). This binds all
copies to their pack and suite. Hashing and serialization are untimed.
The offline audit checks recorded order, counters, guards, totals and
agreement of the two projections. Regenerating the files requires the
full short command above.
