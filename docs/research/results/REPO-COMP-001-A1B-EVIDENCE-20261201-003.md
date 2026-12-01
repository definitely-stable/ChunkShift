# REPO-COMP-001 A1b — actual indexed replay

EvidenceId: REPO-COMP-001/EVIDENCE-20261201-003. PHYSICAL_LOOKUP_ONLY; production DEFER. #536 merged 0f7363957421ab8f090852aaa6990ed55d4ed779; exact head 7c61261efdc1f79c1fea24747fc077c573c07408. [Run 46710339812](https://github.com/definitely-stable/ChunkShift/actions/runs/46710339812), 13/13 applicable workflows PASS, one skipped. See [audit](https://github.com/definitely-stable/ChunkShift/pull/536#issuecomment-7320578973) and [protocol](../../benchmarks/REPO-COMP-001-A1B-PROTOCOL.md).

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15522361725 | 427582fa2ff780719a34f6b55abab38b28703a89f1340fe790a318e0ed56ad83 |
| Linux ARM64 | 15522916548 | b95e8a58e131168ccdc6c199f12f829b97f2774bf4608a9e1e6e6ca4eea61d79 |
| Windows x64 | 15523685808 | 1f1ef62e20d9d31cd6ee61e0e1f88c54fe147fdcdd3cdd3a1e9917aac136a3a4 |

96 rows, 288 pack records, 72 independent source-restore reports, 216 actual real candidate images reported on runners, normalized cross-host equality; six retained synthetic images independently decoded. 108 C# negative labels reported. Real payloads not retained; no independent off-runner real decode. No independent BLAKE3 recomputation.

| Family | Actual C0 | Actual C1 | Actual C2 | Actual C3 |
| --- | ---: | ---: | ---: | ---: |
| win-versioned | 133282935 | 63120862 | 61174891 | 59346333 |
| linux-versioned | 133768774 | 61971082 | 60209275 | 58848003 |
| compressed | 64584603 | 64475647 | 64471904 | 64351679 |
| adverse-repeat | 46499996 | 21631344 | 21021523 | 20617394 |

All candidates smaller than their original raw packs. Whole-pack fallback branch not exercised by these corpora. Cold decoded-byte amplification C1 1x, C2 2.583/2.505/2.754/2.643x, C3 12.166/11.204/12.720/11.463x in table order. Not time or end-to-end traffic. A1c.1 adds forced raw fallback and positive control. No production trust or Pack v1 decision.
