# REPO-COMP-001 A0 — original calibration evidence and isolation correction

EvidenceId: REPO-COMP-001/EVIDENCE-20261201-001. Refs #138 #144 #146; PR #534. **EVIDENCE_READY (historical calibration only); production DEFER.** Original exact head `6263ca294578f5a4343c2949a0538f6228cef179`, GitHub-hosted [run 46665891051](https://github.com/definitely-stable/ChunkShift/actions/runs/46665891051), .NET 10 JIT / ZstdSharp.Port 0.8.8 level 3. No new timing or format decision. [Frozen original protocol](https://github.com/definitely-stable/ChunkShift/blob/6263ca294578f5a4343c2949a0538f6228cef179/docs/benchmarks/REPO-COMP-001-A0-PROTOCOL.md).

## Original artifacts independently audited

| Runner | Artifact ID | ZIP SHA256 | samples.jsonl SHA256 |
| --- | --- | --- | --- |
| ubuntu-24.04 | 15498030223 | 67ff89888cc47e91126f78425c6f4dfd192f409b28e72e1eeb6aa7bde54dd744 | 6d7221e6c68d42dadc8481234de2f6fb0b5b919f8c8043dea64b5ae47e03a299 |
| ubuntu-24.04-arm | 15497870349 | 170a30bcf43616e7930dc7a6ba05d8f6ff3c4cbafb76060df8d9f866958202c6 | 185dec2f521c86c54b6e97d73ef963f24a7ef19fa68cd3668ba60bf5ae85e620 |
| windows-2025 | 15497745739 | 845dd00993514a9d7ce2042a0d25ae762532617134b68cfd6fa370f2e9560496 | f4baa93174a8cc1f1145a71839d2f1e24d8061946b78ffc9082f17a7e610939d |

RunIds: REPO-COMP-001/RUN-20261201-466658910511-6263ca294578-{ubuntu-24.04,ubuntu-24.04-arm,windows-2025}. Three original ZIP SHA256 matched Actions metadata; ZIP CRC passed for all 60 members. Independent Python audit (no candidate execution) checked strict JSON, exact-head manifest, completion seals, source corpus identities against committed source lock, lock/generator fingerprints, consistent replay metadata, all 24 raw stdout transcripts against 96 sample rows and 24 empty stderr files. Recomputed 40,092 group extents/flags/size and modeled metadata ledgers; complete lane coverage, same normalized 32 result rows (including group geometry) across three platforms, both suites numerically identical by family. No exclusions. Original binary sources or candidate payload spools were not archived, so this is ledger audit, not independent re-decoding. Read metrics are producer-reported aggregate counters; no occurrence-level read trace, timing or physical serialized candidate index. Run provenance fingerprints agree across hosts (normalize Windows path separators); not a proof of all runtime dependencies.

## Compact results (bytes, same both suites/all hosts)

| Family | Raw pack C0 | C1 actual payload | C1 modeled total | C2 actual payload | C2 modeled total | C3 actual payload | C3 modeled total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| win-versioned | 133282935 | 62962990 | 63108286 | 61047259 | 61169875 | 59234413 | 59345245 |
| linux-versioned | 133768774 | 61811010 | 61958330 | 60080019 | 60204227 | 58734587 | 58846915 |
| compressed | 64584603 | 64396311 | 64469327 | 64408024 | 64469448 | 64295543 | 64351159 |
| adverse-repeat | 46499996 | 21574908 | 21626856 | 20976159 | 21019803 | 20577374 | 20617010 |

| Family | C1/C2/C3 modeled saving % | C1/C2/C3 cold decoded bytes / logical bytes | C1/C2/C3 sequential decoded bytes / logical bytes | C1/C2/C3 groups | C1/C2/C3 raw groups |
| --- | --- | --- | --- | --- | --- |
| win-versioned | 52.651 / 54.105 / 55.474 | 1 / 2.608 / 11.789 | 1 / 1.077 / 1.449 | 1572 / 627 / 136 | 0 / 0 / 0 |
| linux-versioned | 53.683 / 54.994 / 56.008 | 1 / 2.616 / 11.921 | 1 / 1.069 / 1.473 | 1594 / 631 / 136 | 0 / 0 / 0 |
| compressed | 0.178 / 0.178 / 0.361 | 1 / 2.644 / 12.160 | 1 / 1.010 / 1.092 | 790 / 307 / 65 | 762 / 292 / 51 |
| adverse-repeat | 53.491 / 54.796 / 55.662 | 1 / 2.698 / 12.109 | 1 / 1.034 / 1.203 | 561 / 215 / 48 | 0 / 0 / 0 |

All restore digests matched source as reported by hosted experiment. C1 is the initial A1 reference; C2 remains a challenger, C3 a sequential-access control. Model charges 168/pack + 68/unique chunk + 24/group, not a wire contract or guaranteed upper bound. Raw fallback selected on payload only: actual metadata can erase small savings. Archive result is effectively near zero, not evidence for blanket compression. No p50/p95/CPU/RSS measured; cannot infer throughput or latency; no new holdout. Production DEFER.

## A0.1 regression and required rerun

Original ingest lab smoke [46665890990](https://github.com/definitely-stable/ChunkShift/actions/runs/46665890990) failed on Linux and Windows: historical qualified Program.cs fingerprint changed (Linux 12 errors of 42 tests). The guard is correct. Restore old ingest project and Program.cs exact blobs from main, move compression code/tests/driver into separate tools project; explicit internal friend grant for separate assembly, no runtime behavior changes. Do not edit historical locks, source artifacts or loosen guards. Add explicit historical ingest test to the new workflow; replay the same corpus and lanes in isolated project. Historical calibration remains bound to original exact head; new exact-head CI and audit are mandatory before PR acceptance. Next A1 only after isolation gate: actual serialized lab metadata, independent parser, bounded corruption matrix, exact physical overhead and copy-through accounting.
