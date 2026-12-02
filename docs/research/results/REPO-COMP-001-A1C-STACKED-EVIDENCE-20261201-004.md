# REPO-COMP-001 A1c — preliminary stacked copy-through evidence

EvidenceId: REPO-COMP-001/EVIDENCE-20261201-004. SYNTHETIC_COPY_THROUGH_ONLY, historical stacked head 0b0428c59c410c641066d9b8620d9a1a100f704c, #537, [run 46711608094](https://github.com/definitely-stable/ChunkShift/actions/runs/46711608094), two applicable workflows PASS. This is NOT acceptance of the integrated PR; new exact-head CI is required. [Original protocol](https://github.com/definitely-stable/ChunkShift/blob/0b0428c59c410c641066d9b8620d9a1a100f704c/docs/benchmarks/REPO-COMP-001-A1C-PROTOCOL.md).

| Host | Artifact | ZIP SHA256 | audit.json SHA256 |
| --- | --- | --- | --- |
| Linux x64 | 15521232121 | 01c0645199842f3b2866a45bef880523eaed3152d06f8fabd753f8557cd657a7 | ada6b3a716598643efe235a6b709800cc97ea3a398fe2cb0916ad29803a979ca |
| Linux ARM64 | 15522392268 | 69f5e6a77088ad928a9a9bd6ae946c4c0a591864660a9ae21ebc11779b48bb84 | ada6b3a716598643efe235a6b709800cc97ea3a398fe2cb0916ad29803a979ca |
| Windows x64 | 15522242153 | c9f966a031059049c51836e4a7cefa86ab1bc47e277dfdaf2e1600b1ce90658b | bc558627fb7931989a5e6954ff7ccc38ce27ad9e8d95cadef5f334906dc520cc |

Result.json SHA256 identical on all hosts: 9e7e7972184329e4720d38c39e7e2d58ac3066984c5c395116bc7f1aabcbdee3. Independent artifact-only parser using system libzstd, CRC32C and SHA256 verified all 63 ZIP entries, 54 actual images, 54 moved groups byte-for-byte, regenerated synthetic source and selected destination bytes, exact geometry/keys (SHA256 suite), all 18 result rows and cross-host image identity. 162 C# and 108 Python negative reports; coverage counts checked, not independently rerun. BLAKE3 keys not independently recomputed.

| Lane | Chunks | Raw bytes | Moved payload | Metadata | Physical | Output writes | Seal reread |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| C1 | 3 | 393216 | 131116 | 468 | 131584 | 131648 | 131552 |
| C2 | 6 | 786432 | 262196 | 672 | 262868 | 262932 | 262836 |
| C3 | 16 | 2097152 | 524372 | 1352 | 525724 | 525788 | 525692 |

Both suites and hosts same numeric results. Different retained content across lanes, not a matched performance comparison. Qualification and destination verification still decode. Production DEFER. No partial-group rewrite, GC authority or durability.
