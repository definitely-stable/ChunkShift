# REPO-COMP-004 · Fixed24 after logical deduplication

**REPO-COMP-004/EVIDENCE-20270101-001** · Refs #138, #10 and #144 · 2027-01-01

[Protocol](../../../tools/repository-codec-screen/PROTOCOL.md) ·
[Source and reproduction](../../../tools/repository-codec-screen/README.md) ·
[Per-cell records](data/REPO-COMP-004-20270101-001/results.json.gz)

## Question and evidence

Does an opt-in level actually save the required 500 basis points on every
compressed unique frame, preserve exact logical bytes and allow transfer
without entering a codec? Reject a result on any mismatch in the predeclared
byte, read, activity or negative controls. The Raw baseline, levels 1 and 3
and both hash suites use the same production [Fixed24](../../architecture/PACK-V1-CANDIDATE.md)
path. Each file is split into explicit 4 KiB objects with its natural tail
and submitted twice to one verified ingest. The experiment keeps logical
deduplication and codec fallback separate.

The three SHA-256-pinned public inputs come from the normal package cache.
The DLL is ZstdSharp.Port 0.9.1 for net9.0. The archive is Blake3 3.1.0.
The PNG also occurs inside that archive. The other four rows are generated
controls. No game release, VM or application distribution is represented
by these proxies.

## Actual pack sizes and fallback

**DEFER** a default change. At this fixed mix, complete L1 and L3 packs
were 38.17% and 38.79% smaller than Raw packs. The assembly alone accounted
for 222,868 of the 314,290 bytes saved at L1. The PNG and random input
used only Raw, at the cost of trying compression. The extra 5,069 bytes
saved at L3 all came from the assembly and the archive.

Each suite independently gave the following results. Each entry under L1
and L3 shows complete file bytes and the number of Raw fallbacks. Each
policy sees 426 logical occurrences and 199 distinct objects across seven
independent ingests per suite. Both compressed policies performed exactly
199 attempts. Raw performed zero.

| Input | Unique frames | Unique B | Raw pack B | L1 B / fallback | L3 B / fallback |
|---|---:|---:|---:|---:|---:|
| Assembly | 98 | 400,384 | 406,432 | 183,564 / 0 | 178,824 / 0 |
| Archive | 32 | 130,659 | 132,747 | 130,357 / 29 | 130,028 / 28 |
| PNG | 19 | 74,371 | 75,679 | 75,679 / 19 | 75,679 / 19 |
| Asset tiles | 16 | 65,536 | 66,664 | 34,568 / 8 | 34,568 / 8 |
| Pages | 16 | 65,536 | 66,664 | 17,880 / 0 | 17,880 / 0 |
| Repeated | 2 | 8,192 | 8,480 | 328 / 0 | 328 / 0 |
| Random | 16 | 65,536 | 66,664 | 66,664 / 16 | 66,664 / 16 |
| Total | 199 | 810,214 | 823,330 | 509,040 / 72 | 503,971 / 71 |

Fixed metadata is 199 × 60 + 7 × 168 = 13,116 bytes, unchanged across
policies. Dividing complete pack bytes by unique bytes gives 1.01619,
0.62828 and 0.62202 for Raw, L1 and L3. At exactly these proportions
this corresponds to 1,091,123,896 / 674,608,854 / 667,891,126 stored
bytes per unique GiB. This normalization includes the small pack overhead.

## Read and transfer accounting

The units below are bytes delivered by the local seekable stream API, and
actual file lengths for outputs. They exclude OS and filesystem amplification.
The accounting stream selects the generic seekable reader. Opening all seven
indexes without payload read exactly 13,116 bytes. A separate full source
verification with copy bindings read each complete pack once. A point pass
read every unique frame in shuffled order through the verified index.
The restored file for each family equals two copies of the input.

| Policy | First assembly point, fetched / decoded | Point pass, fetched / decoded | Sequence, fetched / restored | Transfer, read / written |
|---|---:|---:|---:|---:|
| Raw | 4,096 / 4,096 | 810,214 / 810,214 | 1,735,116 / 1,735,116 | 810,214 / 823,330 |
| L1 | 1,644 / 4,096 | 495,924 / 810,214 | 992,408 / 1,735,116 | 495,924 / 509,040 |
| L3 | 1,600 / 4,096 | 490,855 / 810,214 | 982,270 / 1,735,116 | 490,855 / 503,971 |

The example requests ordinal 80. For a fresh index, add 6,048 assembly
metadata bytes. These logical ranges do not include HTTP, credentials or
remote integrity proofs. The isolated point reads made 0/127/128 decoder
calls and sequential reads made 0/282/284. Each compressed read includes
decoder setup. Full verification reuses one decoder per pack. The two
transfer kernels had the same byte counts here. Destination verification
reads the entire new pack separately. Only the exact-copy path avoided
both encoder and decoder in all compressed-policy cells.

## Single observations on a shared host

Each cell was executed once. The figures below sum seven different inputs,
in **process CPU / elapsed ms**. Ingest includes verified deduplication
and installation. The separate encode pass prepares unique objects from
the file and checks their keys and encoding choices. Copy and recode
start from the same verified source. Both include finalizing the output.

| Suite | Policy | Ingest | Encode | Source verify | Points | Restore |
|---|---|---:|---:|---:|---:|---:|
| BLAKE3 | Raw | 23.73 / 43.41 | 2.54 / 2.52 | 4.18 / 4.19 | 3.39 / 3.38 | 10.36 / 10.33 |
| BLAKE3 | L1 | 68.64 / 83.94 | 5.96 / 5.95 | 5.24 / 5.23 | 5.98 / 5.95 | 14.67 / 14.65 |
| BLAKE3 | L3 | 41.36 / 71.85 | 10.78 / 19.10 | 5.58 / 5.56 | 6.25 / 9.19 | 16.27 / 28.11 |
| SHA-256 | Raw | 50.16 / 271.08 | 2.36 / 2.35 | 4.60 / 14.45 | 5.63 / 5.60 | 19.97 / 29.90 |
| SHA-256 | L1 | 80.92 / 340.49 | 7.89 / 15.80 | 7.93 / 31.67 | 13.66 / 29.50 | 175.58 / 507.91 |
| SHA-256 | L3 | 134.44 / 537.10 | 17.07 / 50.65 | 10.70 / 39.63 | 10.22 / 17.51 | 25.77 / 75.24 |

| Suite | Policy | Copy | Verify copy | Recode | Verify recode | GiB/s encode / points / restore / copy |
|---|---|---:|---:|---:|---:|---:|
| BLAKE3 | Raw | 8.53 / 8.52 | 3.13 / 3.11 | 7.79 / 7.76 | 3.67 / 3.65 | .299 / .223 / .156 / .089 |
| BLAKE3 | L1 | 5.29 / 5.26 | 5.84 / 8.55 | 15.12 / 15.10 | 5.24 / 11.02 | .127 / .127 / .110 / .088 |
| BLAKE3 | L3 | 5.19 / 5.16 | 5.28 / 11.24 | 19.80 / 26.72 | 5.08 / 5.07 | .040 / .082 / .057 / .089 |
| SHA-256 | Raw | 14.32 / 32.28 | 6.59 / 6.56 | 15.49 / 19.28 | 4.33 / 4.93 | .321 / .135 / .054 / .023 |
| SHA-256 | L1 | 17.13 / 49.66 | 7.39 / 15.28 | 23.11 / 70.57 | 9.61 / 21.40 | .048 / .026 / .003 / .009 |
| SHA-256 | L3 | 16.94 / 32.85 | 7.82 / 11.79 | 45.39 / 138.19 | 8.09 / 15.94 | .015 / .043 / .021 / .014 |

Rates divide each stage's total unique raw, decoded, restored or encoded
payload bytes by its elapsed time respectively. A shared-host outlier
accounts for 401.60 ms of the SHA-256 L1 restore on random input alone.
That stage made **zero** codec calls. The cause was not isolated.
No observations were removed. The data support no timing comparison
between suites, levels, CPU backends or storage devices.

Process high-water RSS before final serialization was 63.36 MiB for
BLAKE3 and 63.32 MiB for SHA-256, including the untimed warm-up in each
process. At L1 copy allocated 847,736 B in either suite. Recode allocated
2,601,784 and 2,630,248 B respectively. Managed allocation is cumulative,
distinct from peak live memory. Each recorded phase contains allocation,
elapsed and CPU samples. A single observation cannot establish tails.

## Checks and reproducibility

* `REPO-COMP-004/RUN-20270101-001-37e9b30-linux-x64` at clean
  `37e9b3020539e361a3d973f1d4f3129501084f23`. Protocol fixed at
  `1a879f3b2af064fbfe218fc0463e1f52b9d0de0e`. The production assemblies
  were built at that protocol revision, then only the lab was rebuilt.
  Production sources are identical. Portable PDB checksums agreed with
  Program.cs and all 12 files under Repository/Packs. The report includes
  SHA-256 for the loaded project and package DLLs and the lab definition.
* Linux x64, AMD EPYC 9V74, CPUs 0–3 shared with concurrent test jobs.
  SDK 11.0.101, .NET 10.0.16 Release JIT, tiering off, two reported
  processors, 768 MiB GC heap limit (`DOTNET_GCHeapHardLimit=30000000`
  in hexadecimal), `sse42-x64` CRC32C, ZstdSharp.Port 0.9.1, Blake3
  3.1.0, CPython 3.14.10. Full capture took 57.43 s elapsed with 22.35 s
  process CPU including children and independent replay.
* All 42 measured cells passed. The [independent decoder](../../../tools/repository-pack-lab/v1_pack_verifier.py)
  checked all 126 measured source, copy and recode packs, verifying pins,
  CRC32C, Zstd envelopes and the logical hash of every frame. Reconstructed
  first-occurrence order, frame lengths, restored bytes and transferred
  payload bytes agreed. The six warm-up packs were outside the timed set.
* At raw length 1,940 each level produced 19 bytes. The exact 9,605 bps
  boundary preserved Zstd and 9,606 selected Raw in both suites. The
  production reader rejected a wrong digest and a one-byte-short decoded
  budget. The independent reader rejected changed compressed bytes.
  Offline controls rejected altered codec counters for three phases.
  Existing [malformed codec tests](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs)
  are separate.
* Verify [the report checksum](data/REPO-COMP-004-20270101-001/SHA256SUMS)
  and run `python3.14 -B tools/repository-codec-screen/screen.py --check`
  followed by its path. To reproduce the complete screen, use the linked
  instructions with a fresh RunId. Archive only the compact JSON report.

## Consequences

Keep the [existing decision](REPO-COMP-138-DECISION-20261227-001.md).
These observations support the tested opt-in behavior and exact movement
of independent frames. They leave the default, group and dictionary
economics, typical CDC chunk sizes, larger representative applications,
remote costs and cross-platform performance open. There is no comparison
with the A2.4d prototype and no format-freeze claim.
