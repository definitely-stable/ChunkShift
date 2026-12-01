# REPO-COMP-001 A1e.1b — actual physical lifecycle branch evidence

EvidenceId: REPO-COMP-001/EVIDENCE-20261202-011. PHYSICAL_LIFECYCLE_ONLY, corrected historical branch head aa6a752d051cd92ee53dca5594c949100b3a7b36, [run 46731994812](https://github.com/definitely-stable/ChunkShift/actions/runs/46731994812) PASS all 3 lanes. Earlier run 46731154266 failed compilation CA1859; no measurements, retained as negative execution. This is branch evidence, not acceptance of integrated PR. Production DEFER.

| Host | Artifact | ZIP SHA256 |
| --- | --- | --- |
| Linux x64 | 15535266579 | 75c0d84ba78cd4376407b9cd144b8bccc6a0761705091de1ce23fff114920fc2 |
| Linux ARM64 | 15534668963 | 9455f87e4fbcb94908bd19bfb2d3a2bf8770eb94bc0bec3c098aca4d47b41d30 |
| Windows x64 | 15533577686 | 122ade60edd384e20a6e0070365299737023c05a1ff0209f7c37ab027d6faff2 |

Independent original ZIP SHA256/CRC, all completion file digests, 576 physical rows, 48 plans, 1038 reported actual image hashes (346/host), trace and plan membership, raw ledger, exact fallback and H/K liveness/movement geometry independently verified. Exact normalized cross-host equality including compressed image hashes, excluding randomized raw image hashes. Real payloads independently decoded on runners before deletion; no off-runner real decode, no independent BLAKE3. [Issue audit](https://github.com/definitely-stable/ChunkShift/issues/138#issuecomment-7324417373).

Actual chosen physical bytes summed over three old packs per family and suite; both suites and all hosts same numerical values:

| Family | Lane | R bytes | H bytes | K bytes | H rewrite input | H encoded copied | K dead raw bytes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| win | C0 | 10528653 | 10528653 | 10528653 | 0 | 0 | 0 |
| win | C1 | 4528428 | 4528428 | 4528428 | 0 | 4513524 | 0 |
| win | C2 | 4351339 | 4360645 | 6500529 | 3493151 | 2868518 | 5233769 |
| win | C3 | 4196779 | 4212896 | 12732351 | 8595269 | 788017 | 19653307 |
| linux | C0 | 10344676 | 10344676 | 10344676 | 0 | 0 | 0 |
| linux | C1 | 4189463 | 4189463 | 4189463 | 0 | 4175859 | 0 |
| linux | C2 | 4007805 | 4015464 | 6049318 | 3442882 | 2605315 | 4716891 |
| linux | C3 | 3854863 | 3911151 | 12206751 | 9306761 | 373145 | 18762951 |

Raw comparator actual sizes for exact policies are C0; K comparator includes retained dead bytes. C1 H movement rewrites zero; qualification and final verification still decode. Incompressible-half forced actual raw source and destination fallback; compressible-empty all-dead control no output. No speed, end-to-end traffic, authority, durability, GC deletion permission or format adoption claim. C1 primary candidate for A2; C2/C3 research comparators; RFC-0004 per-chunk independence remains normative. [Protocol](../../benchmarks/REPO-COMP-001-A1E1B-PROTOCOL.md). Integrated replay lock `891216a57d68b7d19b751c139f8f892c5519d65c869425db94bd16c51b868824` freezes canonical per-report digests in tools/repository-compression-lab/a1e1b-physical-lock.json; fresh exact-head CI and original audit required.
