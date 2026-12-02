# REPO-COMP-001 A2.0 — integrated metrology qualification

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-014. METROLOGY_ONLY. #541 merged 862d5378cb16a36602403fc7ad9ca78b29d0c146; exact head c6280801e51d71270e3fc99935d0ab381e1d211e. [Run 46740365652](https://github.com/definitely-stable/ChunkShift/actions/runs/46740365652), 19 applicable workflow runs PASS, Verify lab skipped. Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15537491772 | 278acb34b4ea09b312413d1f0f5aa570b0c8a84ec98f58d5bac67d06dc57dca7 |
| Linux ARM64 | 15539056419 | 989c9df27d90b009c7f8e1aab04f667df0900eb4966590b9ebc865d662b4d5b1 |
| Windows x64 | 15537416905 | 8769e224b977605254ecca16768de5af7aabb7e9eac35f1c1351368b17ad36f4 |

Independent original ZIP SHA256/CRC, all 447 archive entries and completion digests, 192 stdout/sample identities, 49152 latency ticks, 48 representative image hashes and 24 distinct actual raw/compressed images independently parsed/decompressed via system libzstd, fixture bytes, read ledgers, nearest-rank quantiles, envelope arithmetic and ordered launch matrix verified. All 16 condition digests independently recalculated; exact b9c45d989c4fa6d71a49480c810274b0f92ee9adf70c7940c874b044df239791. No independent BLAKE3. [Original audit](https://github.com/definitely-stable/ChunkShift/pull/541#issuecomment-7333026761).

Mixed SHA256, medians of four fresh processes per condition, diagnostic only:

| Host | Lane | Random p95 us | Sequential wall ms | Process peak MiB |
| --- | --- | ---: | ---: | ---: |
| Linux x64 | C0 | 262.548 | 16.452 | 67.830 |
| Linux x64 | C1 | 259.979 | 11.274 | 78.686 |
| Linux x64 | C2 | 815.649 | 11.022 | 67.434 |
| Linux x64 | C3 | 2901.509 | 11.325 | 68.260 |
| Linux ARM64 | C0 | 297.400 | 19.220 | 74.828 |
| Linux ARM64 | C1 | 293.788 | 15.057 | 109.076 |
| Linux ARM64 | C2 | 757.070 | 11.543 | 67.506 |
| Linux ARM64 | C3 | 2870.212 | 13.579 | 68.404 |
| Windows x64 | C0 | 261.150 | 14.387 | 48.725 |
| Windows x64 | C1 | 190.200 | 10.022 | 59.330 |
| Windows x64 | C2 | 643.850 | 10.214 | 48.990 |
| Windows x64 | C3 | 2403.550 | 10.066 | 49.584 |

C1 higher process lifetime peak reproduced on all hosts; construction/qualification/JIT/GC included, no codec attribution. Near-raw C1 p95 and C2/C3 amplification reproduced, no timing acceptance or production claim. Next isolate prebuilt selected real reads in A2.1a pilot. [Protocol](../../benchmarks/REPO-COMP-001-A2-0-PROTOCOL.md).
