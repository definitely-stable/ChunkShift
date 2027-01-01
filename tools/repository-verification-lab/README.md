# REPO-VERIFY-002 · exact physical reuse for one reader

Refs #139, #11, #13, #144, #145 and #148. This short protocol tests whether a
bounded representation witness saves end-to-end reader work. The separate
REPO-REMOTE-002 experiment covers authenticated partial ranges.
The [restore protocol](RESTORE.md) adds real files, physical windows,
separate point controls and single-origin HTTP range measurements.

## Decision rule fixed before collection

* Require identical bytes on every call, correct accounting, no unexpected
  admissions, budget violations or missed integrity failures. Any discrepancy
  rejects the affected path regardless of speed.
* Assess the hot phase separately per format and hash suite. Support opt-in
  use for that workload only if the median paired ratio C/B **and** C/D
  is at most 0.90 for elapsed and process CPU time, for both reader counts
  on both runtimes. Otherwise defer that performance claim. Six samples
  are a directional screen, insufficient for a general restore default.
* A sequential default also requires first-pass open + read elapsed time
  and managed allocation within 5% and 10% of B respectively for every
  configuration, and representative restore traces. Defer that default
  on any missing evidence. Keep mixed and negative observations visible.
* Compare exact ordinal representations on memory and lookup cost only.
  Reject using membership alone or a probabilistic filter as proof of bytes.

## Inputs and procedure

Release JIT with tiering disabled, a fresh process for each runtime and
mode. No other benchmark or build runs concurrently. Measure net10.0 and
net11.0. Use the same physical file across all lanes of each format/suite
in one run. Pack IDs are random by design. Record their physical SHA-256
alongside the logical corpus SHA-256 and exact source revisions.

* `raw` uses the main branch P0 writer, 64 distinct 64 KiB frames from
  `Random(139).NextBytes`. `zstd` uses #645 Fixed24 and direct A, one
  immutable generation. Repeat the first 16 KiB of each generated frame
  four times. Ingest at level 3 and require every frame to use Zstd.
  Test SHA-256 and BLAKE3-256. Enable the existing accelerated CRC path
  in every lane. No changes to wire format, compression or hash semantics.
* B is the existing verified P0 reader or #645 `RepositoryPackReader` with
  direct lookup on each call. D is the new session with a zero budget.
  C is the same session with FIFO limits of 16 entries and 2 MiB of
  retained array contents per reader. Both D and C include the extra
  representation binding at catalog open. Compare C to both controls.
  C/B includes different I/O paths for #645 (the existing sequential
  handle and positional reads versus an async random-access handle).
  Only C/D isolates the cache on exactly the same implementation.
* One and four simultaneous readers, independent handles, one consumer
  each, a common async start per phase. Per reader, open and verify the
  whole pack, read every frame once in order, issue 384 random reads of
  the final 16 frames, then 128 random reads over all 64 frames without
  resetting the cache. Use the high 4 or 6 bits of the unsigned 32-bit
  recurrence `x = 1664525*x + 1013904223` after each step, starting at
  `139 + zero-based reader` (add 100 for mixed). Compare every returned
  byte with the input inside both timings. Report both the empty-cache
  sweep and cold open + sweep. No OS page-cache flushing or network I/O.
* Warm once per lane and configuration, discard only that warmup. Retain
  all six permutations BDC, CDB, DCB, BCD, CBD, DBC in that order. Each
  position sees each lane twice. Report paired medians and empirical
  nearest-rank p95 (the maximum here), without outlier removal.
* Time in ms from Stopwatch and process CPU. Record managed allocation
  deltas, process RSS sampled after each phase, private payload bytes and
  entry counts. Take a full-GC managed heap reading with readers alive
  after mixed, outside timings. RSS and managed heap are process-level
  observations and include other state. Opening counts the physical pack
  bytes once. Subsequent reads count requested stored frame bytes, excluding
  catalog and index I/O. Logical verified and avoided bytes exclude the
  full open and scrub. B always rechecks every frame. D/C counters are
  checked against an independent schedule and FIFO replay.
* `ordinals` compares a flat bitmap, a pre-sized HashSet and a two-level
  bitmap with 4096-bit blocks over 1,000,000 ordinals. Two seeded shuffled
  permutations, 128 and 750,000 distinct insertions, 1,000,000 probes,
  exhaustive boolean oracle. One warmup, five rotated samples. Structure
  bytes count allocations retained by these fixed-size builds with no
  resizing. These costs exclude the physical witness and pack metadata.

## Reproduce

Use the SDK in `global.json` and Python 3.14. Start from the clean measured
commit named in the evidence when replaying a historical measurement.
For integration, the current qualifier uses the accepted #645 squash
`46796de` on the #643 branch. Its tree is identical to `b86e4db`, the
dependency in the original measurements. Preserve each original RunId
and commit when auditing those results.
The script refuses to overlay a checkout or an already integrated tree.
It archives the candidate and the missing internal dependency sources to
an empty directory, preserving the original Fixed24 and direct A code.
The central ZstdSharp.Port version is unchanged. The current qualifier
includes the pinned catalog, index and pack tests and Fixed24 vectors
in the same test assembly. It requires the complete Repository suite
on **both** runtimes, including all three imported test groups. Earlier
measurement commits ran the focused verification tests. The normal main
solution build contains P0 only until the catalog stack lands.

```sh
git fetch origin 46796dede33b4ffef11fbf0d446392343696e494
lab=tools/repository-verification-lab
scratch=$(mktemp -d)
python3.14 -B "$lab/qualify_stack.py" "$scratch/stack"
python3.14 -B "$lab/collect.py" "$scratch/stack" "$scratch/data"
python3.14 -B "$lab/audit.py" "$scratch/data"
```

The standalone audit also accepts the checked-in evidence directory.
The timing runs intentionally use tiny synthetic local packs. They cannot
qualify a storage provider, claim disk-cold throughput or establish the
value of persistent, global or cross-generation trust.

For a short differential check of the integrated build, enter the isolated
stack directory and set `out` to a separate empty directory. This check
emits four deterministic reader rows covering both hash suites, caller
mutation, repeated reads, a restore window and independent scrub. A fifth
row confirms the HTTP range checks. It does not collect timing samples.

```sh
dotnet build "$lab" -c Release -f net11.0
dotnet "$lab/bin/Release/net11.0/ChunkShift.Repository.VerificationLab.dll" probe jit > "$out/jit.txt"
dotnet publish "$lab" -c Release -f net11.0 -r linux-x64 --self-contained true \
  -p:PublishAot=true -p:PublishTrimmed=true -p:ILLinkTreatWarningsAsErrors=true \
  -p:IlcTreatWarningsAsErrors=true --artifacts-path "$out/build" -o "$out/aot"
"$out/aot/ChunkShift.Repository.VerificationLab" probe aot > "$out/aot.txt"
test "$(wc -l < "$out/aot.txt")" -eq 4
diff -u "$out/jit.txt" "$out/aot.txt"
```

## Bounded buffer reuse follow-up

After the first six runs at `0eb45d9`, admissions allocated a new private
raw copy on every miss, approaching twice B's managed allocation on the
raw sweep. Repeat the complete protocol with `--first-id 7` in a new
directory. Only C's admission changes. It may recycle an exact-length
private raw array removed from the same FIFO, overwriting every byte
before insertion. No pool or retained spare capacity is added.

Require identical correctness, eligibility, hit and budget results. Retain
this change only for at least 20% lower median C allocations in **both**
the first and mixed phases in every runtime/format/suite/reader cell,
compared with the original C. The two processes have different random
pack ids. Attribute no wall-time changes to the recycling alone. Repeat
the original paired hot gate and require both series to support a hot
performance recommendation. Preserve the first series and its failures.
No changes to the sequential rule.
