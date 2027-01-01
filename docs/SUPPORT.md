# Support and validation matrix

Status: Active engineering validation matrix  
Last reviewed: 2026-12-31

This is the validation matrix of the engineering repository. The support policy for the published `ChunkShift` package is maintained in the publication repository ([MrFr3di/ChunkShift](https://github.com/MrFr3di/ChunkShift/blob/main/docs/SUPPORT.md)); changes validated here must not promise more than it does.

This document distinguishes **package target compatibility**, **continuously tested environments**, and **architecture validation targets**.

## Runtime/package targets

| Surface | Status | Notes |
| --- | --- | --- |
| .NET 8 (`net8.0`) | compatibility target | Core package and tests target this TFM; Microsoft support ended 2026-11-10 |
| .NET 10 (`net10.0`) | recommended / LTS target | LTS runtime baseline; Core, Patching (`ZstdSharp.Port`), Repository, CLI and tests target this TFM |
| .NET 11 (`net11.0`) | STS target | Current STS target; Core, Patching (inbox `System.IO.Compression` Zstandard), Repository, CLI and tests target this TFM |
| Windows x64 | CI-tested | normal PR lane |
| Linux x64 | CI-tested | normal PR lane |
| Linux ARM64 | scheduled validation | deterministic/AOT evidence lane |
| Windows ARM64 | architecture target | add continuous validation when product usage warrants it |
| macOS | best effort | no compatibility promise until CI evidence exists |

Compatibility with a TFM is not the same as vendor support for the runtime. Microsoft ended .NET 8 support on **2026-11-10**, .NET 10 LTS support continues through 2028, and .NET 11 is an STS release. Runtime lifecycle source: https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core

### .NET 11 (`net11.0`) notes

- **Patch creation on Linux** can use more native memory on .NET 11. The .NET 10 limits of 64 MiB above idle for sequential creation and 96 MiB for two workers do not carry over to .NET 11. See [D17](architecture/PATCHING-DECISIONS.md#d17-payl-block-size) before setting a container memory limit.
- **Inbox Zstandard (`ChunkShift.Patching`)**: On `net11.0`, `ChunkShift.Patching` uses the inbox `System.IO.Compression` Zstandard codec (`ZstandardEncoder` / `ZstandardDecoder`) and drops the `ZstdSharp.Port` dependency (`net10.0` retains `ZstdSharp.Port`). The BCL Zstandard types carry `[UnsupportedOSPlatform("browser")]` and `[UnsupportedOSPlatform("wasi")]`, so `ChunkShift.Patching` on `net11.0` does not support Browser/WASI targets.
- **Runtime Async**: Applications running on `net11.0` automatically inherit BCL Runtime Async improvements (`System.Private.CoreLib`, `System.IO.Compression`, `System.Net.Http`, `System.Net.Sockets`). Opting ChunkShift's own library assemblies into `<Features>runtime-async=on</Features>` remains gated pending dedicated benchmarks and Mono/WASM compatibility policy.
- **FastCDC SIMD (`#153`)**: x64 uses the verified AVX2 backend (`FastCdcAvx2`); ARM64 `AdvSimd` was rejected after Neoverse V3/N2 regressions (`CORE011-SCAN-ADVSIMD-EVIDENCE-20261230-001.md`), and ARM64 SVE/SVE2 remains gated pending physical ARM64 hardware benchmarks (and remains `[Experimental("SYSLIB5003")]` on `net11.0`).
- **Linux sockets / hosting**: `ChunkShift` Core and `ChunkShift.Patching` have zero socket or ASP.NET Core dependencies; host transport behavior stays owned by the application/Kestrel host. `.NET 11.0.1` GA continues to use `epoll` for Linux `System.Net.Sockets` (`io_uring` did not ship in .NET 11 GA).

## NativeAOT and trimming

`ChunkShift` Core is intended to remain NativeAOT/trim compatible.

A project property such as `IsAotCompatible=true` is not considered sufficient evidence by itself. CI uses a clean consumer of the produced NuGet package and the heavy validation lane performs a NativeAOT publish.

ASP.NET Core integration may have a different AOT surface, but it must not leak host-specific requirements into Core.

## Determinism matrix

Before a persisted chunking profile is accepted into a public release, identical input/profile/HashSuite must produce identical boundaries and identities across the architectures/backends declared by the relevant milestone.

ARM64 being a scheduled rather than per-PR lane does not weaken this compatibility requirement.

## Pre-1.0 support policy

Published versions follow the `0.1.Z` release train described in `docs/RELEASES.md`; `0.1.0` is the first published version.

Before `1.0.0`:

- breaking API changes are possible but must be explicit;
- persisted identifiers/formats still follow their own compatibility rules;
- users should generally upgrade to the latest `0.1.Z` release for fixes;
- security fixes are not guaranteed to be backported to every older pre-1.0 release.

The support promise for `1.0.0` will be defined by a separate explicit compatibility decision.
