# REPO-COMP-001 A1c.1 — integrated copy-through and fallback witness

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-005. #537 merged d64b98e7cd9b36e2931da241fd6c198bb9611589; original exact head 7b20aff637232a6db204688bd8a46374a6587301. [Run 46723755452](https://github.com/definitely-stable/ChunkShift/actions/runs/46723755452), 15 applicable workflow runs PASS including duplicate PR title, one skipped. [Artifact audit](https://github.com/definitely-stable/ChunkShift/pull/537#issuecomment-7322544074). SYNTHETIC_COPY_THROUGH_ONLY; production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15527776528 | 48a40f575594dc9f948f05d35c9c009a55353886cc9850cb031e39c2ae0efadd |
| Linux ARM64 | 15528935913 | 7cc7273236411ecf8d7209695525fb7ff6f2b28700e675330e4e051e1ebc8cd2 |
| Windows x64 | 15529580409 | bbdbd12ab262c8a402ba43684cd80a7ff0725bf1c81bac2b063011c08b5c65a5 |

90 image hashes, 30 corresponding actual images independently decoded, normalized cross-host equality; 48 fallback rows, 18 actual raw fallback and 18 compressed choices. Incompressible raw 4198212; C1/C2/C3 candidate 4199972/4198884/4198372; selected raw 4198212 all lanes, read counters exactly C0. Compressible raw 4195560; candidates and selected 2184/2184/1584. No equality boundary fixture, no real lifecycle or timing claim. No independent BLAKE3 or negative re-execution. [Protocol](../../benchmarks/REPO-COMP-001-A1C-PROTOCOL.md).
