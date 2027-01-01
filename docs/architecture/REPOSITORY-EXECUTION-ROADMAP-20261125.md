# Repository implementation roadmap — 2026-11-25

Scope: #10 / #133 / #144 and downstream #138/#146/#145/#147/#148.
This refines the sequencing in PLAN/ROADMAP, not RFC-0001 or persisted formats.
Core/Patching 0.1.1 remains unchanged. R0/R1-A/R1-B1/R1-B2a/H/R1-B2b are
accepted correctness baselines, not production ingest or durability claims.

For the 2027-01-01 status of #10 and its ingest, compression and pack
criteria, see the [qualification review](REPOSITORY-PACK-QUALIFICATION-10.md).

## External design inputs (not performance evidence for ChunkShift)

- [Restic v0.20.0 file saver](https://github.com/restic/restic/blob/v0.20.0/internal/archiver/file_saver.go),
  [packer manager](https://github.com/restic/restic/blob/v0.20.0/internal/repository/packer_manager.go),
  [uploader](https://github.com/restic/restic/blob/v0.20.0/internal/repository/packer_uploader.go):
  reusable buffers, logical positions independent of physical completion,
  pack-level temporary storage, backpressure at backend boundary.
- [Kopia object writer](https://github.com/kopia/kopia/blob/master/repo/object/object_writer.go),
  [content manager](https://github.com/kopia/kopia/blob/master/repo/content/content_manager.go):
  copy borrowed buffers before asynchronous use, bounded writes and explicit
  pending/writing/failed packs. Mutable branch, not pinned release.
- [Xet](https://github.com/huggingface/xet-core): tiered dedup and locality-aware
  aggregation, independent ingest/remote concurrency; remote adaptation later.
- [Borg 2 repository](https://github.com/borgbackup/borg/blob/master/src/borg/repository.py):
  overlap pack build/store, bound size/count, avoid nested CPU oversubscription.
  Beta branch; not proof of production readiness.
- [Desync v1.1.5 write dedup queue](https://github.com/folbricht/desync/blob/v1.1.5/writededupqueue.go):
  bounded-lifetime in-flight coordination; don't equate claimed hash with verified bytes.

## Binding decisions and non-decisions

Preserve HashSuite-qualified key, immutable pack, separate opaque 256-bit PackId
and physical digest, one suite/pack, logical vs physical ordering, rebuildable
derived index and Catalog/CAS visibility. No public storage interface or mutable
database truth. Finite file-stage session is a correctness oracle and fallback.
Don't optimize loose-file worker concurrency before measuring pack-level paths.
Global physical ordering is not mandatory; logical manifest order is mandatory.
Locality/reproducibility are explicit placement policies, not accidental completion
order. Only verified input may deduplicate; a claimed key never substitutes for
source verification. Single-flight failures must not strand waiters or reuse
invalid bytes. Keep .NET 10 target; no new dependency without demonstrated need.

## Execution and acceptance gates

| Slice | Deliverable | Exit / dependency |
|---|---|---|
| R1-B3a | Private raw payload append | Both suites, exact length/hash/EOF, bounded frames/bytes, poisoned abort; no pack format |
| R1-B3b | Provisional wire layout, physical ceilings, rotation | Preflight header/frame/index/footer/trailer costs, suite rotation, oversized chunk rule; checked arithmetic |
| R1-B3c | Raw self-indexed writer/reader | Fixed trailer, hash-sorted index vs physical order, independent decoder, negative/fuzz corpus, byte-domain for PackDigest |
| R1-B3d | Rebuild and recovery baseline | Exact location multiset from valid packs; reject partial/corrupt packs; no guessing active logical root |
| R1-B4a | Memory/direct append candidates | Borrowed buffer consumed within callback or ownership transferred/copied; identical integrity to file oracle |
| R1-B4b | Early dedup / single-flight | Verified duplicates, bounded pending keys, conflict/fault/cancel convergence, no skipped verification of untrusted streams |
| R1-B4c | Pack build/store overlap | Bounded aggregate memory/pending pack bytes/count, explicit lifecycle, abort and backpressure, no hold-and-wait cycle |
| R1-B4d | Continuous bounded workers, if needed | Compare wave/serial, bounded worker/window/channel; no global reorder unless locality requires it; account nested codec parallelism |
| R1-B4e | Comparative evidence | Source-locked corpora, repeatable hosted runs, raw samples and sealed holdout; ADOPT/DEFER/REJECT |
| R1-C | Durability/failure gates | Start runtime/fsync probe in parallel with B3; real process kill/restart, native I/O error, file+directory ordering; no power-loss claim without evidence |
| #138/#146 | Encoding and locality | Raw baseline, independent compression, placement/read amplification, size-policy matrix, no semantic identity changes |
| #144 freeze | Pack v1 exit | Independent parsing, hostile input, rebuild, physical digest/checksum, bounded writer, measured layout, durability scope |
| #145/#139 | GlobalIndex/Catalog/trust | Bounded segments, exact BatchLocate, 1M/10M/100M physical where feasible; label 1B projections, reader/writer retention and CAS model |
| #147/#148 | GC/repack / remote | Retirement safety before destructive GC; conditional publication and unknown-outcome reconciliation before remote durability claims |

R1-C is not a reason to postpone all raw work; it blocks durability claims and
durable promotion. #10/#133/#144 remain open until their real exit criteria hold.

## Evidence design

First measure raw file-stage vs owned-memory vs direct append under identical
logical workloads; then isolate early dedup, build/store overlap and scheduler
effects. Avoid a full Cartesian matrix: screen fixed 1/2/4/8/16 workers,
16/64/256 KiB chunks, 0/25/50/90/99% duplicates and 16/32/64/128 MiB pack targets,
then confirm selected candidates on preregistered real and adversarial corpora.
Include unequal source latency, tiny/empty chunks, incompressible/low-entropy,
both suites, Linux x64/ARM64 and Windows. Report throughput, CPU, allocations,
peak RSS, temp/pack high-water, open files, bytes read/written per logical byte,
dedup cost, admission wait, writer utilization, p50/p95/p99, random/restore
I/O, finalize/rebuild. Do not equate logical writes with device writes.
Record runner/storage/runtime, commit, raw samples, RunId/EvidenceId per
docs/research; fix acceptance thresholds before confirmation, include noise
and regressions, and choose defaults from evidence. Correctness gates are
non-negotiable; no throughput gain licenses weaker verification.

## Operational constraints

CI-first, GitHub-hosted, exact-head Linux/Windows/Heavy/CodeQL/model gates.
No package publication, Core/CSM/CSP changes, adaptive remote tuning or
destructive GC in current slice. No per-chunk staging optimization without
a measured bottleneck in the actual pack path.

R1-B4e.5 sealed holdout ACCEPTED (#497; PERFORMANCE_ELIGIBLE, default DEFER). R1-C.1 process termination ACCEPTED (#498); R1-C.2a platform capabilities ACCEPTED (#499; CAPABILITY_ONLY). Next [R1-C.2b.1 private persistence preparation contract](REPOSITORY-R1C-PERSISTENCE-CONTRACT-20261126.md), model only; no cache/worker change without targeted evidence. No durability claim from process kill or native flush success alone.

R1-C.2b.5d.2 accepted (#522; INTEGRATED_DIRECTORY_WITH_MARKER_ONLY). Native fault qualification is bounded to observed scenarios; no production promotion. Next [R1-C.3a private intent model](REPOSITORY-R1C-INTENT-MODEL-20261129.md), then replay/framing, concrete backend and publication protocol gates.

R1-C.3a ACCEPTED (#523; MODEL_ONLY). Next [R1-C.3b bounded experimental intent framing](REPOSITORY-R1C-INTENT-FRAMING-20261130.md). An independent current anchor is a model assumption, not a qualified backend. No format freeze.

R1-C.3b ACCEPTED (#524; MODEL_ONLY). Next [R1-C.3b.2 anchor establishment and uncertain advance](REPOSITORY-R1C-ANCHOR-PROTOCOL-20261130.md). Independent current authority remains modeled; local crash consistency is not anti-rollback. Concrete private ledger capability follows only after qualification.

R1-C.3b.2 ACCEPTED (#525; MODEL_ONLY). Next [R1-C.3c.1 private ledger I/O capability](REPOSITORY-R1C-PRIVATE-LEDGER-20261130.md), tools-only Linux ext4, no anchor or publication authority.

R1-C.3c.1 ACCEPTED (#527; LAB_CAPABILITY_ONLY). Next [R1-C.3c.1b.1 native ledger same-block fsync EIO](REPOSITORY-R1C-LEDGER-FSYNC-EIO-20261130.md), no anchor or publication authority.

R1-C.3c.1b.1 ACCEPTED (#528; SAME_BLOCK_LEDGER_FSYNC_ONLY). Next [R1-C.3c.1b.2 native ledger readback EIO](REPOSITORY-R1C-LEDGER-READBACK-EIO-20261130.md); no anchor or publication authority.

R1-C.3c.1b.2 ACCEPTED (#529; SAME_BLOCK_LEDGER_READBACK_ONLY). Next [R1-C.3c.1b.3 ledger process termination](REPOSITORY-R1C-LEDGER-PROCESS-TERMINATION-20261201.md); no anchor or publication authority.

R1-C.3c.1b.3 ACCEPTED (#530; PROCESS_TERMINATION_ONLY). Next [R1-C.3c.2a bounded anchor contract and framing](REPOSITORY-R1C-ANCHOR-STORAGE-CONTRACT-20261201.md), MODEL_ONLY; no physical anchor or recovery authority. Follow with concrete local backend, native fault/process cuts, integrated reconciliation and separate publication CAS.

R1-C.3c.2a ACCEPTED (#531; MODEL_ONLY). Next [R1-C.3c.2b concrete private anchor capability](REPOSITORY-R1C-ANCHOR-CAPABILITY-20261201.md), tools-only trusted local ext4, no recovery or publication authority.

R1-C.3c.2b ACCEPTED (#532; LAB_CAPABILITY_ONLY). Next [R1-C.3c.2c.1 worker lifetime and shared lease](REPOSITORY-R1C-ANCHOR-LEASE-LIFETIME-20261201.md); process-only, no reopen authority. Then anchor native fault/process cuts.

R1-C.3c.2c.1 ACCEPTED (#533; PROCESS_LEASE_ONLY). Next [R1-C.3c.2c.2a native anchor pre-install process cuts](REPOSITORY-R1C-ANCHOR-PREINSTALL-CUTS-20261202.md), no recovery or publication authority.

R1-C.3c.2c.2a ACCEPTED (#546; PREINSTALL_PROCESS_ONLY). Next [R1-C.3c.2c.2b native anchor post-install, pre-parent-flush process cuts](REPOSITORY-R1C-ANCHOR-POSTINSTALL-CUTS-20261202.md); observed rename is not durable commit or recovery authority.

R1-C.3c.2c.2b ACCEPTED (#547; POSTINSTALL_PROCESS_ONLY). Next [R1-C.3c.2c.2c native anchor post-fsync pre-ACK process cuts](REPOSITORY-R1C-ANCHOR-PREACK-CUTS-20261202.md), no recovery or publication authority.

R1-C.3c.2c.2c ACCEPTED (#548; PREACK_PROCESS_ONLY). Next [R1-C.3c.2c.3a native anchor temp fsync journal EIO](REPOSITORY-R1C-ANCHOR-TEMP-EIO-20261202.md), no recovery or publication authority.
R1-C.3c.2c.3a ACCEPTED (#549; TEMP_JOURNAL_EIO_ONLY). Next [R1-C.3c.2c.3b native anchor parent directory fsync journal EIO](REPOSITORY-R1C-ANCHOR-PARENT-EIO-20261202.md), no recovery or publication authority.

R1-C.3c.2c.3b ACCEPTED (#550; PARENT_JOURNAL_EIO_ONLY). Next [R1-C.3c.3a read-only reconciliation observation model](REPOSITORY-R1C-RECONCILIATION-OBSERVATION-20261202.md); OBSERVATION_MODEL_ONLY, no recovery or publication authority.

R1-C.3c.3a ACCEPTED (#551; OBSERVATION_MODEL_ONLY). Next [R1-C.3c.3b.1 fresh read-only process observation](REPOSITORY-R1C-RECONCILIATION-PROCESS-20261202.md), PROCESS_OBSERVATION_ONLY, no recovery or publication authority.

R1-C.3c.3b.1 ACCEPTED (#552; PROCESS_OBSERVATION_ONLY). Next [R1-C.3c.3b.2 physical observer negative admission](REPOSITORY-R1C-RECONCILIATION-NEGATIVE-20261202.md); OBSERVER_NEGATIVE_ONLY, no recovery or publication authority.

R1-C.3c.3b.2 ACCEPTED (#553; OBSERVER_NEGATIVE_ONLY). Next [R1-C.3c.3b.3 native observer data-block read EIO](REPOSITORY-R1C-RECONCILIATION-READ-EIO-20261202.md); OBSERVER_READ_EIO_ONLY, no recovery or publication authority.

R1-C.3c.3b.3 ACCEPTED (#554; OBSERVER_READ_EIO_ONLY). Next [R1-C.3c.3b.4 second-snapshot native EIO](REPOSITORY-R1C-RECONCILIATION-SECOND-EIO-20261202.md); SECOND_SNAPSHOT_EIO_ONLY, no recovery or publication authority.

R1-C.3c.3b.4 ACCEPTED (#555; SECOND_SNAPSHOT_EIO_ONLY). Next [R1-C.3c.3b.5 unstable physical snapshots](REPOSITORY-R1C-RECONCILIATION-UNSTABLE-20261203.md); UNSTABLE_OBSERVATION_ONLY, no recovery or publication authority.

R1-C.3c.3b.5 ACCEPTED (#556; UNSTABLE_OBSERVATION_ONLY). Next [R1-C.3c.3b.6 namespace membership instability](REPOSITORY-R1C-RECONCILIATION-NAMESPACE-20261203.md); NAMESPACE_INSTABILITY_ONLY, no recovery or publication authority.

R1-C.3c.3b.6 ACCEPTED (#557; NAMESPACE_INSTABILITY_ONLY). Next [R1-C.3c.4a integrated Pack/Ledger/Anchor observation](REPOSITORY-R1C-INTEGRATED-OBSERVATION-20261203.md); INTEGRATED_OBSERVATION_MODEL_ONLY, no recovery or publication authority.

R1-C.3c.4a ACCEPTED (#558; INTEGRATED_OBSERVATION_MODEL_ONLY). Next [R1-C.3c.4b.1 physical integrated Pack observation](REPOSITORY-R1C-INTEGRATED-PACK-OBSERVATION-20261203.md); INTEGRATED_PACK_OBSERVATION_ONLY, no recovery or publication authority.

R1-C.3c.4b.1 ACCEPTED (#559; INTEGRATED_PACK_OBSERVATION_ONLY). Next [R1-C.3c.4b.2 integrated physical Pack negatives](REPOSITORY-R1C-INTEGRATED-PACK-NEGATIVES-20261203.md); INTEGRATED_PACK_NEGATIVE_ONLY, no recovery or publication authority.

R1-C.3c.4b.2 ACCEPTED (#560; INTEGRATED_PACK_NEGATIVE_ONLY, F1–F5 hardening). Next [R1-C.3c.4b.3 physical Pack admission](REPOSITORY-R1C-INTEGRATED-PACK-ADMISSION-20261203.md); INTEGRATED_PACK_ADMISSION_ONLY, no recovery or publication authority.

R1-C.3c.4b.3 ACCEPTED (#561; INTEGRATED_PACK_ADMISSION_ONLY). Next [R1-C.3c.4b.4a native Pack data-block EIO](REPOSITORY-R1C-INTEGRATED-PACK-NATIVE-EIO-20261203.md); INTEGRATED_PACK_NATIVE_EIO_ONLY, no recovery or publication authority.

R1-C.3c.4b.4a ACCEPTED (#562; INTEGRATED_PACK_NATIVE_EIO_ONLY). Next [R1-C.3c.4b.4b retained FD native EIO](REPOSITORY-R1C-INTEGRATED-PACK-RETAINED-EIO-20261203.md); INTEGRATED_PACK_RETAINED_EIO_ONLY, no recovery or publication authority.

R1-C.3c.4b.4b ACCEPTED (#563; INTEGRATED_PACK_RETAINED_EIO_ONLY). Next [R1-C.3c.4b.4c second Pack snapshot native EIO](REPOSITORY-R1C-INTEGRATED-PACK-SECOND-EIO-20261203.md); INTEGRATED_PACK_SECOND_EIO_ONLY, no recovery or publication authority.

R1-C.3c.4b.4c ACCEPTED (#564; INTEGRATED_PACK_SECOND_EIO_ONLY). Next [R1-C.3c.4b.5a bounded Pack instability](REPOSITORY-R1C-INTEGRATED-PACK-INSTABILITY-20261203.md); INTEGRATED_PACK_INSTABILITY_ONLY, no recovery or publication authority.

R1-C.3c.4b.5a ACCEPTED (#565; INTEGRATED_PACK_INSTABILITY_ONLY). Next [R1-C.3c.4b.5b Pack appearance](REPOSITORY-R1C-INTEGRATED-PACK-APPEARANCE-20261203.md); INTEGRATED_PACK_APPEARANCE_ONLY, no recovery or publication authority.

R1-C.3c.4b.5b ACCEPTED (#566; INTEGRATED_PACK_APPEARANCE_ONLY). Next [R1-C.3c.4b.5c retained Pack instability](REPOSITORY-R1C-INTEGRATED-PACK-RETAINED-INSTABILITY-20261203.md); INTEGRATED_PACK_RETAINED_INSTABILITY_ONLY, no recovery or publication authority.

R1-C.3c.4b.5c ACCEPTED (#567; INTEGRATED_PACK_RETAINED_INSTABILITY_ONLY). Next [R1-C.3c.4b.5d retained Pack namespace](REPOSITORY-R1C-INTEGRATED-PACK-RETAINED-NAMESPACE-20261204.md); INTEGRATED_PACK_RETAINED_NAMESPACE_ONLY, no recovery or publication authority.

R1-C.3c.4b.5d ACCEPTED (#568; INTEGRATED_PACK_RETAINED_NAMESPACE_ONLY). Next [R1-C.3c.4b.6a integrated preparation process cuts](REPOSITORY-R1C-INTEGRATED-PACK-PROCESS-CUTS-20261204.md); INTEGRATED_PACK_PROCESS_CUTS_ONLY, no recovery or publication authority.

R1-C.3c.4b.6a ACCEPTED (#569; INTEGRATED_PACK_PROCESS_CUTS_ONLY). Next [R1-C.3c.4b.6b live ACK positive](REPOSITORY-R1C-INTEGRATED-PACK-LIVE-ACK-20261204.md); INTEGRATED_PACK_LIVE_ACK_ONLY, no recovery/publication authority.

R1-C.3c.4b.6b ACCEPTED (#570; INTEGRATED_PACK_LIVE_ACK_ONLY). Next [R1-C.3c.4b.6c live ACK cuts](REPOSITORY-R1C-INTEGRATED-PACK-LIVE-ACK-CUTS-20261204.md); INTEGRATED_PACK_LIVE_ACK_CUTS_ONLY, no recovery/publication authority.

R1-C.3c.4b.6c ACCEPTED (#571; INTEGRATED_PACK_LIVE_ACK_CUTS_ONLY). Next [R1-C.3c.5a finite adversarial observation state space](REPOSITORY-R1C-GENERATIVE-OBSERVATION-20261204.md); GENERATIVE_OBSERVATION_MODEL_ONLY, no recovery or publication authority.

R1-C.3c.5a ACCEPTED (#572; GENERATIVE_OBSERVATION_MODEL_ONLY). Next [R1-C.3c.5b bounded operation/fault transition graph](REPOSITORY-R1C-GENERATIVE-TRANSITIONS-20261204.md); GENERATIVE_TRANSITION_MODEL_ONLY, no recovery/publication authority.

R1-C.3c.5b ACCEPTED (#573; GENERATIVE_TRANSITION_MODEL_ONLY). Next [R1-C.3c.5c bounded counterexample reduction](REPOSITORY-R1C-COUNTEREXAMPLES-20261204.md); BOUNDED_COUNTEREXAMPLE_MODEL_ONLY, no recovery or publication authority.

R1-C.3c.5c ACCEPTED (#574; BOUNDED_COUNTEREXAMPLE_MODEL_ONLY). Next [R1-C.3c.6a advisory recovery decision contract](REPOSITORY-R1C-RECOVERY-DECISION-20261204.md); RECOVERY_DECISION_CONTRACT_ONLY, no recovery or publication authority.

R1-C.3c.6a ACCEPTED (#575; RECOVERY_DECISION_CONTRACT_ONLY). Next [R1-C.3c.6b trusted evidence and bounded recovery proposal](REPOSITORY-R1C-RECOVERY-PROPOSAL-20261204.md); TRUSTED_EVIDENCE_PROPOSAL_MODEL_ONLY, no recovery or publication authority.

R1-C.3c.6b ACCEPTED (#576; TRUSTED_EVIDENCE_PROPOSAL_MODEL_ONLY). Next [R1-C.3c.6c.1 physical recovery-source bridge](REPOSITORY-R1C-RECOVERY-SOURCE-20261205.md); RECOVERY_SOURCE_BRIDGE_ONLY, no recovery or publication authority.

R1-C.3c.6c.1 ACCEPTED (#578; RECOVERY_SOURCE_BRIDGE_ONLY). Next [R1-C.3c.6c.2 independent live host checkpoint provider](REPOSITORY-R1C-CHECKPOINT-PROVIDER-20261205.md); LIVE_HOST_CHECKPOINT_PROVIDER_ONLY, no durable trust or recovery authority.

R1-C.3c.6c.2 ACCEPTED (#579; LIVE_HOST_CHECKPOINT_PROVIDER_ONLY). Next [R1-C.3c.6c.3 live source within native lease](REPOSITORY-R1C-LIVE-SOURCE-LEASE-20261205.md); LIVE_SOURCE_LEASE_ONLY, no recovery or publication authority.

R1-C.3c.6c.3 ACCEPTED (#580; LIVE_SOURCE_LEASE_ONLY). Next [R1-C.3c.6c.4 durable trust and rollback-domain contract](REPOSITORY-R1C-DURABLE-TRUST-20261205.md); DURABLE_TRUST_CONTRACT_ONLY, no qualified durable backend or recovery authority.

R1-C.3c.6c.4 ACCEPTED (#581; DURABLE_TRUST_CONTRACT_ONLY). Next [R1-C.3c.6c.5 bounded durable-trust process cuts](REPOSITORY-R1C-DURABLE-TRUST-PROCESS-20261205.md); DURABLE_TRUST_PROCESS_CUTS_ONLY, no qualified independent backend or recovery authority.

R1-C.3c.6c.5 ACCEPTED (#582; DURABLE_TRUST_PROCESS_CUTS_ONLY). Next [R1-C.3c.6c.6 concrete etcd witness protocol pilot](REPOSITORY-R1C-ETCD-WITNESS-20261205.md); ETCD_WITNESS_PROTOCOL_PILOT_ONLY. Independent production backend DEFER.

R1-C.3c.6c.6 ACCEPTED (#583; ETCD_WITNESS_PROTOCOL_PILOT_ONLY). Next [R1-C.3c.6c.7a three-voter leader failover](REPOSITORY-R1C-ETCD-FAILOVER-20261206.md); ETCD_LEADER_FAILOVER_ONLY. Independent production backend DEFER.

R1-C.3c.6c.7a ACCEPTED (#584; ETCD_LEADER_FAILOVER_ONLY). Next [R1-C.3c.6c.7b majority loss](REPOSITORY-R1C-ETCD-MAJORITY-LOSS-20261206.md); ETCD_MAJORITY_LOSS_ONLY. Independent production backend DEFER.

R1-C.3c.6c.7b ACCEPTED (#585; ETCD_MAJORITY_LOSS_ONLY). Next [R1-C.3c.6c.7c actual lost response](REPOSITORY-R1C-ETCD-LOST-RESPONSE-20261206.md); ETCD_REAL_LOST_RESPONSE_ONLY. Independent production backend DEFER.

R1-C.3c.6c.7c ACCEPTED (#586; ETCD_REAL_LOST_RESPONSE_ONLY). Next [R1-C.3c.6c.7d retained member rejoin](REPOSITORY-R1C-ETCD-REJOIN-20261206.md); ETCD_MEMBER_REJOIN_ONLY. Independent production backend DEFER.

R1-C.3c.6c.7d ACCEPTED (#587; ETCD_MEMBER_REJOIN_ONLY). Next [R1-C.3c.6c.8a exact-key witness RBAC](REPOSITORY-R1C-ETCD-RBAC-20261206.md); ETCD_RBAC_ONLY. Independent production backend DEFER.

R1-C.3c.6c.8a ACCEPTED (#588; ETCD_RBAC_ONLY). Next [R1-C.3c.6c.8b snapshot restore and rollback detection](REPOSITORY-R1C-ETCD-RESTORE-20261206.md); ETCD_SNAPSHOT_RESTORE_ONLY. Independent production backend DEFER.

R1-C.3c.6c.8b ACCEPTED (#589; ETCD_SNAPSHOT_RESTORE_ONLY). Next [R1-C.3c.6c.8c signed external anchor selective rollback](REPOSITORY-R1C-INDEPENDENT-ANCHOR-20261207.md); EXTERNAL_ANCHOR_SELECTIVE_ROLLBACK_ONLY. Physical independence and production backend DEFER.

R1-C.3c.6c.8c ACCEPTED (#591; EXTERNAL_ANCHOR_SELECTIVE_ROLLBACK_ONLY). Next [R1-C.3c.6c.8d UID-isolated anchor service precursor](REPOSITORY-R1C-ANCHOR-SERVICE-20261207.md); ANCHOR_SERVICE_UID_CAS_ONLY. Interhost and independent administrative/physical backend DEFER.

R1-C.3c.6c.8d ACCEPTED (#592; ANCHOR_SERVICE_UID_CAS_ONLY). Next [R1-C.3c.6c.8e signed quorum witness non-equivocation precursor](REPOSITORY-R1C-QUORUM-WITNESS-20261208.md); QUORUM_WITNESS_NON_EQUIVOCATION_ONLY. Independent administration, distributed consensus and production backend DEFER.

R1-C.3c.6c.8e ACCEPTED (#593; QUORUM_WITNESS_NON_EQUIVOCATION_ONLY; post-merge 3/3 PASS). Next [R1-C.3c.6c.8f transparency consistency proof qualification](REPOSITORY-R1C-TRANSPARENCY-CONSISTENCY-20261209.md); TRANSPARENCY_CONSISTENCY_ONLY. Independent administration, production backend, global freshness and resource fencing DEFER.

R1-C.3c.6c.8f ACCEPTED (#595; TRANSPARENCY_CONSISTENCY_ONLY). Next [R1-C.3c.6c.8g stateful witness admission](REPOSITORY-R1C-STATEFUL-WITNESS-20261209.md); STATEFUL_WITNESS_ADMISSION_ONLY. Independent administration, fencing and production authority DEFER.

R1-C.3c.6c.8g ACCEPTED (#596; STATEFUL_WITNESS_ADMISSION_ONLY). Next [R1-C.3c.6c.8h stateful quorum composition](REPOSITORY-R1C-STATEFUL-QUORUM-20261209.md); STATEFUL_QUORUM_COMPOSITION_ONLY. Independent administration, distributed consensus, fencing and production authority DEFER.

R1-C.3c.6c.8h ACCEPTED (#597; STATEFUL_QUORUM_COMPOSITION_ONLY; main post-merge 3/3 PASS). Prioritize [R1-C.3c.6c.9a resource-side fencing contract](REPOSITORY-R1C-RESOURCE-FENCING-20261211.md) over further interhost witness transport (conditional DEFER). RESOURCE_SIDE_FENCING_CONTRACT_ONLY; no production authority. Private Pack/Index work remains parallel; independent rollback domains, native lease composition, physical protected publication and operation-specific recovery remain separate gates.

R1-C.3c.6c.9a ACCEPTED (#598; RESOURCE_SIDE_FENCING_CONTRACT_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.1 physical protected-ref SQLite baseline](REPOSITORY-R1C-PROTECTED-REF-SQLITE-20261212.md); PHYSICAL_PROTECTED_REF_SQLITE_BASELINE_ONLY, qualification pending. FULL/EXTRA, physical I/O faults, native lease and complete immutable publication composition remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.1 ACCEPTED (#599; PHYSICAL_PROTECTED_REF_SQLITE_BASELINE_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.2 SQLite FULL/EXTRA I/O ordering](REPOSITORY-R1C-SQLITE-SYNC-ORDER-20261212.md); SQLITE_FULL_EXTRA_IO_ORDERING_ONLY, qualification pending. Native I/O failures, native lease and complete immutable publication remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.2 ACCEPTED (#600; SQLITE_FULL_EXTRA_IO_ORDERING_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.3a native SQLite database sync EIO](REPOSITORY-R1C-SQLITE-DB-SYNC-EIO-20261215.md); SQLITE_DATABASE_SYNC_EIO_ONLY, qualification pending. Journal and directory faults, post-fault recovery, native lease and complete immutable publication remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.3a ACCEPTED (#602; SQLITE_DATABASE_SYNC_EIO_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.3b preflushed SQLite journal header sync EIO](REPOSITORY-R1C-SQLITE-JOURNAL-SYNC-EIO-20261215.md); SQLITE_JOURNAL_HEADER_SYNC_EIO_ONLY, qualification pending. Post-fault recovery, other journal and directory failures, native lease and complete immutable publication remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.3b ACCEPTED (#603; SQLITE_JOURNAL_HEADER_SYNC_EIO_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.3c.1 restored SQLite file-set reconciliation](REPOSITORY-R1C-SQLITE-REOPEN-20261216.md); SQLITE_RESTORED_FILESET_RECONCILIATION_ONLY, qualification pending. Filesystem remount/replay, directory EIO, native lease, immutable publication remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.3c.1 ACCEPTED (#604; SQLITE_RESTORED_FILESET_RECONCILIATION_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.3c.2 clean SQLite image remount](REPOSITORY-R1C-SQLITE-REMOUNT-20261217.md); SQLITE_CLEAN_IMAGE_REMOUNT_ONLY, qualification pending. Dirty ext4 replay, directory EIO, native lease and immutable publication remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.3c.2 ACCEPTED (#605; SQLITE_CLEAN_IMAGE_REMOUNT_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.3d native SQLite ext4 journal barrier EIO](REPOSITORY-R1C-SQLITE-EXT4-JOURNAL-EIO-20261227.md); SQLITE_EXT4_JOURNAL_BARRIER_EIO_ONLY, qualification pending. Dirty filesystem replay, arbitrary directory EIO, native lease and complete immutable publication remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.3d ACCEPTED (#607; SQLITE_EXT4_JOURNAL_BARRIER_EIO_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.4 SQLite native directory lease composition](REPOSITORY-R1C-SQLITE-NATIVE-LEASE-20261227.md); SQLITE_NATIVE_LEASE_COMPOSITION_ONLY, qualification pending. Dirty filesystem replay, complete immutable publication composition and production authority remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.4 ACCEPTED (#608; SQLITE_NATIVE_LEASE_COMPOSITION_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.5 SQLite immutable Pack publication composition](REPOSITORY-R1C-SQLITE-PACK-PUBLICATION-20261227.md); SQLITE_IMMUTABLE_PACK_PUBLICATION_ONLY, qualification pending. Dirty filesystem replay, GlobalIndex/GC composition and production authority remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.5 ACCEPTED (#609; SQLITE_IMMUTABLE_PACK_PUBLICATION_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.6 SQLite immutable Pack publication process cuts](REPOSITORY-R1C-SQLITE-PACK-PUBLICATION-CUTS-20261227.md); SQLITE_PACK_PUBLICATION_CUTS_ONLY, qualification pending. Dirty filesystem replay, GlobalIndex/GC composition and production authority remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.6 ACCEPTED (#610; SQLITE_PACK_PUBLICATION_CUTS_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.7 SQLite immutable Pack generation rotation](REPOSITORY-R1C-SQLITE-PACK-GENERATION-ROTATION-20261227.md); SQLITE_PACK_GENERATION_ROTATION_ONLY, qualification pending. Dirty filesystem replay, GlobalIndex/GC composition and production authority remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.7 ACCEPTED (#611; SQLITE_PACK_GENERATION_ROTATION_ONLY; main post-merge 3/3 PASS). Next [R1-C.3c.6c.9b.8 SQLite immutable Pack publication EIO and recovery](REPOSITORY-R1C-SQLITE-PACK-EIO-RECOVERY-20261227.md); SQLITE_PACK_PUBLICATION_EIO_RECOVERY_ONLY, qualification pending. Dirty filesystem replay, GlobalIndex/GC composition and production authority remain separate. Authority NONE / ACK UNKNOWN / Production DEFER.

R1-C.3c.6c.9b.8 ACCEPTED (#616; SQLITE_PACK_PUBLICATION_EIO_RECOVERY_ONLY; main post-merge runs started on 4adef1979ef3c97beee273b99386cba2f7b20ce5). R1-C bounded local durability qualification (`R1-C.1`–`R1-C.3c.6c.9b.8`) is CLOSED; see [R1-C closeout synthesis](REPOSITORY-R1C-CLOSEOUT-SYNTHESIS-20261227.md). Next critical-path Repository work: #138/#146 evidence -> #144 Pack v1 freeze -> #145/#139 -> #147 -> #148. Authority NONE / ACK UNKNOWN / Production DEFER.
