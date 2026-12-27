# CORE-VERIFY-003 — independent confirmatory execution

EvidenceId: `CORE-VERIFY-003/EVIDENCE-20261227-002`  
Status: `ADOPT` (independent confirmatory reproduction of [CORE-VERIFY-003-EVIDENCE-20261227-001](CORE-VERIFY-003-EVIDENCE-20261227-001.md); §7 public-API merge gate satisfied)  
Owning issue(s): `#186`, `#152`  
Protocol: [CORE-VERIFY-003-PROTOCOL.md](../../benchmarks/CORE-VERIFY-003-PROTOCOL.md)  
Dataset: [data/CORE-VERIFY-003-20261227-002/](data/CORE-VERIFY-003-20261227-002/)  
Workflow run: `52125845320` (`verify-lab.yml`, `workflow_dispatch` on `main`, run `#1343`, attempt `1`)  
Measured commit: `e5a04d3da360f24dc4eb5ff74942239ff63f9f14`  
Date: 2026-12-27

## Outcome

- **Decision (§6.1, paired block bootstrap, B = 10,000, seed `0xC0FE0B03`):** **`ADOPT`** (R1, R2 and R3 hold on `2` of `3` platforms; R1 fails on `1`).
- **Point-estimate verdict (reported, not gating):** **`ADOPT`** (R1, R2 and R3 hold on `linux-x64` and `win-x64`; R1 fails on `linux-arm64`).
- **Provenance (§3.3):** **`P1`–`P9` all `pass`**.
- **Oracles (O1–O6, D1):** **3 × 1,208 cases and 62 CSM vectors, `0` failures** (`quick = false`).
- **Samples:** **1,875** (`690` linux-arm64 + `690` linux-x64 + `495` win-x64), **`0` invalid**, **`0` pool mismatches**.
- **Independent hardware:** Both x64 hosted runners were `INTEL(R) XEON(R) PLATINUM 8573C` (distinct from the AMD EPYC 9V45 / 9V74 hosts of `EVIDENCE-20261227-001`).

## Provenance and raw CI artifacts (run `52125845320`)

| Artifact | ID | Size (bytes) | SHA-256 |
| --- | ---: | ---: | --- |
| `verify-lab-execute-linux-arm64` | `17987007837` | 49,233 | `5bd02b2ae8921ed1780c814c6dfa4e770f40a5445f357131a86d68beae34f98f` |
| `verify-lab-execute-linux-x64` | `17987811631` | 49,189 | `0bd8aa4d548fcd4db65351bb5be4d95b9cb7a27427e7fe849d83bd047c606674` |
| `verify-lab-execute-win-x64` | `17987060192` | 36,890 | `94ac62bd3768afd9ea05f166bdb57d27851f06282d521a9c0fc30424f25949fc` |
| `verify-lab-decision` | `17987913118` | 67,249 | `adb5c321dc7a8a098416812bcfa73e5b6df9b682fa83a3ec8cfe29187e717a4d` |

## Runs and environment

| Platform | RunId | ExecutionId | Samples | CPU | Storage | SL bytes | Pre-read resident / not / unverified |
| --- | --- | --- | ---: | --- | --- | ---: | --- |
| `linux-arm64` | `CORE-VERIFY-003/RUN-20261227-1343-e5a04d3-linux-arm64` | `333e6e5df784e4a4710d40fe1a483d37` | 690 | ARM impl `0x41` part `0xd49` rev `0` (4 logical) | `sda` ext4 (`161 GiB`) | 6,442,450,944 | `495 / 0 / 0` |
| `linux-x64` | `CORE-VERIFY-003/RUN-20261227-1343-e5a04d3-linux-x64` | `37296a44f0c9abb0bbc77bb187e61088` | 690 | INTEL(R) XEON(R) PLATINUM 8573C (4 logical, 2 physical) | `sda` ext4 (`161 GiB`) | 6,442,450,944 | `495 / 0 / 0` |
| `win-x64` | `CORE-VERIFY-003/RUN-20261227-1343-e5a04d3-win-x64` | `b548322a1aa435d10ad8fed5e278f214` | 495 | INTEL(R) XEON(R) PLATINUM 8573C (4 logical, 2 physical) | Microsoft NVMe Direct Disk v2 NTFS (`236 GiB`) | 6,442,450,944 | `495 / 0 / 0` |

## Rule summary (§6.1)

| Platform | Rule | Comparison | Eligible blocks | Ratio | 95 % interval | Status |
| --- | --- | --- | --- | ---: | --- | --- |
| `linux-arm64` | R1 | S1 warm | 10/10 | 1.5270 | `[1.5109, 1.5342]` | fails |
| `linux-arm64` | R1 | SL warm | 5/5 | 1.4920 | `[1.4826, 1.5137]` | fails |
| `linux-arm64` | R2 | warm | 5/5 \| 10/10 | 1.9455 | `[1.9192, 1.9713]` | **holds** |
| `linux-arm64` | R2 | throttled | 10/10 \| 10/10 | 3.8322 | `[3.8298, 3.8331]` | **holds** |
| `linux-arm64` | R3 | warm | 10/10 | 0.9980 | `[0.9785, 1.0292]` | **holds** |
| `linux-arm64` | R3 | throttled | 10/10 | 1.3549 | `[1.3531, 1.3551]` | **holds** |
| `linux-arm64` | R3′ | warm (default) | 10/10 | 1.0075 | `[0.9666, 1.0183]` | **holds** |
| `linux-x64` | R1 | S1 warm | 10/10 | 2.4278 | `[2.3917, 2.4662]` | **holds** |
| `linux-x64` | R1 | SL warm | 5/5 | 2.5852 | `[2.5709, 2.5943]` | **holds** |
| `linux-x64` | R2 | warm | 5/5 \| 10/10 | 2.1978 | `[2.1524, 2.2323]` | **holds** |
| `linux-x64` | R2 | throttled | 10/10 \| 10/10 | 3.8365 | `[3.8361, 3.8372]` | **holds** |
| `linux-x64` | R3 | warm | 10/10 | 0.9837 | `[0.9588, 1.0043]` | **holds** |
| `linux-x64` | R3 | throttled | 10/10 | 1.3567 | `[1.3554, 1.3580]` | **holds** |
| `linux-x64` | R3′ | warm (default) | 10/10 | 0.9880 | `[0.9591, 1.0279]` | **holds** |
| `win-x64` | R1 | S1 warm | 10/10 | 2.0496 | `[1.9677, 2.1333]` | **holds** |
| `win-x64` | R1 | SL warm | 5/5 | 2.1287 | `[2.1098, 2.1412]` | **holds** |
| `win-x64` | R2 | warm | 5/5 \| 10/10 | 1.3750 | `[1.3409, 1.4486]` | **holds** |
| `win-x64` | R2 | throttled | 10/10 \| 10/10 | 3.8182 | `[3.7986, 3.8331]` | **holds** |
| `win-x64` | R3 | warm | 10/10 | 1.0313 | `[1.0120, 1.0822]` | **holds** |
| `win-x64` | R3 | throttled | 10/10 | 1.3503 | `[1.3464, 1.3539]` | **holds** |
| `win-x64` | R3′ | warm (default) | 10/10 | 1.0187 | `[0.9899, 1.0745]` | **holds** |

## Windows uncached reference and positive controls (§4.1–§4.2)

- Uncached reads (`FILE_FLAG_NO_BUFFERING`): **6/6 succeeded**, `U = 0.522 GiB/s`, residency threshold `max(1.5, 3 × U) = 1.565 GiB/s`.
- Positive controls (`S1`): **6/6 passed** (`5.045`, `4.996`, `4.912`, `4.995`, `4.979`, `4.993` GiB/s against `1.565` GiB/s).
- `SL` warm probes (`6 GiB`): `4.984–5.277 GiB/s` (`9.554–10.114 × U`), **495/495 pre-read samples `resident`**.

## Key headline p50 throughputs (BLAKE3, `spin-0`, warm)

- `linux-x64` `S1`: `V0` `1.032` → `V1` `2.624` → `V2-W4` **`6.465` GiB/s** (`SL` `V2-W4`: **`6.764` GiB/s**)
- `win-x64` `S1`: `V0` `1.048` → `V1` `2.191` → `V2-W2` **`3.922` GiB/s** (`V2-W4`: `3.844`; `SL` `V2-W2`: **`4.272` GiB/s**)
- `linux-arm64` `S1`: `V0` `0.740` → `V1` `1.102` → `V2-W4` **`4.104` GiB/s** (`V2-W8`: `4.176`; `SL` `V2-W4`: **`4.338` GiB/s**)

## Confirmatory gate effect (§7)

- **Reproduces `EVIDENCE-20261227-001`:** **`yes`** (`ADOPT` in both independent executions; `P1–P9` all `pass`; `0` oracle failures).
- **Limitation 4 settled:** `yes` (6/6 uncached reads, 6/6 positive controls, `SL` warm resident, `win-x64` R1 and R2 hold).
- **R2 margin (lower bound ≥ 1.25 in both modes on ≥ 2 platforms where R1–R3 hold):** `met` (`linux-x64` `[2.1524, 2.2323]` / `[3.8361, 3.8372]`, `win-x64` `[1.3409, 1.4486]` / `[3.7986, 3.8331]`).
- **Downstream public-API merge gate (§7):** **satisfied**.
- **Section 4.4 R3′ reading:** R3 warm holds on all three platforms, so the section 4.4 failure statement is not needed.

Full verbatim evaluator output is archived in [decision.md](data/CORE-VERIFY-003-20261227-002/decision.md) and [decision.json](data/CORE-VERIFY-003-20261227-002/decision.json).
