# REPO-COMP-001 A1d — preliminary matched live-set qualification

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-006. SYNTHETIC_MATCHED_LIVE_SET_ONLY. Historical stacked #538 exact head a4400c6d4083bd8c9453503ec411b590a136ca78, [run 46725177155](https://github.com/definitely-stable/ChunkShift/actions/runs/46725177155); both applicable workflows PASS. Integrated head requires fresh CI. Production DEFER.

| Host | Artifact | ZIP SHA256 | audit.json SHA256 |
| --- | --- | --- | --- |
| Linux x64 | 15529111922 | 754d0cf35c456db1943f51f86472c2f623882565aadc58512860a3cd252c19ab | 444c9afc3f9e1f0ae6666aecee9da25d944d9e3a6c0a658c8f97951694917582 |
| Linux ARM64 | 15530710429 | 0921d2b7d686946df7cac9ca5e3dee644c18161a659efdddee26ab2e03b8cf5e | 444c9afc3f9e1f0ae6666aecee9da25d944d9e3a6c0a658c8f97951694917582 |
| Windows x64 | 15527977463 | 98b37505bb6c2781f331fc5653c02fb203a40695d1751c3f0143e44ae8fa4237 | e15da98581bfc394bb89eea9caafd9e352f73c564394c609ac1ae1af8f89122a |

All result.json SHA256 ddcc067240f57fb821fb7c07a29f7f21001126c6b56ffcbb26e915274ffbbeff. Independent artifact-only parser with system libzstd verified ZIP hashes/CRC, all 243 ZIP entries, manifest result/audit digests, 234 image hashes and 216 rows, exact normalized cross-host identity. Independently parsed/decoded all 78 corresponding images on Linux x64 artifact, reconstructed fixture and each live set, exact retained order and byte-identical copied groups, every numerical ledger field. BLAKE3 identities not independently recomputed.

| Schedule | Lane | R bytes | H bytes | K bytes | H rewrite input | K dead raw bytes |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| all | C1 | 1050520 | 1050520 | 1050520 | 0 | 0 |
| all | C2 | 1050192 | 1050192 | 1050192 | 0 | 0 |
| all | C3 | 1049946 | 1049946 | 1049946 | 0 | 0 |
| clustered-half | C1 | 1144 | 1144 | 1144 | 0 | 0 |
| clustered-half | C2 | 944 | 944 | 944 | 0 | 0 |
| clustered-half | C3 | 794 | 794 | 794 | 0 | 0 |
| alternating-half | C1 | 525344 | 525344 | 525344 | 0 | 0 |
| alternating-half | C2 | 525180 | 525344 | 1050192 | 1048576 | 1048576 |
| alternating-half | C3 | 525216 | 525098 | 1049946 | 1048576 | 1048576 |
| sparse-quarter | C1 | 262756 | 262756 | 262756 | 0 | 0 |
| sparse-quarter | C2 | 262674 | 262756 | 525180 | 524288 | 524288 |
| sparse-quarter | C3 | 262696 | 262674 | 1049946 | 524288 | 1572864 |

No measured time, production retention authority or real reachability. Temporary H image extent inferred independently from destination groups; full qualification/read/write traffic not included in counters. [Protocol](../../benchmarks/REPO-COMP-001-A1D-PROTOCOL.md).
