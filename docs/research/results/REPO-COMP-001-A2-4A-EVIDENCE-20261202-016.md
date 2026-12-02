# REPO-COMP-001 A2.4a — bounded reader pilot accepted

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-016. BOUNDED_READER_PILOT_ONLY. #543 merged c6420ad42fc541d6d67f6a36240567e8974d0717; exact head 2967f5a8e106aded6e4bb0bab924fa3a35db6232, 21 applicable workflows PASS, Verify lab skipped. [Run 46804390736](https://github.com/definitely-stable/ChunkShift/actions/runs/46804390736), [original audit](https://github.com/definitely-stable/ChunkShift/pull/543#issuecomment-7335915763). Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15568821734 | dd0de4fbf0ac074046f45868b9146371ee24da73e947ba5dbdbeab6a8f44dc30 |
| Linux ARM64 | 15568537685 | 6b163da957217d094bbcd6e4561cd6f493b0576365fa422d701cc8a4a08591c7 |
| Windows x64 | 15566764798 | 5f6b22e97f7d45e0df33f173eb374617e7120001f9e93a310f43e051dd36524c |

Independent original ZIP SHA256/CRC, all 3303 entries and completion digests, 42 plans/geometry against accepted A2.1a, 1512 ordered sample receipts, 387072 latency ticks, 84 condition summaries and every matched triplet ratio, exact scratch bounds, all 24 actual retained raw/CSCLAB02 images parsed, CRC32C and synthetic bytes verified using system libzstd for compressed selftest images. SHA256 suite keys independently verified; no independent BLAKE3 or real payload re-decode. Exact combined identity e3f3202775411f5a202c4bdf172ccbadf70089e34f6f3a6f911c75b54a6a780b. Scratch 259900..444145 bytes real packs, 0 raw fallback, selftest 262170 bytes and 102 matched reads/48 reported negatives (not independently re-executed). Both exploratory allocation screens passed; no production timing acceptance.

Medians of 12 real per-pack paired median ratios, separately per host/mode (six blocks each):

| Host | Mode | B1/C1 qualify alloc | B1/C1 random alloc | B1/C1 p95 | B1/C0 p95 | B1/C0 sequential MiB/s | B1/C0 qualify wall | B1/C0 peak |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux x64 | first | .0168 | .4065 | .9037 | 1.4457 | .7569 | 1.4472 | 1.0458 |
| Linux x64 | warmed | .0168 | .4065 | .8881 | 1.3252 | .8642 | 1.4703 | 1.0589 |
| Linux ARM64 | first | .0168 | .4065 | .9050 | 1.4803 | .7868 | 1.4055 | 1.0695 |
| Linux ARM64 | warmed | .0168 | .4065 | .8723 | 1.2436 | .8502 | 1.4095 | 1.0769 |
| Windows x64 | first | .0168 | .4064 | .8965 | 1.2832 | .8251 | 1.2255 | 1.0576 |
| Windows x64 | warmed | .0168 | .4064 | .9051 | 1.1804 | .9344 | 1.2345 | 1.0748 |

Warmed random allocations B1/C0 approximately .996 across hosts, yet p95 remains >1.15 in aggregate per-host medians; qualification alloc ~1.98–1.99x raw. C1/B1 encoded bytes and logical counters unchanged. Need attribution of read/CRC/envelope/decode/hash/output, not further blind allocation changes. RawPackCrc32C remains portable table baseline in accepted source; acceleration separate measured decision. No inference from elapsed shares until A2.4b paired profiling overhead checked. [Protocol](../../benchmarks/REPO-COMP-001-A2-4A-PROTOCOL.md).
