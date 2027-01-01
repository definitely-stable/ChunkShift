# REPO-INGEST-006 · Managed overlap on a live generation

**REPO-INGEST-006/EVIDENCE-20270101-001** · Refs #133, #10 and #11 · 2027-01-01

**ADOPT** the exercised local convergence and recovery behavior in the
private prototype. **DEFER** operating limits, performance recommendations
and any freeze decision. All eight captures passed. Of 64 installed packs,
24 belonged to accepted generations and recovery returned the other 40.
Only the retained packs remained after recovery. Index and generation
metadata have a separate lifetime.

## Question and decision rule

Can [managed ingest](../../architecture/REPOSITORY-MANAGED-INGEST-133.md)
preserve every distinct input, the original manifest and the complete
physical projection when each losing writer must replan on a newer head?
[REPO-INGEST-004](REPO-INGEST-004-EVIDENCE-20270101-001.md) started
from an empty ref. The [frozen protocol](../../../tools/repository-overlap-lab/README.md)
here starts with eight live keys and an indexed CSM. The control is the
first writer to win CAS. The other processes stage against that same
generation, then observe a stale CAS. The reverse-order repeat changes
which writer wins. Both orders must agree on logical coverage, role
counts and verified byte ledgers. Physical identities can differ.

Each writer submits 1,032 distinct 128-byte objects and one duplicate.
Exactly 516 or 1,032 keys are common to every writer, including all eight
old keys. The last distinct object is an old key in the second lookup
window. Level 1 compression with the default savings rule exercises both
Zstd and Raw. The physical scrub uses 512 sort rows to force spilling.
All other repository limits use their defaults.

Require one rebase per loser, no lost suffix, no accidental alternates,
no recovery under either an active writer lease or an old reader pin,
one interrupted orphan return, a successful restart and an empty repeat
sweep. Require exact CSM content, pack payload and index projection checks
through rebuild. Reject any unknown or unproven workspace. The experiment
uses [direct A and Fixed24](../../architecture/REPOSITORY-INGEST-CONVERGENCE-133.md)
throughout.

## Captures and independent replay

The [controller](../../../tools/repository-overlap-lab/capture.py) launches
one seed process, two or four [writer processes](../../../tools/repository-overlap-lab/Program.cs)
and two fresh recovery processes per capture. The seed process checks the
writer fence, then pins generation 1 while the writers finish. It checks
the reader fence with all writers gone and verifies the old content and
CSM with boundary validation. The first recovery process scrubs the
accepted view and throws at the first `IngestOrphanReturned` checkpoint.
A fresh process scrubs again, resumes recovery, repeats it, rechecks the
clean view and rebuilds the index. It reopens the rebuilt head through a
new store. Every independent verification completed.

| RunId and raw sample | Writers | Common | Suite | CAS order | Capture s | Python replay s |
|---|---:|---:|---|---|---:|---:|
| [REPO-INGEST-006/RUN-20270101-001-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-001.json.gz) | 2 | 50% | SHA-256 | 0,1 | 11.302 | 1.002 |
| [REPO-INGEST-006/RUN-20270101-002-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-002.json.gz) | 2 | 100% | BLAKE3 | 0,1 | 14.974 | 1.768 |
| [REPO-INGEST-006/RUN-20270101-003-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-003.json.gz) | 4 | 50% | BLAKE3 | 0,1,2,3 | 24.144 | 9.756 |
| [REPO-INGEST-006/RUN-20270101-004-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-004.json.gz) | 4 | 100% | SHA-256 | 0,1,2,3 | 17.912 | 1.959 |
| [REPO-INGEST-006/RUN-20270101-005-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-005.json.gz) | 2 | 50% | SHA-256 | 1,0 | 6.064 | 0.514 |
| [REPO-INGEST-006/RUN-20270101-006-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-006.json.gz) | 2 | 100% | BLAKE3 | 1,0 | 5.919 | 1.421 |
| [REPO-INGEST-006/RUN-20270101-007-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-007.json.gz) | 4 | 50% | BLAKE3 | 3,2,1,0 | 9.980 | 4.234 |
| [REPO-INGEST-006/RUN-20270101-008-5020369-linux-x64](data/REPO-INGEST-006-20270101-001/run-008.json.gz) | 4 | 100% | SHA-256 | 3,2,1,0 | 6.291 | 0.471 |

[Independent replay](../../../tools/repository-overlap-lab/check.py)
uses the existing [Python Pack v1 verifier](../../../tools/repository-pack-lab/v1_pack_verifier.py)
on an external copy of **every** installed pack made before recovery.
It verifies the full stored representation, decodes all 53,536 frames
(26,768 Zstd and 26,768 Raw) and compares the bytes and physical order
against a separately generated corpus. Half-overlap losers contribute
exactly their 516 private objects. Full-overlap losers publish no changes.
All 16 losers rebased once. All 24 writers attempted 1,032 encodes each.

The [repository oracle](../../../tools/repository-pack-lab/v1_repository_process.py)
follows checksummed heads, generation pins, root descriptors and
[segment mappings](../../../tools/repository-pack-lab/v1_segment_oracle.py)
across all 32 accepted generations, including the eight rebuilds. For
each active key the C# traversal and Python frames agree on ChunkId,
PackId, PackDigest, ordinal, offset, raw and stored lengths, CRC32C and
encoding within the selected suite. C# verified the exact original
manifest identity and content. Python compared all stored CSM bytes with
the seed file. The 12,384 final locations have one owner per distinct
key within their respective repositories. Neither interruption nor
recovery changed any live ref, root, descriptor or mapping. Rebuild
advanced the ref once and preserved the root and projection.

## Pack ledger

Both orders gave identical byte counts. All sizes below are logical file
lengths in bytes. Each original is 138,453 B. Each first replacement is
137,384 B and removes eight base owners. A 50% loser adds one 69,312 B
replacement after the stale CAS. The seed is 1,237 B and remains live.

| Writers / common | Live keys | Installed → live packs | Original B | First replacement B | Retry B | Copied frames | Copied stored B |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2 / 50% | 1,548 | 6 → 3 | 276,906 | 274,768 | 69,312 | 2,564 | 189,736 |
| 2 / 100% | 1,032 | 5 → 2 | 276,906 | 274,768 | 0 | 2,048 | 151,552 |
| 4 / 50% | 2,580 | 12 → 5 | 553,812 | 549,536 | 207,936 | 5,644 | 417,656 |
| 4 / 100% | 1,032 | 9 → 2 | 553,812 | 549,536 | 0 | 4,096 | 303,104 |

Installed and live totals include the seed. Amplification divides newly
installed pack bytes (excluding the seed) by new distinct raw bytes
(`128 × (live keys − 8)`). The same ratio after recovery
falls between 1.048 and 1.049. It excludes all other metadata, transient
I/O and filesystem overhead. The extra bytes at 100% arise because the
entire first filtered candidate of every loser has already reached its
immutable name before a competing ref wins.

| Writers / common | Installed B | Live B | Returned B | Amplification | Journal B | Receipt B | Largest private pack sample B |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2 / 50% | 622,223 | 207,933 | 414,290 | 3.150 | 1,360 | 160 | 276,906 |
| 2 / 100% | 552,911 | 138,621 | 414,290 | 4.209 | 1,088 | 128 | 276,906 |
| 4 / 50% | 1,312,521 | 346,557 | 965,964 | 3.983 | 2,992 | 352 | 553,812 |
| 4 / 100% | 1,104,585 | 138,621 | 965,964 | 8.418 | 2,176 | 256 | 553,812 |

Before recovery each attempt left 272 B of owner, membership and intent
metadata and a 32 B receipt. The largest private pack sample occurred
while all writers paused before their first installation. The separate
64 B managed domain remains after cleanup. For each interrupted return
one receipt was spent and the matching file was private again. Resumption
returned two or six further packs. No private group, receipt or staged
pack remained. Recovery never depended on finding a missing key in an
index.

## Residual metadata and space

| Writers / common | Largest store sample B | Clean store B | Immutable metadata B | Directly selected B | Other immutable B | Scrub sort peak B |
|---|---:|---:|---:|---:|---:|---:|
| 2 / 50% | 788,612 | 372,802 | 164,618 | 99,490 | 65,128 | 142,416 |
| 2 / 100% | 685,848 | 270,086 | 131,214 | 66,294 | 64,920 | 94,944 |
| 4 / 50% | 1,677,554 | 708,246 | 361,438 | 166,470 | 194,968 | 237,360 |
| 4 / 100% | 1,368,414 | 399,506 | 260,634 | 66,290 | 194,344 | 94,944 |

The clean store is sampled after the second sweep and before rebuild.
It includes live packs, immutable metadata and 251 B for the domain,
collection guard, ref and lock. The [post-hoc accounting helper](../../../tools/repository-overlap-lab/account.py)
checks the archived **stored** payload slices for every filtered pack
against its own writer's original, including compressed bytes. It also
separates immutable names directly selected by the accepted pre-rebuild
generations (CSM, generations, roots, pinned catalogs and their segments)
from all other observed immutable names. The latter include intermediate
catalogs and failed publication candidates. For example, 190,980 of the
194,968 B in the 4 / 50% row were segment files. **This difference grants
no authority to delete any file.** Managed ingest recovery accounts for
its own packs and journals only.

The largest sampled store includes private and public files simultaneously
at barriers. This lower bound misses transients and excludes external
copies, the source CSM and off-directory scratch. The separate sort column
is the reported peak during an explicit physical scrub (92 B per row).
Adding these numbers would falsely assume simultaneous peaks. Neither
quantity measures allocated blocks or whole-device writes.

## Phase costs

Values are elapsed / process CPU milliseconds. Writer columns sum the
individual process phases, excluding controlled waits. Process intervals
overlap and can exceed elapsed capture time. The first column covers
production through original installation. The second runs through first
filter, replacement installation and ref staging. The third includes CAS
admission, any stale replan and final acknowledgment. Recovery sums the
interrupted return, resumed sweep and empty second sweep. Scrubs are
recorded separately in the raw samples. Allocations sum .NET managed
allocation deltas for active writer phases. RSS is the largest individual
writer high-water observation taken before final JSON emission.

| Run | Original ms | First candidate ms | CAS and retry ms | Recovery ms | Rebuild ms | Alloc MiB | RSS MiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| 001 | 3079.3 / 2060.3 | 1244.3 / 800.8 | 1133.8 / 1034.2 | 356.7 / 297.1 | 326.2 / 273.5 | 25.64 | 69.92 |
| 002 | 4355.0 / 1656.2 | 4500.4 / 1377.5 | 374.6 / 249.7 | 374.3 / 209.7 | 209.0 / 125.9 | 25.85 | 70.06 |
| 003 | 11794.7 / 5722.7 | 12378.9 / 5838.6 | 2806.4 / 1840.7 | 4445.4 / 3820.1 | 324.6 / 234.7 | 57.04 | 71.14 |
| 004 | 8591.8 / 5302.9 | 7107.3 / 4117.7 | 2658.0 / 2395.0 | 738.0 / 878.1 | 382.4 / 381.3 | 65.58 | 71.48 |
| 005 | 1531.6 / 1507.1 | 1998.8 / 1665.6 | 344.5 / 319.4 | 305.4 / 357.9 | 158.2 / 159.9 | 25.57 | 68.59 |
| 006 | 2435.9 / 2538.9 | 1432.1 / 1464.5 | 261.2 / 305.5 | 329.4 / 313.1 | 103.6 / 111.4 | 25.68 | 68.80 |
| 007 | 9646.2 / 8852.5 | 2856.1 / 2461.3 | 1769.0 / 1932.6 | 572.9 / 621.7 | 208.6 / 218.7 | 56.76 | 69.83 |
| 008 | 3977.4 / 3140.9 | 4617.2 / 3898.6 | 633.4 / 723.0 | 337.5 / 435.3 | 82.7 / 86.7 | 65.55 | 71.03 |

## Reproduction and limits

* All eight executions used clean commit
  `502036991d3bbd4035964a189aa38f98bbd9a99d`. The protocol was frozen
  and the product binaries were built at `4eefde4fbe0f97869fbfd2a2347c6c5792f6f9e8`.
  The standalone C# worker was built with `--no-dependencies` at
  `708437e8a0ab6e994e596c6cff4ac4e6e285781b`. Those sources did not
  change before capture. The product tree matches `2be4883`.
* Linux x64, AMD EPYC 9V74, CPUs 0–3, four-CPU quota, 32 GiB cgroup.
  Release JIT .NET 10.0.16, SDK 11.0.101, default tiering,
  `DOTNET_PROCESSOR_COUNT=2`, Blake3 3.1.0, ZstdSharp.Port 0.9.1 and
  Python 3.14.10. [Commands](../../../tools/repository-overlap-lab/RUN.md)
  take the writer count, overlap, order and sequence from the run table.
  Each separate capture and replay had a 60-second limit. No run failed
  or was excluded. Startup, barriers, the cold worker JIT and external
  archive copy all affect total capture time.
* Definition SHA-256
  `39efcd6803b4920dd792889327c9d9bad61fe3a5bfc06a70679f568528f27228`
  binds the sorted source-hash map. Each compressed JSON record contains
  exact binary and source hashes, environment, ordered corpus digest,
  gate inventories, raw phases, pack ledger and checked generation pins.
  The [accounting file](data/REPO-INGEST-006-20270101-001/account.json)
  includes SHA-256 for each record. Its own SHA-256 is
  `84ff61e4800eff682c02274d5c47037018f60afa306849c6135cefb7dcca5074`.
  Generate this derived file with `python3.14 -B tools/repository-overlap-lab/account.py OUT1 ... OUT8`
  from `89f11dd6c498ab6bc56f64faef3caaf5e53f1a7f` against verified
  capture directories. The compact records support structural checks.
  Full byte replay needs a fresh fixture.

The host was also running builds and tests. The reverse block ran later
under different load. Writer order, suite and overlap cannot be separated
as performance effects. Eight observations do not support latency
percentiles, hash CPU attribution, steady-state throughput or a joint
memory bound. This short Linux experiment covers one ref, one tiny base,
one CSM, cooperative leases and a deliberate exception. Power loss,
noncooperating access, other filesystems, ARM64 and NativeAOT are outside
its scope. No public API, package or persisted format changed.

The next useful #133 check is to vary the **existing** live pack count and
history depth at fixed incoming shape, measuring owner verification and
scratch separately. For #10, budget the metadata left by unsuccessful
candidates independently of managed pack recovery. A safe reclamation
design would need explicit proof of ownership and protected reachability.
