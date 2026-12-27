# CORE-VERIFY-003 — single-execution, fail-closed provenance decision run

EvidenceId: `CORE-VERIFY-003/EVIDENCE-20261227-001`  
Status: `ADOPT` (`CORE-VERIFY-002` becomes `SUPERSEDED`; Plan Step 4 of `#186` opens; no public API is added by this record)  
Owning issue(s): `#186`, `#152`  
Protocol: [CORE-VERIFY-003-PROTOCOL.md](../../benchmarks/CORE-VERIFY-003-PROTOCOL.md)  
Dataset: [data/CORE-VERIFY-003-20261227/](data/CORE-VERIFY-003-20261227/)  
Workflow run: `52093086114` (`verify-lab.yml`, `workflow_dispatch` on `main`, attempt `1`)  
Measured commit: `fb40269649212edc30bcbf7e2a59a36213110c3d`  
Date: 2026-12-27

## Outcome

- **Decision (§6.1, paired block bootstrap, B = 10,000, seed `0xC0FE0B03`):** **`ADOPT`** (R1, R2 and R3 hold on `2` of `3` platforms; R1 fails on `0`).
- **Point-estimate verdict (reported, not gating):** **`ADOPT`** (R1, R2 and R3 hold on `linux-x64` and `win-x64`; R1 fails on `linux-arm64`).
- **Provenance (§3.3):** **`P1`–`P9` all `pass`**.
- **Oracles (O1–O6, D1):** **3 × 1,208 cases and 62 CSM vectors, `0` failures** (`quick = false`).
- **Samples:** **1,875** (`690` linux-arm64 + `690` linux-x64 + `495` win-x64), **`0` invalid**, **`0` pool mismatches**.

## Provenance and raw CI artifacts (run `52093086114`)

| Artifact | ID | Size (bytes) | SHA-256 |
| --- | ---: | ---: | --- |
| `verify-lab-execute-linux-arm64` | `17974336260` | 49,487 | `5c40f8e3a94851c256b97c9298fd8ddbd86175fdfdb0e42cfcd9a2f1e039bfa5` |
| `verify-lab-execute-linux-x64` | `17973708457` | 49,264 | `5b85a894702c6c130fb396ffbec6b04a2182b489c05dd6950b2f405b4eb77621` |
| `verify-lab-execute-win-x64` | `17973285734` | 36,979 | `212956fdf47faa88ad37ec26fb1644f8c8f80ba5388f7c84515b6612f00c0920` |
| `verify-lab-decision` | `17974033334` | 67,716 | `a8accf988cc87fc6d1d20a79c9485b2f7bd955bbc8b22aa63fac3546d356940e` |

## Runs and environment

| Platform | RunId | ExecutionId | Samples | CPU | Storage | SL bytes | Pre-read resident / not / unverified |
| --- | --- | --- | ---: | --- | --- | ---: | --- |
| `linux-arm64` | `CORE-VERIFY-003/RUN-20261227-1332-fb40269-linux-arm64` | `92fbe3cc940dfe598d1925ca9130075f` | 690 | ARM impl `0x41` part `0xd49` rev `0` (4 logical) | `sda` ext4 (`161 GiB`) | 6,442,450,944 | `495 / 0 / 0` |
| `linux-x64` | `CORE-VERIFY-003/RUN-20261227-1332-fb40269-linux-x64` | `8e918bdc15f6d1bfc4393af10fbbcadd` | 690 | AMD EPYC 9V45 96-Core (4 logical, 2 physical) | `nvme0n1` ext4 (`161 GiB`) | 6,442,450,944 | `495 / 0 / 0` |
| `win-x64` | `CORE-VERIFY-003/RUN-20261227-1332-fb40269-win-x64` | `ac764a86a8f9748fa4bccaea0388d4e6` | 495 | AMD EPYC 9V74 80-Core (4 logical, 2 physical) | Microsoft NVMe Direct Disk v2 NTFS (`236 GiB`) | 6,442,450,944 | `495 / 0 / 0` |

## Rule summary (§6.1)

| Platform | Rule | Comparison | Eligible blocks | Ratio | 95 % interval | Status |
| --- | --- | --- | --- | ---: | --- | --- |
| `linux-arm64` | R1 | S1 warm | 10/10 | 1.6049 | `[1.5963, 1.6245]` | indeterminate |
| `linux-arm64` | R1 | SL warm | 5/5 | 1.5868 | `[1.5825, 1.6194]` | indeterminate |
| `linux-arm64` | R2 | warm | 5/5 \| 10/10 | 1.9186 | `[1.8517, 1.9695]` | **holds** |
| `linux-arm64` | R2 | throttled | 10/10 \| 10/10 | 3.8310 | `[3.8304, 3.8339]` | **holds** |
| `linux-arm64` | R3 | warm | 10/10 | 0.9921 | `[0.9647, 1.0164]` | **holds** |
| `linux-arm64` | R3 | throttled | 10/10 | 1.3552 | `[1.3531, 1.3561]` | **holds** |
| `linux-arm64` | R3′ | warm (default) | 10/10 | 0.9793 | `[0.9265, 1.0270]` | indeterminate |
| `linux-x64` | R1 | S1 warm | 10/10 | 2.2996 | `[2.2675, 2.3984]` | **holds** |
| `linux-x64` | R1 | SL warm | 5/5 | 2.4090 | `[2.3840, 2.5291]` | **holds** |
| `linux-x64` | R2 | warm | 5/5 \| 10/10 | 2.3598 | `[2.2841, 2.4021]` | **holds** |
| `linux-x64` | R2 | throttled | 10/10 \| 10/10 | 3.8412 | `[3.8390, 3.8424]` | **holds** |
| `linux-x64` | R3 | warm | 10/10 | 0.9900 | `[0.9613, 1.0537]` | **holds** |
| `linux-x64` | R3 | throttled | 10/10 | 1.3567 | `[1.3559, 1.3578]` | **holds** |
| `linux-x64` | R3′ | warm (default) | 10/10 | 1.0183 | `[0.9477, 1.0331]` | indeterminate |
| `win-x64` | R1 | S1 warm | 10/10 | 2.4628 | `[2.4074, 2.6296]` | **holds** |
| `win-x64` | R1 | SL warm | 5/5 | 2.5000 | `[2.3949, 2.5306]` | **holds** |
| `win-x64` | R2 | warm | 5/5 \| 10/10 | 1.9019 | `[1.8682, 1.9747]` | **holds** |
| `win-x64` | R2 | throttled | 10/10 \| 10/10 | 3.8202 | `[3.8048, 3.8361]` | **holds** |
| `win-x64` | R3 | warm | 10/10 | 0.9951 | `[0.9751, 1.0408]` | **holds** |
| `win-x64` | R3 | throttled | 10/10 | 1.3548 | `[1.3538, 1.3558]` | **holds** |
| `win-x64` | R3′ | warm (default) | 10/10 | 1.0212 | `[0.9871, 1.0670]` | **holds** |

## Windows uncached reference and positive controls (§4.1–§4.2)

- Uncached reads (`FILE_FLAG_NO_BUFFERING`): **6/6 succeeded**, `U = 0.521 GiB/s`, residency threshold `max(1.5, 3 × U) = 1.563 GiB/s`.
- Positive controls (`S1`): **6/6 passed** (`9.351`, `9.399`, `9.125`, `9.019`, `8.915`, `8.895` GiB/s against `1.563` GiB/s).
- `SL` warm probes (`6 GiB`): `9.064–9.695 GiB/s` (`17.393–18.603 × U`), **495/495 pre-read samples `resident`**.

## Key headline p50 throughputs (BLAKE3, `spin-0`, warm)

- `linux-x64` `S1`: `V0` `1.803` → `V1` `3.810` → `V2-W4` **`9.930` GiB/s** (`SL` `V2-W4`: **`10.630` GiB/s**)
- `win-x64` `S1`: `V0` `0.993` → `V1` `2.450` → `V2-W4` **`5.723` GiB/s** (`SL` `V2-W4`: **`6.324` GiB/s**)
- `linux-arm64` `S1`: `V0` `0.646` → `V1` `0.977` → `V2-W4` **`3.704` GiB/s** (`SL` `V2-W4`: **`3.874` GiB/s**)

## Effect (§7)

- **Limitation 4 settled:** `yes` (6/6 uncached reads, 6/6 positive controls, `SL` warm resident, `win-x64` R1 and R2 hold).
- **R2 margin (lower bound ≥ 1.25 in both modes on ≥ 2 platforms where R1–R3 hold):** `met` (`linux-x64`, `win-x64`).
- **Plan step 4 of `#186` opens:** `yes`.
- **`CORE-VERIFY-002`:** `SUPERSEDED` by this record.
- **Downstream merge gate (§7):** No public-API pull request of `#186` merges until an independent confirmatory execution (a new workflow run of this frozen protocol with new RunIds and its own record) reproduces `ADOPT` with limitation 4 settled and the R2 margin met.
- **Section 4.4 R3′ reading:** R3 warm holds on all three platforms, so the section 4.4 failure statement is not needed.

Full verbatim evaluator output is archived in [decision.md](data/CORE-VERIFY-003-20261227/decision.md) and [decision.json](data/CORE-VERIFY-003-20261227/decision.json).
