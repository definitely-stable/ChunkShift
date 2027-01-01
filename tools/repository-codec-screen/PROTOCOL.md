# REPO-COMP-004 · Fixed24 after deduplication

Refs #138, #10 and #144. Frozen before collecting data on 2027-01-01.
The question is whether the current private writer actually applies its
savings rule to each **unique** chunk and permits exact encoded transfer
without losing logical verification. This is a small correctness and cost
screen. It cannot change the Raw default, compare against the pre-Fixed24
A2.4d prototype, or qualify a format freeze.

## Inputs and order

Use the complete public files below from the existing package cache.
Pin their SHA-256 digests in the runner. Do not fetch, commit or upload
any source, pack, or reconstructed bytes.

| Label | Workload |
|---|---|
| assembly | ZstdSharp.Port 0.9.1, lib/net9.0/ZstdSharp.dll |
| archive | Blake3 3.1.0, complete signed .nupkg |
| png | Blake3 3.1.0, logo.png, a member of the archive and therefore correlated |
| assets | Alternating patterned and high-entropy 4 KiB tiles, a proxy for a mixed asset pack |
| pages | Four recurring 1 KiB prefixes with sparse per-page changes and padding, a DB/VM proxy |
| repeated | Zero and repeated low-entropy pages with exact duplicates |
| random | Deterministic SHAKE-256 stream, an incompressible control |

Each generated input is 16 × 4 KiB. No claim about actual games, installed
applications or database snapshots follows from these proxies. Divide
each file into explicit 4 KiB objects with its actual final tail. Feed
the same objects twice in input order to a **single** PackIngest. Fixing
boundaries isolates storage from CDC. Require one pack and no attempt to
encode a duplicate. Measure both suites, Raw and levels 1 and 3, 500 bps,
with the hardware CRC32C option enabled. Record the actual backend.

One .NET Release JIT process per suite. Warm the complete path on the
synthetic mixed workload before measurement. Rotate the policy order by
family and reverse it for the other suite. Alternate the order of the two
transfer kernels. One observation per cell, 42 cells in total. Keep raw
samples and all controls. No confidence interval, speed winner or hardware
generalization is justified. Stop a worker after 60 seconds. Use a private
temporary directory. Bound each file at 512 KiB, frames at 128, occurrences
at 256, one output pack per operation at 1 MiB and per-frame raw and stored
buffers at 4 KiB. Do not pool peak RSS or attribute a process peak to a cell.

## Measurements

* Ingest includes input reading and hashing, verified deduplication,
  compression, readback and installation. Separately prepare the first
  occurrence of each admitted key through PackEncoder with the same
  policy. Include original bytes and key validation in that cost.
* Record raw and stored bytes, 60-byte rows, 168-byte fixed overhead,
  encoder attempts, actual Zstd frames and Raw fallbacks. Count reads at
  the seekable stream API, using a local FileStream wrapper. Do not
  present them as device I/O, network traffic or a bare FileStream result.
* Charge index-only open and full verification with copy bindings
  separately. Shuffle the unique ordinals with a fixed seed, read one
  verified chunk at a time and record one example and the complete pass.
  Restore the entire original logical sequence including duplicates to
  a new file via verified reads. Each compressed point/restore request
  initializes a decoder. Report actual decoder calls. Setup is included,
  with no isolated decoder-startup claim.
* From the same authorized source transfer every unique frame in ordinal
  order by CopyFrameAsync and separately by verified decode and re-encode
  with the original policy. Include finalizing each PackWriter and closing
  its private output. Verify each destination against its descriptor as a
  separate stage. Exclude catalog publication, GC and storage barriers
  beyond those intrinsic to ingest.
* Record wall, process CPU, managed allocations and actual codec calls per
  phase. Use transferred stored bytes for encoded copy throughput and
  logical bytes for restore. State the denominator for every ratio.
  These small, single observations can include scheduling and timer noise.

## Acceptance and negative controls

The prior [decision](../../docs/research/results/REPO-COMP-138-DECISION-20261227-001.md)
continues to govern storage. Defer any default change. Reject a result
if any key, byte, descriptor, policy, output length, read ledger or
activity invariant fails. Require zero codec calls during transfer.
Require every compressed choice to save at least 500 bps against raw
length **plus 60 bytes**, and require only Raw for the random control.
Exercise exact threshold equality and one bps above it at a raw length
of 1,940, both levels and both suites. Reject a wrong physical pin and
a short decoded budget. Include corruption and report tamper controls.

Run the existing independent Python Fixed24 verifier on the generated
packs. Reconstruct the expected unique stream directly from the original
bytes, check each frame boundary and both copies of the input in the
restored output. Check physical payload equality for copy-through.
Physical IDs can vary. Every retained experiment has a RunId and source
fingerprint. Report failures as failures and keep them separate from any
later corrected run.
