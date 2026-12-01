# REPO-COMP-001 A0 — source-locked physical compression calibration

Status: historical A0 EVIDENCE_READY; A0.1 isolation pending exact-head CI. Refs #138 #144 #146. No production runtime, format or public API change. Dedicated nonpackable compression lab with explicit internal friend grant. Base: 82c06118ac851d4b43ee73890e08c72f5b7739f3.

## Hypothesis and scope

After exact deduplication, bounded independently decodable zstd groups may reduce physical payload while increasing cold single-occurrence fetch/decode amplification. Establish a matched correctness and byte-ledger baseline before choosing an encoding or changing Pack v1. A0 has no performance or adoption decision. In particular do not treat modeled bytes as actual serialized candidate pack bytes.

## Corpus and lanes

Replay the four exact existing REPO-INGEST-003 source-lock corpora using prepare_holdout.py: Windows and Linux versioned .NET 8.0.0/8.0.1 member concatenations, compressed archive concatenation, adverse-repeat derived control. Already exposed, calibration only; not a new holdout. Both BLAKE3 and SHA-256, shipped default CDC, 32 MiB provisional raw pack target. Source bytes never committed/uploaded. 4 families x 2 suites x 4 lanes = 32 rows per OS, 96 total on Linux x64/ARM64 and Windows x64, fresh JIT process per family/suite, one fixed-order execution (no timing inference).

- C0: existing verified deduplicated raw pack; actual on-disk bytes.
- C1: independent zstd 0.8.8 level 3 per unique chunk.
- C2: greedy groups bounded by 256 KiB raw.
- C3: greedy groups bounded by 1 MiB raw.

All lanes preserve existing pack membership and physical ordinal order; group only between whole chunks, no cross-pack groups. Raw fallback if compressed payload is not strictly smaller. Count all group bytes and fallback; no dictionary, similarity grouping, delta, cross-pack placement, or codec tuning in A0. Candidate payload spools really written and reopened, but candidate metadata is not serialized: charge original 168 bytes per pack + 68 per logical unique frame + 24 bytes per group, illustrative (not a proven upper/lower bound for future format). Report actual payload and modeled total separately. No statement about physical pack savings until candidate metadata is serialized and audited.

## Oracle and constraints

Source lock verifies upstream archive SHA512, member inventories and final corpus SHA256. Source checked before and after each sample family; baseline physical extent equals actual files and coordinator budget. Existing reader verifies raw chunks; every candidate logical occurrence decoded under a 1 MiB output cap and checked against original ChunkId; exact entire restored length and source SHA256 required. Group spools bounded by total unique payload size, corpus <=256 MiB, cap based on minimum CDC size, one group resident, zstd decode window <=1 MiB. Codec workspace, process RSS and file cache are not characterized in A0. Reopened group uses trusted in-memory geometry, not a hostile-input format parser. No negative/corruption matrix yet; required before encoding adoption.

Record group geometries and actual payload bytes, modeled metadata, cold isolated occurrence fetched/decoded payload bytes (no index/network overhead), sequential logical-order payload bytes with one group cached, exact restoration, run identity, source lock and script fingerprints. Fail closed on missing/failed lanes or ledger mismatch; only complete.json plus all raw samples constitutes completed calibration. No cross-host timing or ADOPT. Independent review must verify 96 rows and raw artifact digests before marking EVIDENCE_READY.

## A0.1 isolation gate

Original A0 specialized CI passed but historical ingest evaluator rejected modified Program.cs. Restore the original ingest tree byte-for-byte; never alter its qualification lock. Run separate compression executable, reuse read-only acquisition helper/source lock, run historical ingest tests explicitly and repeat the same A0 lanes. Original results remain bound to original head and are documented in [A0 evidence](../research/results/REPO-COMP-001-A0-EVIDENCE-20261201-001.md). New CI/audit required; no new decision rule.

## Next gate

A1: qualify actual serialized lab metadata and independent parser/negative matrix, raw fallback including full overhead, then compare multiple levels and isolated randomized restore/encode performance under fixed budgets and a separate unseen versioned corpus. Pre-register decision thresholds (size, p95, CPU, RSS, read amplification and copy-through) before confirmation. Production DEFER. R1-C durability/authority work remains independent.
