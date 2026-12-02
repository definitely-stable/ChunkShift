# REPO-COMP-001 A2.1a — real-pack read pilot accepted

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-015. REAL_READ_PILOT_ONLY. #542 merged 34bef9b2c8d6fa3a8c0783f2b951120f11677275, exact head 9f7469039155f4f4aacf7a4186c75261e662547f, 20 applicable workflows PASS, Verify lab skipped. [Run 46798198959](https://github.com/definitely-stable/ChunkShift/actions/runs/46798198959). [Original audit](https://github.com/definitely-stable/ChunkShift/pull/542#issuecomment-7334062891). Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15564879683 | 732727b138da540e18cb42a9b947a59473ebaa3249b1e86b87724292096be2db |
| Linux ARM64 | 15566047240 | 5850a0dc807577e7d69e009720e357424d00ed565a58fa85d82f17d131690007 |
| Windows x64 | 15565673191 | 9f17a196995a8f224ed2dcafffc7f4fec797eb599c6d85f8237ba82076d0f18d |

Independent original ZIP SHA256/CRC, all 1602 entries and completion digests, 42 plans against accepted physical artifact, exact stored-frame geometry, 672 stdout/sample records, 172032 latency ticks, 84 paired summaries, all 12 actual retained raw/CSCLAB02 control images independently parsed (raw encoding), CRC32C, regenerated synthetic bytes and SHA256 suite keys. All 14 deterministic report digests match across hosts; combined e3f3202775411f5a202c4bdf172ccbadf70089e34f6f3a6f911c75b54a6a780b. Real payloads independently verified on runner then deleted; no off-runner real decode or independent BLAKE3.

Median of 12 real per-pack paired median ratios C1/C0, separately per host/mode (four blocks each):

| Host | Mode | Random p95 | Sequential MiB/s | Qualification wall | Qualification alloc | Random alloc | Process peak |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux x64 | first | 1.617 | 0.784 | 1.330 | 115.549 | 2.449 | 1.089 |
| Linux x64 | warmed | 1.426 | 0.866 | 1.329 | 116.219 | 2.449 | 1.088 |
| Linux ARM64 | first | 1.762 | 0.776 | 1.455 | 115.230 | 2.449 | 1.099 |
| Linux ARM64 | warmed | 1.489 | 0.817 | 1.444 | 115.280 | 2.449 | 1.111 |
| Windows x64 | first | 1.479 | 0.781 | 1.372 | 117.376 | 2.450 | 1.113 |
| Windows x64 | warmed | 1.313 | 0.838 | 1.377 | 117.345 | 2.450 | 1.110 |

62/72 pack-host-mode medians exceed proposed (not ratified) 1.15 p95 screen; warmed sequential <0.9 raw throughput in 32/36. Warmed median of per-pack median allocations approximately 0.39 MiB raw vs 47 MiB C1 qualification; random ~20.45 vs 50.07 MiB. Process peak ratio much smaller than A2.0 construction-inclusive peak. Diagnostic, not inferential acceptance. Both controls select same raw bytes; near-unity allocation ratios. Existing reader source allocates encoded and decoded group arrays per VerifyAll group, then clones decoded slice per Read; raw VerifyAsync pools one window. Decoder context already reused. Prioritize opt-in bounded C1 payload scratch and direct owned output (A2.4a), then re-evaluate confirmatory read measurement. No production adoption.
