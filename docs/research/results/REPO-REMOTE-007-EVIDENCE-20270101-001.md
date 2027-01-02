# Fresh repository readers on two local object services

**REPO-REMOTE-007/EVIDENCE-20270101-001** · 2027-01-01 · **ADOPT the local interoperability test**

Refs [#13](https://github.com/definitely-stable/ChunkShift/issues/13) and
[#148](https://github.com/definitely-stable/ChunkShift/issues/148) ·
[frozen protocol](../../../tools/repository-remote-lab/COLD.md) ·
[006 control](REPO-REMOTE-006-EVIDENCE-20270101-001.md).

## Question and rule

Can a new client reconstruct G2 with only the trusted generation head, ref name, origin
and a read grant? Require the entire original publication and reconstruction control
on both services and equality with the archived semantic counters. Require exact physical
coverage, metadata ledgers and verified output for both byte caps in separate processes.
The rule excludes elapsed time, overlap masks and peak slots from cross-run equality.
A missing control or incomplete execution defers the decision. A reproducible service
correctness failure rejects that profile. No latency threshold applies.

## Runs and exclusions

Linux 6.18.64 x64, Debian 13, AMD EPYC 9V74, affinity 0–3, two logical CPUs in
each .NET worker, SDK 11.0.101 and .NET 10.0.16 Release JIT. CPython 3.12.14,
botocore 1.45.11 and Node.js 24.22.3. SeaweedFS 4.60 and Miniflare 5.20261217.1
with workerd 1.20261217.1 ran in sequence on literal loopback. Each provider had
a new private runtime directory and ephemeral synthetic credentials. Each attempt
used a clean tree. Both complete observations are retained, including the failed startup.

| RunId within REPO-REMOTE-007 | Elapsed | Result |
|---|---:|---|
| [RUN-20270101-001-cd5201c-linux-x64](data/REPO-REMOTE-007-20270101-001/cache-path-rejection.json) | 16.058 s | Both controls passed. Both first fresh readers stopped before requesting any grant. Excluded from the adoption decision. |
| [RUN-20270101-002-47607b3-linux-x64](data/REPO-REMOTE-007-20270101-001/cold-readers.json) | 22.665 s | Both controls and four isolated reader processes passed. No samples dropped. |

The initial worker passed a relative directory to the metadata cache. Its path
validator requires a fully qualified directory. The control finished on each provider,
then its 4 MiB reader rejected startup with argument category 8 and zero grants.
The driver skipped that provider's 64 KiB reader. The second revision resolves the
same private path and identifies cache admission before constructing the cache.
The publisher, fixture, authentication, verification and decision rule stayed unchanged.

| Input | Run 001 | Run 002 |
|---|---|---|
| Git | `cd5201c0641f400e278c456de521e314a0eb4ceb` | `47607b3c8cbb992d4926307e3058f80b12e769cf` |
| Definition SHA-256 | `cb855b25d3c15f40d20e2065d9728bced93c3218b27689df32a69709890864b2` | `07dda9dd255d1152198485137d40b6fdbad20d4944ea095d9976c25a03ea9b27` |
| Raw JSON SHA-256 | `438454f6e6d14e5bc6dc3fac68a623c64306857f44b3936c54a9db5da2306b92` | `f1ad984d41cd50ff728a195a1fd810065ceaf1539c8b509c04c798221a7d5750` |

Both records include UTC starts, the same synthetic 006 corpus fingerprints,
the provider source digest, runtime binary digests and the three assembly digests.
The definition covers 48 tracked files. The unchanged 11-file provider definition hashes to
`996e11ea4046b04254a014218fa4eef446fd9f114a94a65b1498bd9953c3fe63`.
The original [006 decision bytes](data/REPO-REMOTE-006-20270101-001/local-commit.json)
remain pinned by SHA-256 `b2940eb83ab07b191df6c05e6b29671aa2ac60eb33739364c5afaef240d1f606`.

## Control, process boundary and byte accounting

The strict publisher at the integrated base `b5932cf` passed the 21-row control
on both services in both runs. G1 replay performed no writes. The losing writer
had verified its immutable objects before G2 won. Its conditional update lost.
The old pin remained readable. A wrong pack validator received 412 without
installing output. All nonvolatile control counters matched 006, including the
two separate single-byte pack probes used by that control.

The publisher handed its verified G2 head to the driver through a private pipe.
It exited and the driver removed its entire working tree, including cache and
output files, before starting each new [reader](../../../tools/repository-remote-lab/ColdReader.cs).
Each reader received the head and name over the pipe, the origin and GET-only
grants. It used the authenticated local CSM metadata to select the forward-only file.
No external index, publisher object map, transport validator, seed, HEAD request or
one-byte probe was needed to bootstrap a reader. The first useful range established
the transport validator for its binding. The production path retained full selected
frame and assembled-file verification.

| G2 metadata admission | Immutable hits / downloads | Ref GETs | Index bytes | Total body bytes |
|---|---:|---:|---:|---:|
| Control after G1 | 2 / 5 | 2 | 926 | 2,604 |
| Empty cache | 0 / 7 | 2 | 1,470 | 3,794 |
| Reopened cache, both paths | 7 / 0 | 2 | 0 | 256 |

The empty reader needs another 1,190 bytes compared with the incremental control.
They comprise the shared G1 manifest and segment. Both readers downloaded one
generation, one root, one catalog, two segments and two manifests. The two
128-byte ref comparisons remain mandatory on every admission.

| Full G2 mode | 4 MiB GETs | 64 KiB GETs | Body bytes per restore | Verified local keys |
|---|---:|---:|---:|---:|
| Control with pre-pinned pack validators | 2 | 15 | 917,535 | 0 |
| First useful ranges in a fresh process | 2 | 15 | 917,535 | 0 |
| Repeat with warm metadata and no seed | 2 | 15 | 917,535 | 0 |
| Verified existing output as input | 0 | 0 | 0 | 12 |

The two Raw prefixes covered 462,774 and 454,761 bytes. At 64 KiB the split is
8 + 7 requests, with no gaps, overlap, retries or rejected packs. The application
grant ledger in each fresh process counts pack GETs as a subset of immutable GETs.
Both remote restores plus the local replay required 4 pack grants at 4 MiB or 30
at 64 KiB, seven immutable metadata grants and four ref grants. Reopening metadata
alone saved no payload. Explicit, reverified existing-output inputs supplied all
12 keys. Python independently regenerated and compared every output byte.

## Timing boundaries

Single observations in milliseconds, including network and local verification
inside each operation. File restores include verification before install.
The existing-output scan, process startup and driver-side checks are outside the
restore timer. Each reader starts with a new HTTP source. Provider caches and host
load are uncontrolled. The fixed order and sample size preclude speed rankings.

| Local fixture | Cap | Cold pin | Warm pin | Control full G2 | First full G2 | Repeat | Existing output |
|---|---|---:|---:|---:|---:|---:|---:|
| SeaweedFS | 4 MiB | 1,693.589 | 18.578 | 14.559 | 218.186 | 42.269 | 34.900 |
| SeaweedFS | 64 KiB | 624.350 | 18.083 | 37.915 | 1,422.855 | 74.659 | 36.722 |
| Miniflare | 4 MiB | 367.830 | 33.970 | 39.598 | 170.881 | 30.757 | 24.587 |
| Miniflare | 64 KiB | 328.293 | 26.856 | 152.369 | 307.753 | 79.062 | 103.713 |

## Consequences

Retain this optional local test for the validated bootstrap path. Keep direct A,
Fixed24, production defaults and public APIs unchanged. The source of a trusted
head remains a deployment responsibility. This experiment supplies one already
verified pin and retains every object for the whole run. It does not qualify hosted
S3 or R2, arbitrary CDN behavior, WAN cost, credential renewal, historical deletion,
durability or multi-client scale. The [offline oracle](../../../tools/repository-remote-lab/cold_audit.py)
validates the completed decision and the original 006 control without any provider.
