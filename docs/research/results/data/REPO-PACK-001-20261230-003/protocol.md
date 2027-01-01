# REPO-PACK-001 · Short rebuild check for #144

A separate Linux x64 JIT diagnostic after the [full campaign](../../REPO-PACK-001-EVIDENCE-20261230-002.md).
Test bounded whole-frame reads and sorting packs instead of locations.
Use the same files on both revisions. Reject changed descriptors, any
difference in the ordered v1 location map, a wrong count or an incomplete
pass. Look for lower median wall time versus 7914cc8 in **both** dense
suites and check the new times against P0. Keep contrary results. This
short experiment cannot approve defaults, declare a population speedup
or replace the platform campaign.

* Generate once with the existing PackV1Bench worker, full stress inputs,
  smoke path checks, 32 MiB target, portable CRC. Dense uses 65,537 distinct
  little-endian 8-byte values in two files per suite. Include both P0 and
  v1 Raw. Check a small FastCDC control with BLAKE3, zstd L3 and a one-byte
  final chunk. Use pack filenames in reverse order.
* Time only the production rebuild call, including open, verification
  and result construction. Check the returned map outside timing.
  Use two serial blocks in opposite order. In each block run each cell
  in a fresh process, tiering off, one warmup, two measured passes.
  Keep all four warm samples including outliers. Compare median and range,
  process CPU and allocation deltas. There are only two independent process
  launches per cell. Do not infer request percentiles or confidence bounds.
* Count reads and file status calls separately on the new dense BLAKE3
  rebuild. Expect nine payload ranges and six metadata ranges in the
  absence of short reads. No tracing during timings.
* Earlier development runs are exploratory. Use clean Release assemblies
  for the retained comparison. Report the scope of any untested paths.
