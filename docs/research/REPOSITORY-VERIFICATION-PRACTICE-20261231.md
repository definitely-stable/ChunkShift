# Reader verification in practice, September–December 2026

Review for [#139](https://github.com/definitely-stable/ChunkShift/issues/139)
and REPO-VERIFY-002. Sources checked 2027-01-01. Dates below refer to
releases, commits, reported incidents or publication dates as indicated.
The [reader contract](../architecture/REPOSITORY-READER-VERIFICATION-20270101.md)
records the decisions. External results supply failure cases and experimental
controls. Only ChunkShift measurements inform the performance decision.

## Implications for this reader

| Date in 2026 | Evidence and its limits | Application |
| --- | --- | --- |
| Sep 10 | [Kopia consistency guide](https://kopia.io/docs/advanced/consistency/) distinguishes structural checks from reading, decrypting and decompressing files. This is a documentation date. | Keep eligibility, whole-pack verification and logical verification separate. |
| Sep 20 | A [Borg development-build report](https://github.com/borgbackup/borg/issues/10397) describes a damaged local cache causing an integrity error for apparently healthy primary data. | Invalidate the suspect reader. Do not repair or delete an origin based on a cached copy. |
| Sep 30 and Dec 14 | [GCS announced library checksumming](https://docs.cloud.google.com/storage/docs/release-notes#September_30_2026). Its [validation guide](https://docs.cloud.google.com/storage/docs/data-validation#manual-integrity-checks) describes limits for HTTP partial reads and transcoding. Per-response checksums cover a different scope. | No partial or transformed response can acquire whole-pack trust. Require an exact provider version and verify the assembled bytes. |
| Oct 14 | [Git fixed differing streaming cutoffs](https://github.com/git/git/commit/a9456705f1884c95e597b25df9435b602caa07e5) that could report a valid blob at the threshold as corrupt. | Exercise exact and one-byte-short budgets with stored and decoded buffers. |
| Nov 9 | [Proxmox Backup Server change](https://git.proxmox.com/?p=proxmox-backup.git;a=commit;h=87ee5ecf67f90e6a3d00131abfe5123a7e81e62f) waits for readers and decoders before reporting verification state. | Test late failure and cancellation before admission. Recheck decoded identity even when physical checksums are internally consistent. |
| Nov 19 | [restic 0.20.0](https://github.com/restic/restic/releases/tag/v0.20.0) and its [check documentation](https://restic.readthedocs.io/en/v0.20.0/045_working_with_repos.html#checking-integrity-and-consistency) describe pack tracing, separate cache handling and full-data checks. | Preserve explicit scrub and independent physical pack diagnostics. |
| Nov 28–29 | [rclone report #10471](https://github.com/rclone/rclone/issues/10471) describes equal-size OCI versions spliced into one download. [PR #10472](https://github.com/rclone/rclone/pull/10472) was a proposal at review time. | Reject mismatched versions including same-length replacements. A later metadata lookup cannot repair a previous unpinned GET. Test corrupt complete and partial staged files. |
| Dec 1–8 | [Xet #1104](https://github.com/huggingface/xet-core/pull/1104), released in [1.8.2](https://github.com/huggingface/xet-core/releases/tag/v1.8.2), fixed an invalidation path waiting for a write lock while retaining a read guard. | No shared verification lock. Pause one reader during admission and require another to verify independently. |
| Dec 10 | The [Linux fs-verity change](https://github.com/torvalds/linux/commit/dd909128b1cd7866516c8e1874f849d2d441a0bb) stabilizes enablement under the inode lock. Its [existing bitmap](https://github.com/torvalds/linux/blob/dd909128b1cd7866516c8e1874f849d2d441a0bb/fs/verity/verify.c#L83-L146) accounts for page replacement. | Reuse requires a witness for this representation. A newly read array needs fresh comparison. A bitmap by itself cannot provide that guarantee. |
| Dec 17 | [GCS object metadata](https://docs.cloud.google.com/storage/docs/metadata#generation-number) documents generation semantics. Version numbers need not increase. [Preconditions](https://docs.cloud.google.com/storage/docs/request-preconditions) can enforce equality. | Scope versions to provider namespace and object. Reject mismatches without ordering versions or treating ETag as a cryptographic identity. |
| Dec 25–26 | [Kopia #5989](https://github.com/kopia/kopia/issues/5989) reports a stale checksum failure after rewrite, cleared by flushing cache. [PR #5991](https://github.com/kopia/kopia/pull/5991) was open. This describes a stale failure, with no evidence of incorrect bytes accepted. | Drop all state for a failed handle. A retry opens and validates a new physical reader. Keep other readers independent. |

## Research and earlier precedents

[Gregoriadis et al., Oct 9 preprint](https://arxiv.org/abs/2610.13704v1)
examines CDC benchmarking and the influence of surrounding policies.
It does not measure verification caching. Use a matched no-cache lane
and report the actual workload distribution. Compare the existing reader
separately so unrelated I/O changes remain visible.

[Syaifuddin et al., JESSI 7(4), Dec 12](https://doi.org/10.59562/jessi.v7i4.14467)
separates hashing from retrieval and total time. The paper's large complete
objects, single Windows host and local MinIO setup cannot predict savings
for small frames. Measure process CPU, wall time, stored bytes, logical
bytes and memory separately. No remote throughput extrapolation.

[FastCdcFs.Net 1.0.2](https://github.com/rasci/FastCdcFs.Net/blob/0054f9c855bab341d68e877b0df84078881cf58e/FastCdcFs.Net/ChunkReader.cs#L6-L42)
(October 2025) uses per-reader ordinal membership to suppress optional
repeat checks. Keep its narrow lifetime. Require stronger physical
evidence for ChunkShift. [Git's February 2026 fix](https://github.com/git/git/commit/13eb65d36615d7269df053015bddf7987ef6d923)
for verifying a different copy by object ID demonstrates why the exact
pack and frame need separate tests. A duplicate stored elsewhere never
inherits the first reader's authority.
