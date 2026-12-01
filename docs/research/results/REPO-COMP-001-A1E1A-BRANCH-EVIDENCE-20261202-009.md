# REPO-COMP-001 A1e.1a — bounded assembler preliminary branch qualification

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-009. BOUNDED_ASSEMBLER_ONLY, branch head 9dedd1c00978c74373e9feab31e49ce78fd42325, [run 46729132451](https://github.com/definitely-stable/ChunkShift/actions/runs/46729132451) PASS all 3 platforms. Historical branch evidence only, not merged or accepted integrated head. Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15531817321 | 1d5a6e276dae51dbfbe0236dc7b6dbc90dfb24dd874909b95c0be2400a0c96a4 |
| Linux ARM64 | 15530379267 | 24e23fb12220700ab47a5c25288616d845e58208355c370f563902b00e5c43fa |
| Windows x64 | 15533720056 | 4184911d08ce3be6364753e16a13f140d9d79535a2f14b9d4dae93ad6c9def1d |

Original ZIP SHA256/CRC, manifests, 90 image hashes, 30 corresponding actual images independently decoded via system libzstd, 108 rows, 36 no-image results, 72 reported C# negative labels (not independently re-executed), exact normalized cross-host equality. Result.json all hosts 81249cad788896c82f7b354c5e9adf9098548c8de0f9da22c1f47c1d5cc88630. Linux audit.json 93b04c90abda1c7492054450d903d90a5361e6cbb9abff62f52fbe036ef940d7; Windows 9f0bea64046b1b4554da771c0843391c0c9ef0962b2268cd3143887ac25a9af3.

Alternating half H: C1 48 copied, 0 rewritten, 398640 physical bytes; C2 0 copied, 6 rewritten, 396972; C3 0 copied, 2 rewritten, 396826. C2/C3 rewrite input 786432 each, all H dead raw zero and temporary images zero. All-live C1 96 copied groups. No independent BLAKE3, real physical replay or timing claim. [Historical protocol](https://github.com/definitely-stable/ChunkShift/blob/9dedd1c00978c74373e9feab31e49ce78fd42325/docs/benchmarks/REPO-COMP-001-A1E1A-PROTOCOL.md).
