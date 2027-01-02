# Hosted conformance for verified local transfers

**REPO-REMOTE-001/EVIDENCE-20270101-002** · 2027-01-01 · **DEFER production selection**

[#148 E1](https://github.com/definitely-stable/ChunkShift/issues/148) ·
[#678](https://github.com/definitely-stable/ChunkShift/pull/678) ·
[frozen protocol](../../../tools/repository-local-ranges/README.md) ·
[prior Linux calibration](REPO-REMOTE-001-EVIDENCE-20270101-001.md) ·
[manifest](data/REPO-REMOTE-001-20270101-002/manifest.json)

**All three jobs passed.** The same .NET 10 plans produced the same verified bytes,
physical coverage and managed call counts across platforms. Gather avoided the explicit
assembly copy everywhere. Its latency advantage on both hosted Linux machines reversed
on Windows. Keep contiguous reads per extent as the reference and leave dispatch unchanged.

## Runs and decision rule

[Workflow run 53210738732](https://github.com/definitely-stable/ChunkShift/actions/runs/53210738732),
attempt 1, checked out clean PR head `bc935c7891ea10eed8d4bb9403ce648c67f83989`.
The worker and workflow match merge `a27961e`. The jobs ran on the PR head.
SDK 11.0.101, .NET 10.0.16 Release JIT, tiering disabled, one reported logical processor.
The manifest records full RunIds, source and protocol fingerprints, job URLs and raw file hashes.

| Runner | Raw controls | Raw sample | Sample process peak working set, B |
|---|---|---|---:|
| [Ubuntu 24.04 x64](data/REPO-REMOTE-001-20270101-002/linux-x64/host.json) | [check](data/REPO-REMOTE-001-20270101-002/linux-x64/check.json) | [sample](data/REPO-REMOTE-001-20270101-002/linux-x64/sample.json) | 63,152,128 |
| [Ubuntu 24.04 ARM64](data/REPO-REMOTE-001-20270101-002/linux-arm64/host.json) | [check](data/REPO-REMOTE-001-20270101-002/linux-arm64/check.json) | [sample](data/REPO-REMOTE-001-20270101-002/linux-arm64/sample.json) | 63,864,832 |
| [Windows 2025 x64](data/REPO-REMOTE-001-20270101-002/windows-x64/host.json) | [check](data/REPO-REMOTE-001-20270101-002/windows-x64/check.json) | [sample](data/REPO-REMOTE-001-20270101-002/windows-x64/sample.json) | 53,133,312 |

Reject any mismatch in coverage, frame verification, counts or output. The protocol limits
hosted runs to functional checks and diagnostics. Changing the default requires repeatable
median and tail gains on representative storage, native traces on each platform, comparable
queue and memory limits, and full cancellation and recovery checks.

## Coverage and counters

Each job rebuilt direct A over one 425,356-byte Fixed24 pack of 55 Raw SHA-256 frames.
Each plan selected 24 complete 8 KiB frames for 26 reordered occurrences, including two
repeats and partial endpoints, producing 212,766 bytes. Input included private copies of
all range bytes and integrity checks on the full selected frames. The worker checked gap
bytes against the fixture outside timing. Gapped and islands produced identical logical bytes.

| Plan | Extents | Transferred and explicitly copied, B | Gap, B | Managed reads, contiguous / individual / vector |
|---|---:|---:|---:|---:|
| Dense | 1 | 196,608 | 0 | 1 / 24 / 1 |
| Gapped | 1 | 225,280 | 28,672 | 1 / 31 / 1 |
| Islands | 8 | 196,608 | 0 | 8 / 24 / 8 |

A vector starts at one file offset. Eight disjoint extents still took eight vector calls.
Ordered and offset writes each took 26 managed calls. Gather and assembly each took one.
Only assembly explicitly copied 212,766 output bytes. All eight depth-four lanes reached
four outstanding managed calls. Device queues, runtime copies and **native syscall counts
were unobserved**. The earlier local Linux strace applies only to its own traced run.

Each job passed 38 controls including EOF, coverage errors, corruption, substituted keys
and pre-cancellation. Python independently reconstructed the expected output hashes and
checked all three plans and 50 lanes per job. The worker compared actual input and staged
output bytes to its oracle. No observations were excluded.

## Diagnostic differences

Two warmups preceded 21 rounds per lane with order reversed and rotated. Nearest-rank
wall p50 / p95 in µs below use the gapped plan, async, one operation outstanding. Read
and write stages were timed separately. The output stage used an already verified window.

| Operation | Linux x64 | Linux ARM64 | Windows x64 |
|---|---:|---:|---:|
| Contiguous read | 184.73 / 416.96 | 190.66 / 588.61 | 323.80 / 901.20 |
| Individual read | 233.98 / 368.23 | 265.57 / 319.02 | 1,261.90 / 1,578.20 |
| Vector read | 193.94 / 481.04 | 204.24 / 263.87 | 1,346.30 / 1,618.00 |
| Ordered write | 168.10 / 201.39 | 165.18 / 265.45 | 1,013.10 / 1,352.20 |
| Offset write | 169.05 / 187.26 | 179.31 / 256.90 | 973.10 / 1,211.30 |
| Gather write | 60.12 / 63.65 | 78.55 / 93.07 | 997.80 / 1,345.80 |
| Assemble and write | 68.49 / 201.35 | 86.47 / 406.64 | 171.80 / 294.10 |

Across matched plans and modes, vector had a higher median than contiguous in all seven
pairs per host. Gather beat assembly at both percentiles in all six pairs on each Linux
host and lost all six on Windows. The example's median process allocations for gather
versus assembly were 1,968 / 213,336 B on both Linux hosts and 1,184 / 213,480 B on
Windows. Offset beat ordered at the median in 1/6, 0/6 and 6/6 pairs respectively.

Windows recorded zero process CPU delta in 1,012 of 1,050 rows. The remaining 38 deltas
were multiples of 15.625 ms. Per-lane CPU comparisons across these platforms are unreliable.
Small warm files, one sample process per host and private output without fsync leave cold
media, durable output and the cause of the Windows timings open. Capture native file IO
and repeat on controlled storage before selecting an output strategy.

## Replay

All three artifact SHA-256 values matched the workflow receipts. Windows JSON uses LF in
the repository. The manifest records both original and stored hashes. Replay the archived
pairs from the repository root with Python 3.10+ and Bash.

```sh
set -e
d=docs/research/results/data/REPO-REMOTE-001-20270101-002
for p in linux-x64 linux-arm64 windows-x64; do
  python3 -I -S -B tools/repository-local-ranges/verify.py --pair "$d/$p/check.json" "$d/$p/sample.json"
done
```
