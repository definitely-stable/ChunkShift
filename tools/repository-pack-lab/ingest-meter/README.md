# REPO-INGEST-005 · CPU and private pack space

Refs #133 and #10. Measure the bounded **pack ingest** phase on Linux
x64. [REPO-INGEST-004](../V1-INGEST.md) separately covers contention,
catalog CAS and installed orphan bytes. This probe ends at verified
promotion of a closed batch and does not create a repository head.

## Fixed controls

Each process makes its own scratch directory and warms the selected
suite once with eight distinct frames and 16 appends. Keep warm files
outside the measured directory. Each measured cell appends 256 Raw
frames of 65,536 bytes using either SHA-256 or BLAKE3. Chunk `i` contains
16,384 little-endian uint32 values `i*65536 + 4*j`. Use either 256
distinct frames or 64 repeated in four passes. Prepare all keys and
input bodies outside the timer. Measure from construction through
disposal, including writes, duplicate comparisons, flushes, rereads
and verified promotion. Keep the default portable CRC and no compression.
Target exactly 32 full frames per pack. Limit each process to one CPU
and 512 MiB of managed heap. Run two paired blocks in reverse order
including all controls. Keep every attempt.

1. For each of (SHA-256, 256), (SHA-256, 64), (BLAKE3, 256), (BLAKE3, 64)
   run plain then timed. Reverse the entire list for block two.
2. Report wall time, process CPU, allocated bytes, lifetime peak RSS
   (including warmup and fixture), temporary and installed lengths,
   pack count, throughput and duplicate cost. Use only plain workers
   for throughput. Each cell has 16 MiB of logical input.
3. In the timed **private copy only** bracket the synchronous
   `PackInput.VerifyKey` call body (digest initialization, bytes,
   finalization, key comparison and disposal) and each physical SHA-256
   `AppendData` in `PackWriter` and `PackIndex` with Linux
   `CLOCK_THREAD_CPUTIME_ID`. No span covers an await. Exclude CRC,
   scanner and precomputed input keys, physical hash construction and
   finalization. Report the measured proportion of total process CPU
   in these bodies. Report empty-clock calibration separately. Do not
   silently subtract, extrapolate to publication, or call this the exact
   cost of every hash-related instruction.
4. Count bytes on each channel. For `U` distinct chunks, each append
   validates one key, whether new or duplicated. Seal and promotion
   each validate all `U` keys again. Logical calls must equal
   `256 + 2U`. Physical SHA input must equal one batch length on write
   and two on verification. Plain builds contain no timing changes.
5. The single sequential producer grows each private file monotonically,
   seals every pack and only then starts no-replace renames. Sum file
   lengths after each close and remove those same charges after each
   successful move. This captures the exact high-water mark of private
   **logical file lengths** in the fresh staging directory. It excludes
   blocks, filesystem metadata, directory entries, and any storage above
   the pack layer. Require `U*(65536+60) + (U/32)*168` bytes at peak, all
   those bytes installed, zero residual charge, and no other entries.
   Physical amplification is that length divided by logical input bytes.
6. Recheck every promoted file using the independent Python Pack v1
   verifier with the reported descriptor. Match every frame against
   the source in ingest order, independently of timing measurements.

**Decision rule.** Reject a mismatched byte, count, geometry, call trace,
input, or missing cell. An incomplete run carries no decision. Decision
scope is admission of the measurement protocol and accounting for this
fixture. There is no timing winner, production capacity estimate or
change to a hash suite, compression policy or physical format.

## Reproduction

From a clean source revision with .NET 10 runtime, SDK 11 and Python 3.14,
use an existing empty working directory outside the checkout. The build
script copies tracked source files to two new private directories and
adds only the lab runner and the specified clocks. It never writes to the
source tree. The probe uses Linux x64 and a local filesystem supporting
the private pack lifecycle. Reserve 1 GiB outside the existing package
cache. Substitute an available CPU number.

```sh
lab=tools/repository-pack-lab/ingest-meter
out=$(mktemp -d)
export DOTNET_PROCESSOR_COUNT=2
for name in plain timed; do
    python3.14 -B "$lab/build.py" "$out/$name" "$name" || exit 1
done
taskset -c 0 python3.14 -B "$lab/run.py" "$out" REPO-INGEST-005/RUN-YYYYMMDD-NNN-SHORTSHA-linux-x64
python3.14 -B "$lab/check.py" "$out/results.json" "$out/cells"
```

The JSON summary can be rechecked without the scratch directory. That
check covers accounting and run identities only. Reproduction of the byte
checks requires the physical files produced by the worker.
