# REPO-PUBLISH-005 · One 10M physical pack set at the preparation boundary

**REPO-PUBLISH-005/EVIDENCE-20270101-003** · 2027-01-01 · Refs #11 and #145

**DEFER** end-to-end qualification at 10M. Eleven accepted preparation
groups produced **202 Raw Fixed24 packs, 640,034,000 bytes** in one
private fixture. All 10,000,000 distinct four-byte bodies and the extra
physical zero match. Two additional ninth-group attempts failed the
resource gate. The terminal receipt has `Next=publish` and **zero**
generations. No 10M index exists in this evidence.

[Worker contract](../../../tools/repository-pack-lab/V1-PHYSICAL.md) ·
[Reservation and stop rules](data/REPO-PUBLISH-006-20270101-001/PLAN-10M-100M.md) ·
[Earlier 1M result](REPO-PUBLISH-005-EVIDENCE-20270101-001.md) ·
[Independent history check](REPO-PUBLISH-005-EVIDENCE-20270101-002.md)

## Question and rule

Can repeated bounded `prepare` calls produce exactly the intended pack
set while preserving the previous verified prefix? Start once, then
pass only the last admitted checkpoint. Recheck all prior pack digests.
Require successful exit, the expected shape and next stage, byte agreement
with the independent decoder and the resource gates below. Stop on any
failure. Preserve a rejected attempt even when its output is identical.
The pre-existing worker contract and reservation plan apply. The corrected
worker plan governs image sizing. The aggregate verification was specified
separately after preparation and frozen before reading the final packs.

The profile uses SHA-256, accelerated CRC32C (`sse42-x64`), capacity
50,000 and the existing direct A configuration. There is no comparison
arm. Every number below is a single process observation for gate review.
The groups differ in workload, and repeated attempts had different cache
conditions. No throughput estimate or percentile follows from these rows.

## Records and admission

The worker IDs are `REPO-PUBLISH-005/RUN-20270101-NNN-1fbc924-linux-x64`.
Times in the table are seconds, rounded after checking full precision.
CPU is worker child CPU against the nominal estimate. Wall covers the
outer invocation from launch through exit against the proposed budget.
RSS is the worker's reported peak in bytes. Major faults are cumulative
at the end of resume and creation, in that order. The first call has
only creation.

| NNN | Group | Prepared packs | CPU / estimate | Wall / budget | RSS | Major | Decision |
|---|---:|---:|---:|---:|---:|---|---|
| 011 | 1 | 20 | 8.999† / 16.351 | 9.688 / 50 | 87,044,096 | 0 | retain† |
| 012 | 2 | 40 | 10.167 / 16.991 | 11.070 / 51 | 91,136,000 | 0 → 0 | retain |
| 013 | 3 | 60 | 9.796 / 17.631 | 10.013 / 53 | 90,599,424 | 0 → 0 | retain |
| 014 | 4 | 80 | 9.880 / 18.271 | 10.148 / 55 | 92,401,664 | 0 → 0 | retain |
| 015 | 5 | 100 | 9.780 / 18.911 | 10.067 / 57 | 89,849,856 | 0 → 0 | retain |
| 016 | 6 | 120 | 9.897 / 19.551 | 10.137 / 59 | 92,184,576 | 0 → 0 | retain |
| 017 | 7 | 140 | 8.964 / 20.191 | 9.211 / 61 | 97,873,920 | 0 → 0 | retain |
| 018 | 8 | 160 | 8.941 / 20.831 | 9.168 / 63 | 92,012,544 | 0 → 0 | retain |
| 019 | 9 | 180 | 11.962 / 21.471 | 12.564 / 65 | 94,392,320 | 3 → 3 | **reject** |
| 022 | 9 | 180 | 18.309 / 21.471 | 19.490 / 65 | 95,215,616 | 4 → 5 | **reject** |
| 023 | 9 | 180 | 14.571 / 21.471 | 15.253 / 65 | 97,615,872 | 0 → 0 | retain |
| 024 | 10 | 201 | 10.499 / 22.097 | 11.701 / 67 | 91,242,496 | 0 → 0 | retain |
| 025 | 11 | 202 | 1.162 / 8.414 | 1.253 / 30 | 51,056,640 | 0 → 0 | retain |

† The first driver enforced exit, shape, budget, 50 s wall and RSS.
Its recorded CPU covers only creation (8,998.888 ms). It recorded two
major faults across all children, including git and the sizing process,
without a worker-only delta. The worker sample itself is zero. Keep this
as preparation evidence with incomplete first-process accounting. A
paging-free whole invocation cannot be inferred. Subsequent drivers
captured worker CPU and fault deltas, required zero worker major faults
and zero sampled swap, and checked scratch cleanup. The replay compares
CPU to the nominal estimates separately from the launcher's wall gate.

Across the 13 attempts all workers exited zero. All 563 external samples
(before, approximately 250 ms apart while running, and after) show zero
cgroup swap. Minimum repository and scratch free space was 7,315,570,688
and 17,871,847,424 bytes. Minimum cgroup headroom was 26,981,666,816
bytes. At most 74 descriptors were seen in the periodic samples. Sampling
does not bound unobserved spikes.

## The ninth group

019 and 022 each stopped at the external gate after producing files.
Their final major counts were **3 and 5**. Summing phases double counts
faults. The child deltas corroborate the final values. Both attempts
were within nominal CPU, wall and RSS limits. Zero swap alone cannot
explain the faults or establish absence of file paging.

After each rejection, a separate Python pass decoded the newly written
bytes under the same 128 MiB address-space cap. Each attempt was kept
separately. Before retry, the operator checked group 8's receipt and its
160-entry prefix, copied those 160 files to an empty private directory,
checked the SHA-256 of every source and copy, reinstated the prior receipt
and a fresh lock, and returned that directory to the original private
path. This is a trusted lab procedure before any generation exists.
It grants no recovery authority in a published repository.

All three attempts used predecessor
`d487490e97f7f2e978785dc39e94147f4a550c1217474e29267c30948e79246a`.
Their next receipt bytes were identical, with SHA-256
`e8487fa99c60ad1d0fd5a38324fad78c66c0ecd81edd42419e2ef36e72276883`.
The byte audits do not overrule rejection. Only 023 advanced the retained
chain. Group 10 then produced
`65fa5eef6f97795c3515d526e9a00bf0e3f727c1f2d906847c6ab4676f28a106`.

Before each of 023–025, the operator separately checked an inventory of
203 runtime, application and native files by SHA-256. These reads can
affect cache residency. The inventory and checker digest are retained.
Individual access traces for these reads are unavailable. The same
limits remained in effect. No causal inference about the faults follows.

## Reproducing the checks

Preparation used a clean tree at
`1fbc92437f3a7663143deaee46372e3fa6c9776b`. The Release build at
`d1b18152871c473de857a3926ba2c0c8ced4d954` differs only in the worker
documentation. SDK 11.0.101, .NET 10.0.16 JIT, CPython 3.14.10, Debian
13 Linux x64 and a shared AMD EPYC 9V74 host. One allowed CPU (3),
private overlay filesystem and separate tmpfs scratch. The host exposes
no physical device model. The five application DLL pins were rechecked
while collecting the evidence. The Python executable SHA-256 was checked
**after** the worker runs and after the aggregate pass,
`32b6777d62aba66726091c65e4a4631073a49b069e4267cc83d4a5df14009f91`.

The original preparation command template is shown for provenance.
Use the [worker setup](../../../tools/repository-pack-lab/V1-PHYSICAL.md)
with a fresh trusted path for a separate experiment. Start with
`pin=start`, choose `seconds` from the corresponding row and admit each
completed group before any further invocation. Paths are part of lab
receipts, so a fresh fixture has its own checkpoint chain.

```sh
export DOTNET_PROCESSOR_COUNT=1 DOTNET_GCHeapHardLimit=30000000
export TMPDIR="$PRIVATE_SCRATCH"
taskset -c 3 dotnet "$dll" repo-physical plan 10000000 50000 accelerated
taskset -c 3 dotnet "$dll" repo-physical "$PRIVATE" 10000000 50000 \
    accelerated prepare "$pin" "$seconds"
```

The heap limit is hexadecimal (768 MiB). Require at least 512 file
descriptors, over 10,000 free inodes on both volumes, starting floors
of 3.1 GB and 1.25 GB, over 3 GiB free cgroup headroom and peak RSS
below 1 GiB. The retained `sizing` plan supplies group boundaries and
time estimates. Use the corrected `checkPlan` for byte budgets. Its
GIX image bound is 620,339,918 bytes, repository allowance 2,568,162,618
and scratch limit 920,000,092. These index values remain estimates.

The local drivers used `python3.14 -B`. 011 used separate launch and
check steps. 012–019 used the cohort driver, 022 its retry variant and
023–025 the variant following the runtime inventory check. Their hashes
and the post-rejection audit and restoration script hashes are in
`auxiliarySha256`. Machine-specific launch scripts and pack files are
excluded from the checkout.

The per-group Python checks used
[the independent pack decoder](../../../tools/repository-pack-lab/physical_oracle/packs.py).
Each checked the Castagnoli test value, inventory, whole-pack SHA-256,
expected PackId and body bytes, Fixed24 rows, CRC32C, metadata, hash
ordering, full identities and ordinal coverage for the newly added files.
Groups 1–9 each have 20 packs and 1,000,000 frames. Group 10 has
19 × 50,000 + 47,952 + 1,024 frames. The last pack has 1,024 new bodies
and one extra zero. Only the distinct values contribute to the logical
SHA-256.

### Retained data

| File | SHA-256 |
|---|---|
| [Original records](data/REPO-PUBLISH-005-20270101-003/cohorts.json.gz) | `c1d5ba5052b24f3fbde80e042f701ca695572c6fd5fb32b0843722835c264f22` |
| [Read-only verifier](data/REPO-PUBLISH-005-20270101-003/replay.py) | `4df69be3ee9d77f770e106515f8ce5d31fdef314d42716d0262631f070b512eb` |
| [Aggregate capture](data/REPO-PUBLISH-005-20270101-003/aggregate.json) | `39970d28e8f0a9af4b218359709038b6f48e197a5416755794bda72df61f20c1` |

The gzip contains 590,213 uncompressed ASCII bytes with SHA-256
`aeaac3c468ce1c59d72a074d7a30c10dae0ce43b9c1288a47e0938fb122d877f`.
`raw[filename][NNN]` preserves exact text including JSON whitespace for
each external driver record, worker report, stderr, decoder result,
receipt and the separate fields extract where collected. The driver
records include timestamped load, cgroup, CPU, space and inode samples.
`rejectionReceiptsSha256` records the retained receipt, snapshot and
private file checks. `sourceSha256` pins the two protocols, sizing
profile, worker and decoder at preparation time. The sole lab directory
name inside the exact receipts is inert. The verifier never follows it.

From the repository root, recompute the ledger and all logical digests
using the Python standard library alone.

```sh
data=docs/research/results/data/REPO-PUBLISH-005-20270101-003
(ulimit -v 131072 -t 45
 timeout 55s taskset -c 3 python3.14 -I -S -B "$data/replay.py")
```

This checks the archive pin, coverage, report and stderr digests, resource
observations, prior links, retries, unchanged prefixes and exact terminal
shape. It reconstructs expected UInt32LE bodies from 0 to 9,999,999 and
compares every cohort digest. Only with an explicitly supplied, quiescent
copy of the original private directory can the verifier also inspect the
captured pack bytes.

```sh
(ulimit -v 131072 -t 45
 timeout 55s taskset -c 3 python3.14 -I -S -B "$data/replay.py" --private "$PRIVATE")
```

## Aggregate result and next boundary

`REPO-PUBLISH-005/RUN-20270101-026-5b6f5e0-linux-x64` used a clean
`5b6f5e035823d91057a8f0edf0c579dff668acd8` and the second command
once. It checked the exact inventory and terminal receipt before and
after a single sequential pass. The verifier uses one bounded pack
(up to 3,200,168 bytes), a 50,000-value body buffer and the fixed ledger.
It rehashed each entire file against its independently decoded pin and
compared every actual body, including the final duplicate. It did not
repeat the more expensive per-row decoder. The child peak was 18,464
KiB under a 128 MiB address-space cap. The private and offline summaries
agree on all shared fields. Only the private pass emits `packStreamSha256`.

In zero-based pack order, identities are SHA-256 of ASCII
`scale-v1/physical-10000000-50000/{ordinal}`. Descriptors concatenate
the binary identity, binary whole-pack SHA-256, UInt64LE file size and
UInt32LE frame count for each pack. Physical bytes cover entire files.
Logical bytes cover exactly 40,000,000 bytes in distinct value order.

| SHA-256 input | Digest |
|---|---|
| Terminal receipt, 13,719 bytes | `3152f1f95bcc37cf240e27cf3aaefcad839f5cd6bcdc3ecbf98c6184e39f1d93` |
| Descriptor sequence | `493dfb5dc099e1e5ccbf775b7f0daa2821d7af1285a0d695765bde28845d9172` |
| Physical bytes | `0217b956fe44edae7e447881d4db0e6934641eb497c5594d46f45166eee8c239` |
| Logical bytes | `8a966ce88ca6210619d99704f93a981eaa59665c5033711826783c127ff88c01` |

The terminal fixture holds 640,047,719 logical file bytes including the
receipt. Preserve the external pin. Under #11 and #145, separately
qualify the admission-sort boundary and budget the indivisible
publication, appends, compaction, rebuild, history, queries and restore
with independent index replay. This preparation exercises none of those
steps and supports no 100M reservation, format freeze or performance claim.
