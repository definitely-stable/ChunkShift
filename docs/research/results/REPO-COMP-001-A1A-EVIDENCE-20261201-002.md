# REPO-COMP-001 / A1a — serialized fixture qualification

EvidenceId: REPO-COMP-001/EVIDENCE-20261201-002. Refs #138 #144 #146; PR #535 merged a1e82f4d98c0b4337e93cd286ed5bd965268db83. LAB_FORMAT_ONLY; production DEFER. Original exact head a31d19c1eafb29d833d972f24943d4bc5952a135; [run 46676261886](https://github.com/definitely-stable/ChunkShift/actions/runs/46676261886), 8/8 applicable workflows success, one skipped. .NET 10.0.404 / Python 3.14.10 / ZstdSharp.Port 0.8.8. Frozen [protocol](../../benchmarks/REPO-COMP-001-A1A-PROTOCOL.md).

| Runner | ZIP artifact | SHA256 |
| --- | --- | --- |
| Linux x64 | 15501704892 | d7a8c5269e576eb348ca583e5ce9f07f45bb972dae4288b31b5f7f1621ecebde |
| Linux ARM64 | 15502474686 | c67fa396ba6ab62b5efd88700459505fc4207fdc101dac6bca4e1633b34ae09c |
| Windows x64 | 15502444295 | 3d97ce1188fab1bb8461bace2569807472ba351e6ef531673ae1ba030825aa21 |

Independent artifact-only Python/ctypes libzstd parser: ZIP hashes and CRC, exact-head manifests, 24 actual images, 108 group extents/CRC, 168 decoded fixture chunks, SHA256-suite keys, all byte identities between hosts. 126 reported C# rejection labels; no independent execution. BLAKE3 keys not independently recomputed. No exclusions.

| Lane | Actual payload | Actual metadata | Physical bytes |
| --- | ---: | ---: | ---: |
| R0 | 606208 | 484 | 606692 |
| C1 | 458829 | 484 | 459313 |
| C2 | 458857 | 388 | 459245 |
| C3 | 459006 | 340 | 459346 |

Both suites and all hosts identical sizes. Eight per-image SHA256 values (same across hosts):

| Image | SHA256 |
| --- | --- |
| sha256-R0 | b147b40ae09c8f0e8fc570bc6348f3bfcfce54a9a943ca6b035ae6b7e23fdc28 |
| sha256-C1 | 84db7b8c4d67d0a0034fc82aad937e6114353fab63694ad183fd830b13965d4e |
| sha256-C2 | 385b96ec99aba21884987322e81435138461ea78a3a7077f4d255b11c013b725 |
| sha256-C3 | a39263cd358743da8ce33a37291976aae494f64c82d2b358c0f18691d3f5110c |
| blake3-R0 | 287d645bda860cb99c019b9c1cf008b15b59a4ad73bebe432538dc441978aea6 |
| blake3-C1 | ae0822f89a44184f4bd59bfbbfe75d1aff263e70d7976301a968036c071cf7ea |
| blake3-C2 | 21f0f7a55492ef10137193ed612d658dadbe45ae5cbcb7852e70c692d32330c3 |
| blake3-C3 | 11bc493cf251229380767fad68061ae197de74da02969fca831eb98c0361b9aa |

Synthetic qualification only; R0 is not the real raw layout, no equivalent physical index, no timing. A1b implements matched-cost indexed representation and real source replay; no production adoption.
