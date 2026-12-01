# REPO-COMP-001 A1e.0 — stacked real version-stream reachability

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-008. VERSION_STREAM_REACHABILITY_ONLY, historical stacked #539 exact head 666eab202ba29a7814a85673fc30e08d8cc516b2, [run 46727762191](https://github.com/definitely-stable/ChunkShift/actions/runs/46727762191) both applicable workflows PASS. Integrated head requires fresh CI. Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15532828437 | 7430d5e281836127f144e617d4a8d34a3a6a1f78d150f042081ebe30334c9dfb |
| Linux ARM64 | 15532222591 | 8e2df2a94dd097646b4383c1e8337dcbb0726dae733abb0b75b969553b78c7f8 |
| Windows x64 | 15531742113 | c2f2c64766c63641924a5452a033cb7a5dd38e9f35401ca6965eb10da23867d6 |

Independent original ZIP SHA256/CRC, all completion file digests, 24 traces, 12 summaries, 36 group geometries and 20826 occurrence records; exact normalized cross-host equality. Source slice verification was performed on runners, not reacquired off runner. Reachability.json SHA256 linux both e852f339f71799d112abc571cacdf4baebbce625f182228a2a8a0968212470d7; Windows d956371ea5664a37c21faf0cb1fff1b77181742d0d656695c78deac83b54efb8 (same normalized data).

| Family | Old unique chunks | Shared | Removed | Added | Old unique bytes | Shared bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| win-versioned | 866 | 144 | 722 | 707 | 71798272 | 10518357 |
| linux-versioned | 873 | 131 | 742 | 721 | 72124259 | 10335264 |

| Family | Lane | Full | Mixed | Dead | H rewrite input | H decode raw | K dead raw |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| win | C1 | 144 | 0 | 722 | 0 | 0 | 0 |
| win | C2 | 33 | 40 | 263 | 3493151 | 8726920 | 5233769 |
| win | C3 | 2 | 29 | 42 | 8595269 | 28248576 | 19653307 |
| linux | C1 | 131 | 0 | 742 | 0 | 0 | 0 |
| linux | C2 | 35 | 37 | 267 | 3442882 | 8159773 | 4716891 |
| linux | C3 | 1 | 28 | 45 | 9306761 | 28069712 | 18762951 |

Both suites same numeric geometry. Not file-level manifest reachability, actual physical repack, independent holdout, timing or production authority. [Protocol](../../benchmarks/REPO-COMP-001-A1E0-PROTOCOL.md); [PR audit](https://github.com/definitely-stable/ChunkShift/pull/539#issuecomment-7323639105).
