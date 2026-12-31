# REPO-INDEX-002 · Dense first reads and E2 sections

Refs #145. This is the short Linux x64 follow-up to
[the whole-object comparator](V1-FIRST-READ.md), using its independently
checked real pack layouts. The decision concerns the private direct A reader.
All four modes use identical Fixed24 packs, full keys and physical locations.

## Before measuring

The 1 MiB real layout regressed in both exact-length versus guarded capacity
replays for a sorted 1,000-key batch. Hypothesis: sorting every physical
permutation in several byte passes, allocating two permutations per image
and resolving a single layer key by key are unnecessary when the pack
and frame domains are small. Test the changes together. Timing cannot
attribute any difference to one optimization in isolation.

* Primary cell is 1M real locations from 1,024 packs, 1 MiB target,
  1,000 queries. For the new split-file reader require median elapsed
  **and** CPU time at most the better of the two historical controls and
  at most half the guarded allocation. Also require median CPU for eight
  queries within 110% of guarded. Report 10,000 queries as a second dense
  check. Preserve all samples, including failures and outliers.
* Compare E2 with the new direct reader at equal boundaries and identical
  validation cost requirements. A 10% or greater median elapsed saving
  in the primary cell would justify a follow-up latency study. Local time
  alone cannot select an on-disk format or predict remote costs.
* Every witness, slot, byte, pin, reuse and admission check must pass.
  Image capacity is 64 MiB per view. Every worker must stay below or at
  1 GiB peak RSS. Repeated reads in the fitting generation must do zero
  additional image reads. Fail closed on any mismatch. No silent retries.

## E2 envelope for this experiment

One immutable, locally addressed file contains a top directory and
individually verifiable sections. Little-endian header fields follow.

| Offset | Width | Field |
|---:|---:|---|
| 0 | 8 | ASCII `CSGE2D01` |
| 8 | 2 | version 1 |
| 10 | 2 | header size 64 |
| 12 | 4 | flags 0 |
| 16 | 8 | length of embedded GIC |
| 24 | 8 | total physical length |
| 32 | 32 | CatalogId |

The trusted SectionId is SHA-256 of exactly these 64 bytes. Filename is
lowercase hex plus `.e2`. Also require the expected CatalogId independently
of this header. At offset 64 store one exact GIC, including its own footer.
Require 1–4,096 disjoint L1 slots in one hash suite. Every exact GIX follows
in directory order, including each header, full local pack table and footer.
No gaps, padding, aliasing or trailer. Compute every offset from the count
formula in the [candidate contract](../../docs/architecture/GLOBAL-INDEX-V1-CANDIDATE.md).
Enforce that contract's policies plus 64 MiB per GIX and 128 MiB total.

The header pins the directory, which pins **all** section digests, dimensions,
suites and endpoints. Each selected slice goes through the same complete
private-image validation as a separate GIX, even for an interior miss.
A damaged unselected slice is detected on touch or full admission.
Creation stages a fresh file without replacement. Full admission additionally
checks global coverage across sections. Nothing updates a head, changes a
pack or infers an E2 pin from files found in a directory. No shared pack
dictionary, mmap, new production format or unverified partial GIX.

## Procedure

`v1_sections.py` pins run 001 and 003 records. Each control uses the same
current PackLab binary with only the Repository DLL replaced by its exact
recorded build. Check the loaded DLL hash. Use the existing run 001 source
directories for the real 1/2/4/8/16 MiB targets and 16 KiB BLAKE3 and mixed
encoding controls. All are independent projections of verified packs.
On every E2 file verify full C# admission before timing. Python separately
checks the entire directory, geometry and every GIX digest against the
previously checked pins. Also parse every physical field of both smaller
encoding controls independently.

Run one fresh process per cell on one selected Linux CPU with tiering off.
Warm the paths on unrelated tiny images. Generate independent sorted input
and expected witnesses by reconstructing the required original packs in
Python. Every fourth key is a miss. Sum catalog or E2 header/directory open,
view creation and one checked `BatchLocate` including emission. Preallocate
answer slots. Exclude input generation, the final witness, assembly hashing,
staging and full admission. Keep open and batch counters separately.
Record managed allocation, process CPU, elapsed, minor and major fault
deltas and RSS including the child exit high-water mark from `wait4`.
No OS page-cache eviction. No device or network latency claim.

* Four balanced rotations at 1 MiB for 1,000, 10,000 and eight queries.
  Modes are exact (001), guarded (003), direct (new split files) and E2
  (same new reader). Each occupies each position once. No spare images.
* One directional comparison for a point and dense 1,000 at all five
  targets, reusing the primary medians where available. One additional
  paired repeat with spares at each target for 1,000 and at 1 MiB for eight.
  Only the second call reuses the same view. All tested real generations
  fit the image budget. Report warm hits as (touched − loaded) / touched.
* Count **logical** unmerged fetches on first use as one GIC plus one
  object per selected GIX, or E2 header, directory and one range per
  selected section. Also report unique local opens. These are models for
  object storage, separate from read syscalls and from a possible future
  coalescing transport. Count metadata bytes including directory and header.

## Reproduce

Use the clean measured revision, the SDK and Python versions in the
record, and the [001 staging instructions](V1-FIRST-READ.md). Retain the
Release Repository assemblies from `ea545be` and `9d8c810`. Build both
controls at their recorded commits in separate clean worktrees with the
same SDK, dependencies and build settings. The runner requires exact hashes.
Choose an allowed CPU. Keep the output directory outside the checkout.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_sections.py" "$new" --images "$run001" \
  --exact "$exact/ChunkShift.Repository.dll" --guarded "$guarded/ChunkShift.Repository.dll" \
  --cpu 2 --sequence 004
python3.14 -B "$lab/v1_sections.py" "$new" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_section*.py'
```

An offline audit requires the checkout and retained JSON only. It recomputes
directory pins and sizes, touched intervals, expected witnesses, residency,
cache counts and the decision screens. It cannot retime workers or replace
full admission of live files.
