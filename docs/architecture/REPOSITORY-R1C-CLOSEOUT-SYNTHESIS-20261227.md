# R1-C Closeout Synthesis — Bounded Local Durability Qualification

Status: `ACCEPTED / BOUNDED_LOCAL_DURABILITY_QUALIFICATION_CLOSED`.
Authority: `NONE` / ACK: `UNKNOWN` / Production: `DEFER`.
Refs #10, #11, #133, #139, #144, #147, RFC-0001 §12, RFC-0006.
Governing roadmap: [REPOSITORY-EXECUTION-ROADMAP-20261125.md](REPOSITORY-EXECUTION-ROADMAP-20261125.md).

This synthesis closes the **R1-C bounded local durability qualification**
track (`R1-C.1` through `R1-C.3c.6c.9b.8`). It summarizes what was
physically and formally qualified on GitHub-hosted runners, states what
remains explicitly unqualified, and records the clean handoff back to
the Repository critical path (`#138`, `#146`, `#144`, `#145`/`#139`,
`#147`, `#148`). It does **not** approve production authority, freeze
Pack v1, or modify `src/` or shipped Core/Patching `0.1.1` contracts.

## 1. Track structure (`R1-C.1` → `R1-C.3c.6c.9b.8`)

1. **Process crash & native flush/handle baseline (`R1-C.1`–`R1-C.2b.5d.2`, `#498`–`#522`)**:
   Real process kill/restart, platform flush capabilities, handle-bound
   flush provenance, private persistence preparation contract, native
   directory barrier, and integrated directory/file/ENOSPC/readback EIO
   probes across Linux ext4 and Windows where applicable.
2. **Private intent & anchor capability (`R1-C.3a`–`R1-C.3c.2c.3b`, `#523`–`#550`)**:
   Intent model/framing, anchor protocol, concrete private ledger I/O
   and same-block fsync/readback/process-termination checks, concrete
   private anchor capability, inherited writer lease lifetime,
   pre-install / post-install / pre-ACK process cuts, and temp/parent
   directory journal EIO.
3. **Read-only & integrated Pack observation (`R1-C.3c.3a`–`R1-C.3c.5c`, `#551`–`#574`)**:
   Reconciliation observation model, fresh RO process observation,
   negative admission, native data-block/second-snapshot EIO, unstable
   snapshot and namespace membership refusal, integrated Pack/Ledger/Anchor
   observation, retained FD EIO/instability/namespace detachment, live
   ACK positive/cuts, and bounded generative state-space / transition /
   single-defect counterexample reduction.
4. **Recovery proposal, live checkpoint & witness precursors (`R1-C.3c.6a`–`R1-C.3c.6c.8h`, `#575`–`#597`)**:
   Advisory recovery decision contract, trusted evidence proposal,
   physical recovery-source bridge, live host checkpoint provider and
   native-lease composition, durable-trust contract and process cuts,
   distributed etcd witness pilots (failover, majority loss, lost TLS
   reply, rejoin, exact-key RBAC, snapshot restore), signed external
   anchor rollback, UID-isolated anchor service CAS, signed quorum
   witness non-equivocation, bounded Merkle consistency proofs, stateful
   witness admission, and stateful quorum receipt composition.
5. **Resource-side fencing contract & SQLite protected-ref core (`R1-C.3c.6c.9a`–`R1-C.3c.6c.9b.4`, `#598`–`#608`)**:
   Formalized the resource-side owner/epoch/ref/revision/operation-record
   fencing contract (prioritized over further interhost witness
   transport) and qualified the disposable `protected_ref_sqlite.py`
   (`DELETE/FULL` and `EXTRA`) backend under physical I/O ordering,
   native DB-page sync EIO, preflushed rollback-journal header sync EIO,
   restored file-set reconciliation, clean-image remount + hot-journal
   rollback, ext4 internal-journal (`inode <8>`) barrier EIO, and
   cooperative native Linux `flock` directory leases.
6. **Immutable .NET Pack publication composition (`R1-C.3c.6c.9b.5`–`R1-C.3c.6c.9b.8`, `#609`–`#616`)**:
   Composed unchanged real .NET `ExperimentalFilePreparation` and
   `RawPackReader` Packs (`blake3` and `sha256`) with
   `protected_ref_sqlite.py` (`DELETE/FULL`) and cooperative Linux
   `flock` directory leases across steady-state publication and
   fail-closed rejections, `SIGKILL` process cuts and fenced stale-owner
   retries, multi-generation rotation (`g0 -> gA -> gB`) with concurrent
   pinned readers and conflict/reuse guards, and native DB-page-0 sync
   EIO with clean-image clone remount, hot-journal rollback, and
   post-recovery Pack verification on GitHub-hosted Linux x64 and ARM64.

## 2. Resource-side fencing & SQLite Pack composition chain (`#598`–`#616`)

| Slice | PR | Merge commit | Scope tag | Final audit comment |
| --- | --- | --- | --- | --- |
| `R1-C.3c.6c.9a` | #598 | `da8d62c4c3fc57a4d083545ae92d92e0e4597b83` | `RESOURCE_SIDE_FENCING_CONTRACT_ONLY` | `7607206068` |
| `R1-C.3c.6c.9b.1` | #599 | `6510c88d898c4b9640a54385c516275e97f0d408` | `PHYSICAL_PROTECTED_REF_SQLITE_BASELINE_ONLY` | `7649322863` |
| `R1-C.3c.6c.9b.2` | #600 | `4e0b7ab9196edf26948f1ebda07c11cef6fe3e42` | `SQLITE_FULL_EXTRA_IO_ORDERING_ONLY` | `7709756379` |
| `R1-C.3c.6c.9b.3a` | #602 | `cafe3370a96b078a95634e1b4964c354c564b080` | `SQLITE_DATABASE_SYNC_EIO_ONLY` | `7721489171` |
| `R1-C.3c.6c.9b.3b` | #603 | `e1589a458fce95651a37ea227476351204bfdc97` | `SQLITE_JOURNAL_HEADER_SYNC_EIO_ONLY` | `7739622748` |
| `R1-C.3c.6c.9b.3c.1` | #604 | `0c1327cba8181bc21da9bd99570b588bc3c28b65` | `SQLITE_RESTORED_FILESET_RECONCILIATION_ONLY` | `7809904578` |
| `R1-C.3c.6c.9b.3c.2` | #605 | `63c2a58de9a12766a2cf285293a1bd634f6cd610` | `SQLITE_CLEAN_IMAGE_REMOUNT_ONLY` | `8104324021` |
| `R1-C.3c.6c.9b.3d` | #607 | `281a13bd279912004cf08554b60602d84be199f0` | `SQLITE_EXT4_JOURNAL_BARRIER_EIO_ONLY` | `8105819627` |
| `R1-C.3c.6c.9b.4` | #608 | `87655ce6ededbed3e3f8a5f82125f96ff7a18ad9` | `SQLITE_NATIVE_LEASE_COMPOSITION_ONLY` | `8106687535` |
| `R1-C.3c.6c.9b.5` | #609 | `0c4e347109105d63f061a4aaf7c4841a3bd1e079` | `SQLITE_IMMUTABLE_PACK_PUBLICATION_ONLY` | `8107499730` |
| `R1-C.3c.6c.9b.6` | #610 | `fb40269649212edc30bcbf7e2a59a36213110c3d` | `SQLITE_PACK_PUBLICATION_CUTS_ONLY` | `8117431486` |
| `R1-C.3c.6c.9b.7` | #611 | `181c09e7f395f5b3af41d6e49c0e7e68446ae71a` | `SQLITE_PACK_GENERATION_ROTATION_ONLY` | `8118374841` |
| `R1-C.3c.6c.9b.8` | #616 | `4adef1979ef3c97beee273b99386cba2f7b20ce5` | `SQLITE_PACK_PUBLICATION_EIO_RECOVERY_ONLY` | `8118981411` |

Each slice in `#598`–`#616` passed exact-head hosted CI across all
applicable workflows and standalone stdlib-only dual-ZIP (or triple-ZIP
where Windows was included) artifact replay with zero repository imports.

## 3. Qualified local invariants

- **Fail-closed admission & integrity**: missing, corrupted, or
  digest-mismatched staged Packs are rejected before opening or mutating
  the protected-ref database (`blake3` and `sha256` on Linux x64 and
  ARM64).
- **Resource-side fencing & operation binding**: owner/epoch activation
  fences stale owners (`STALE`) even when they acquire a fresh local
  `flock` lease; ref/revision conflicts (`CONFLICT`), candidate reuse
  (`INCOMPLETE_OR_REUSED`), and duplicate operation IDs
  (`RECONCILE_REQUIRED`) fail closed with zero DB mutation.
- **Unknown-outcome semantics & read-only reconciliation**: lost
  post-commit ACKs (`cut-after-publish-before-ack`) and storage errors
  (`SQLITE_IOERR_FSYNC`) are never fabricated as success or semantic
  rejection; read-only reconciliation distinguishes `HISTORICAL_COMMIT`,
  `BINDING_CONFLICT`, and `UNKNOWN` without mutating state.
- **Cooperative local lease & reader safety**: Linux `flock`
  `O_DIRECTORY|O_NOFOLLOW` leases allow concurrent `LOCK_SH` pinned
  readers while blocking `LOCK_EX` writers (`EAGAIN`), and kernel
  releases `flock` on `SIGKILL` with zero orphan child processes.
- **Multi-generation rotation & orphan preservation**: `g0 -> gA -> gB`
  rotations work both within one epoch and across takeover epochs while
  preserving prior/orphan immutable Packs byte-for-byte intact and
  `RawPackReader`-valid (no auto-deletion).
- **Bounded native EIO & clean-image recovery**: selective `dm-error`
  EIO on DB page 0 (verified disjoint from Pack and `gA.meta.json`
  extents via multi-extent `FIEMAP`), journal header sync, and ext4
  internal-journal barrier fails closed without retry; on cleanly
  unmounted clones, `ro,noload` inspection preserves image bytes and
  leased `rw` SQLite hot-journal rollback restores `before.db`
  byte-for-byte while leaving staged Packs untouched and verifiable.

## 4. Explicit nonclaims and deferred boundaries

All R1-C qualifications are **bounded local lab evidence only**:

- **No dirty ext4 crash-journal replay**: clean-unmount image remounts
  do not test dirty filesystem journal replay or `fsck` repair.
- **No device persistence or power-loss guarantee**: hosted virtual
  block devices do not establish physical write-cache flush or power-cut
  durability.
- **No distributed consensus or independent admin witness**: etcd and
  quorum witness pilots are local precursors, not deployed independent
  rollback-resistant infrastructure.
- **No authenticated principal or cryptographic grant authority**:
  activation/ownership is assumed by the local harness; external
  distribution trust remains application-owned (RFC-0006).
- **No GlobalIndex, Catalog rebuild, GC/repack deletion, or remote
  backends**: `#145`, `#139`, `#147`, `#134`, and `#148` remain separate
  downstream gates.
- **No production backend selection**: `protected_ref_sqlite.py` is a
  disposable test harness, not mutable Repository truth or a shipped
  product backend.

## 5. Closeout disposition and next critical-path gate

R1-C bounded local durability qualification (`R1-C.1`–`R1-C.3c.6c.9b.8`)
is **CLOSED**. Production durability authority remains **DEFER** until
backend-specific persistence, dirty-filesystem/power-loss, independent
rollback-domain, and operation-specific recovery gates are accepted.

Repository critical-path work transitions cleanly back to:

1. `#138` (post-dedup physical compression evidence) and `#146`
   (locality / multi-location placement evidence);
2. `#144` (Pack v1 format freeze);
3. `#145` / `#139` (GlobalIndex / Catalog / verification cache);
4. `#147` (external-memory GC, generation retirement, copy-through repack);
5. `#148` / `#134` (range planning and HTTP/S3/R2 remote distribution).

Authority NONE / ACK UNKNOWN / Production DEFER.
