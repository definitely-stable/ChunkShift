# REPO-COMP-001 A2.0 — process-isolated metrology branch evidence

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-013. METROLOGY_ONLY. Historical exact branch head 35e66254afe153caf5f553888b0f033b17162eb8, [run 46733403535](https://github.com/definitely-stable/ChunkShift/actions/runs/46733403535) PASS all 3 lanes. Integrated revision requires fresh applicable exact-head CI. Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15534093434 | 4c072da070de9f48c75f789867e09a0831865e46c0788edea863f5638e65076f |
| Linux ARM64 | 15534344560 | 6af8666bdd616d09e7286f1a7d758894ca5909c9a5de8db3a0f0aa22588ba8d1 |
| Windows x64 | 15534283633 | a486b17a4d75f1ba50dc7867f3d5f4afa4123735ff958ed52e0f71cf0b0d0f10 |

Independent original ZIP SHA256/CRC and completion digests, 192 child samples, 49152 latency ticks, 48 representative image hashes, 24 distinct actual images independently parsed/decompressed, read ledgers and nearest-rank quantiles checked; cross-host physical/read equality. Raw image hashes vary due random PackId. No independent BLAKE3. All 16 deterministic condition digests independently computed from all 192 samples, combined SHA256 b9c45d989c4fa6d71a49480c810274b0f92ee9adf70c7940c874b044df239791. See [original audit](https://github.com/definitely-stable/ChunkShift/issues/138#issuecomment-7324417373).

Mixed synthetic fixture, SHA256 suite: medians of four fresh-process samples per host/lane. p95 is median of per-sample nearest-rank p95, not pooled p95. Sequential wall includes verified reader and explicit byte/output hash oracle. Peak is process lifetime high-water observed at envelope end, not phase or codec workspace peak.

| Host | Lane | Chosen bytes | Random p95 us | Sequential wall ms | Process peak MiB |
| --- | --- | ---: | ---: | ---: | ---: |
| Linux x64 | C0 | 4198824 | 303.50 | 20.6273 | 74.84 |
| Linux x64 | C1 | 2104360 | 297.85 | 14.6371 | 86.59 |
| Linux x64 | C2 | 2102456 | 1036.94 | 15.5241 | 67.51 |
| Linux x64 | C3 | 2101964 | 3175.21 | 15.7175 | 68.64 |
| Linux ARM64 | C0 | 4198824 | 294.50 | 19.4428 | 74.82 |
| Linux ARM64 | C1 | 2104360 | 286.58 | 14.9402 | 108.93 |
| Linux ARM64 | C2 | 2102456 | 777.43 | 11.1045 | 66.93 |
| Linux ARM64 | C3 | 2101964 | 2884.41 | 12.0735 | 66.91 |
| Windows x64 | C0 | 4198824 | 347.75 | 21.8751 | 48.64 |
| Windows x64 | C1 | 2104360 | 306.90 | 15.0491 | 59.15 |
| Windows x64 | C2 | 2102456 | 984.90 | 15.8697 | 49.02 |
| Windows x64 | C3 | 2101964 | 3595.75 | 15.0029 | 49.59 |

C1 synthetic p95 near raw and sequential wall lower, but process peak higher on all three observed hosts, most pronounced on ARM64. This is diagnostic only: includes fixture, raw and candidate build/verification, first-use JIT, allocations and GC; cannot attribute peak to decoder or claim production speed/memory effect. No OS cold-cache, physical disk/network I/O, durability or timing acceptance. Re-measure real chosen-path operation with fresh and warmed modes and explicit workspace budget before adoption. [Protocol](../../benchmarks/REPO-COMP-001-A2-0-PROTOCOL.md).
