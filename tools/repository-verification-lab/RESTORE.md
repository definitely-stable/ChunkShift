# Verified restore experiments

Refs #139, #13, #148, #11 and #145. This addendum covers REPO-VERIFY-002
and REPO-REMOTE-002. It preserves the [earlier point protocol](README.md).
The product remains internal. Direct-addressed A and Pack v1 Fixed24 come
from the isolated #645 snapshot. There is no catalog merge in this change.

## Decision rules fixed before final collection

Reject any affected path on wrong output, an invalid success, a verification
or memory-budget violation, an unexpected retry, an inconsistent plan or a
failed independent counter replay. Measure six paired local samples and seven
HTTP pairs per cell. Use the median of within-sample ratios. Report full
groups, including losses, with min, p50, nearest-rank p95 (the max here)
and raw results. Treat time ratios in [0.95, 1.05] as inconclusive. This is
a short screen on shared hardware. Retain the prior sequential/default gate.

* For a mixed restore recommendation require median W/F reader time and
  managed bytes each at most 0.90 in each runtime, format, hash and reader
  count. Check W/B as the original-reader comparison. To recommend turning
  on witnesses for an individual workload require W/D reader wall and CPU
  ratios at most 0.90 there. W versus F includes all execution changes.
  Report ordered and selected real files separately with file-write times.
* For isolated calls evaluate P/F and P/Z separately. Require a reduction
  in admitted bytes and median P/Z wall and CPU ratios at most 0.90 across
  mixed cells before recommending automatic point protection. Any failure
  defers that policy. Do not select a default from a favorable subset.
* For HTTP compare proof sizes separately to frame-only verification on the
  same single source. Require no additional repeat GETs, at most 10% more
  repeat body bytes and at least 10% lower repeat median time and CPU in
  both workloads and runtimes before recommending proof caching as a speed
  optimization. Account for the initial sidecar separately. A security
  requirement for authenticated block coverage is a separate choice.
  Compare primary and greedy placement on pack count, GETs and bytes.
  Defer provider or placement defaults without provider measurements.

## REPO-VERIFY-002

The same fixture, request list, caller output, logical order and output
checks apply to all six paths. Each path gets fresh readers at open and
retains them through the phases. One untimed warmup per path precedes a
Williams design with each path appearing once per position and each ordered
pair once as neighbors. The orders are `BFZDPW FDBWZP DWFPBZ WPDZFB PZWBDF ZBPFWD`.

| Path | Operation | Witness payload per reader |
|---|---|---|
| B | Existing verified P0 or direct A + Pack v1 point lookup | none |
| F | Previous point reader at `868dd10`, compiled in the lab under a private namespace | FIFO, 16 entries / 2 MiB |
| Z | Current point reader | disabled |
| P | Current point reader, bounded protection of a repeatedly hit FIFO head | 16 entries / 2 MiB |
| D | Current window, physical order and adjacent I/O, one read per occurrence | disabled |
| W | Same window with admission only for another occurrence of the ordinal in this window | 16 entries / 2 MiB |

A point hit in P increments an entry counter up to eight. If eviction is
necessary and the head has more than one credit, spend one credit to defer
the new miss. The last deferred ordinal wins on its next miss if no other
candidate has superseded it. The longest uninterrupted cold scan defers
seven misses per protected head. An admission clears the deferral. No
statistical indicator qualifies bytes for reuse. F, P and W always re-read
and compare the complete representation before skipping CRC, hash or decode.

* `raw` and `zstd` replay the [prior seeded schedule](ReaderTrial.cs) at
  64 KiB with one and four readers. Each sees a first pass over all 64
  unique frames, 384 hot requests in the last 16, then 128 mixed requests
  across all 64. One session per reader. Both SHA-256 and BLAKE3 are run.
* [Two pinned histories](RESTORE-CORPUS.md) use the actual default scanner
  on complete files. `managed-p0` uses raw SDK data. `managed` uses the
  same files with raw and Zstd locations. `source` uses three source
  snapshots. Each session restores every file in order and then the
  prescribed subset with repeats. These are real file contents with
  constructed access patterns. They are not production access traces.
* Split each logical stream into at most 256 requests and 8 MiB of raw
  output per window. B, F, P and Z also assemble into the same preallocated
  logical windows. CPU and wall use process CPU and Stopwatch. `reader_ms`
  includes lookup, I/O, verification, assembly and a byte comparison.
  `allocated` covers this reader phase. `total_ms` and `cpu_ms` also
  include the allocation counter sample and, on real files, creation,
  writing and close. Reopen, length, SHA-256 checks and cleanup follow
  timing. No fsync or device-cold claim. Open costs are measured separately.
  The lab retains the fixture and all caller windows. RSS is a process
  snapshot including both, not the reader memory bound.
* `stored` is required stored payload including repeats, or physical size
  on open. `admitted` measures witness payload, including any transferred
  private compressed buffers. `stored_hash` counts extra SHA-256 bytes
  for Zstd on reader misses. `reads` counts payload read calls. All three
  fields are unavailable on B/F. The traces and `audit_restore.py`
  independently reproduce the request plans, admission and accounting.

## REPO-REMOTE-002

Use three mixed Raw/Zstd Fixed24 packs under a pinned local direct index.
Generate 32 distinct 96 KiB SHA-256 frames with `Random(148)`. For odd
ordinals repeat the first quarter four times before ingest. Two packs
hold disjoint halves and a third contains all frames. Remove local payloads
after publication. `RangeTrial.cs` restores to a bounded output stream
over actual loopback HTTP/1.1 single-range requests. The two fixed orders
contain 10 sparse or 23 mixed occurrences, including partial ends and
duplicates. `audit_ranges.py` independently computes the ranges from the
retained sizes and checks the expected output digests.

* Mode −2 selects the first eligible source in caller order (halves
  before the complete pack). Mode −1 greedily selects the source with
  most outstanding keys, then estimated transfer cost, then pack ID.
  Mode 0 uses only the complete pack with frame verification. Positive
  modes add an independent BLAKE3 block index to that same complete pack.
  Units are KiB per block. The index is external and rebuildable. This
  prototype has a flat list of leaf digests under one parent. It has no
  Bao wire compatibility or trusted-root distribution protocol.
* Serve packs and proof objects on one origin. Set strong per-object tags
  and a required version response. Limit both the HTTP session and the
  reader to two concurrent downloads. Use an 8 KiB coalescing gap and
  4 MiB transfer cap. No injected delay, pricing or provider extrapolation.
  Only payload and proof bodies cross HTTP. Index metadata is local.
* Warm each mode once, then rotate the seven modes through every position
  for each request pattern. Each pair starts a new HTTP session. First
  includes sidecar GET and validation where selected and opening the pinned
  view. Repeat reuses connections, view and verified sidecar. Every frame
  is fetched, CRC-checked, decoded if necessary and logically hashed again.
  `first_ms` measures setup plus time to the first verified unique frame.
  `total_ms` includes the verified stream write. Compare output afterwards.
  CPU and managed allocations include client and server. Count GETs at the
  server and reconcile with application sends and actual 206 body bytes.
  `peak` is the maximum admission count in the session so far.

## Reproduction

Use Linux x64 and Python 3.14. Fetch the exact source rev, previous PR head
`868dd108d8694c3646c4b7da20fcde4bc72fbbcf` and isolated stack
`b86e4db1c94929af7c6c977b1b57a65621d11623` as Git objects. See
[corpus preparation](RESTORE-CORPUS.md) for the two SDK directories.
Run from a clean checkout of the measurement commit. Keep other builds and
test processes idle. Each runtime/dataset uses a fresh Release process with
tiered compilation off and four logical processors. No results are reused
across revisions.

```sh
lab=tools/repository-verification-lab
run=$(mktemp -d)
python3.14 -B "$lab/restore_corpus.py" "$run/corpus" --sdk10 "$sdk10" --sdk11 "$sdk11"
python3.14 -B "$lab/qualify_stack.py" "$run/stack"
python3.14 -B "$lab/collect_restore.py" "$run/stack" "$run/corpus" "$run/data"
python3.14 -B "$lab/analyze_restore.py" "$run/data/REPO-VERIFY-002" "$run/data/REPO-REMOTE-002"
```

The collector builds before timing and checks the integration fingerprint
on both sides. Retain each compressed TSV, its uncompressed hash, command,
timestamps, runtime, provenance and DLL digest. A new measurement needs
unused RunId sequences via `--local-id` and `--remote-id`.

## Follow-up fixed before collecting the second sample set

In the first set, compressed mixed windows allocated close to four times
the managed bytes of D. The fixed-size Zstd workload repeatedly evicts
equal-sized private stored arrays. Change only window admission so it can
reuse one of those completely detached arrays after a full overwrite.
Qualify both runtimes again. Run the exact same six-lane schedule for
`zstd` alone with `collect_restore.py --zstd-followup --local-id 23`.
Keep both datasets. Check identical logical work, counts and output and
require at least a 20% drop in median W mixed allocations in **each**
hash/runtime/reader cell against the first set. Keep the original mixed
W/F time and allocation gate. Report W/D and timing changes separately.
Use `--followup PATH` with the analyzer for the extra measurement folder.
