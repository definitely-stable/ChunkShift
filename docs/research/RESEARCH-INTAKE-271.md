# Research intake #271 · October 2026

[Issue #271](https://github.com/definitely-stable/ChunkShift/issues/271) · Reviewed 2027-01-01

The four HIGH entries raise questions for existing work. `REFERENCE_ONLY`
keeps a source for comparison. It authorizes no experiment, dependency,
code or vector import, format change or new default.

| HIGH source | Disposition | Owning work |
|---|---|---|
| bsdiff6 and HDiffPatch · [OTA paper](https://group.cispa.io/abbasi/papers/rederlechner26ota.pdf) | `REFERENCE_ONLY` | [#183](https://github.com/definitely-stable/ChunkShift/issues/183) · `PATCH-GAP-001` |
| [RubikFS](https://www.usenix.org/conference/fast26/presentation/huang) | `REFERENCE_ONLY` | [#138](https://github.com/definitely-stable/ChunkShift/issues/138) and [#146](https://github.com/definitely-stable/ChunkShift/issues/146) · `REPO-COMP-003` |
| [DisCoGC](https://www.usenix.org/conference/fast26/presentation/bian) | `REFERENCE_ONLY` | [#12](https://github.com/definitely-stable/ChunkShift/issues/12) and [#147](https://github.com/definitely-stable/ChunkShift/issues/147) · `REPO-GC-001` |
| [Plakar go-cdc-chunkers v1.1.0](https://www.plakar.io/posts/2026-06-14/go-cdc-chunkers-v1.1.0-faster-leaner-and-provably-correct/) | `REFERENCE_ONLY` | [#136](https://github.com/definitely-stable/ChunkShift/issues/136) for CDC candidates and [#153](https://github.com/definitely-stable/ChunkShift/issues/153) for scanner buffers |

## Delta alignment

Does bsdiff6 isolate an alignment choice beyond the [G1–G5 review](results/PATCH-GAP-001-FIRST-RELEASE-CLOSEOUT-20261104-001.md)?
On [844 fixed pairs](results/PATCH-GAP-001-HDIFF-EVALUATION-EVIDENCE-20261104-001.md),
HDiffPatch 5.1.3 produced 58.25% fewer aggregate bytes in memory mode and
25.96% more in stream mode than the CSP v1 control. Five files account for
over 95% of the size reduction in memory mode. The comparison leaves
bsdiff6 unmeasured and gives no basis to reopen CSP v1.

## Compression order

Can similarity ordering save space after accounting for random reads
and repack? The [encoding decision](results/REPO-COMP-138-DECISION-20261227-001.md)
deferred bounded groups because extra decoding and partial rewrites were
costly. Independent frames share no compression history through ordering
alone. The [existing grouping plan](REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md)
already covers locality and maintenance costs. The owners would need to
accept a specific comparison and freeze its protocol before measuring it.

## Physical reclamation

Can a backend reclaim part of a pack while preserving every retained view?
[Local collection](../architecture/REPOSITORY-COLLECTION-147.md) retires
whole immutable packs. The [repack trial](results/REPO-GC-001-EVIDENCE-20270101-001.md)
wrote 542,376 replacement bytes to recover 542,080 net bytes after sweep.
Discard would first require evidence that the backend can release space
without invalidating the original bytes, digest or pinned readers.

## CDC and buffer ownership

Which checks transfer across implementations? Compare JC or UltraCDC
under the [measured-mean guard](../benchmarks/CDC-MEAN-MATCH-AUDIT.md)
only if #136 selects a candidate. The existing [scanner oracle](../architecture/ENGINEERING-CHECKPOINT-20270101.md)
checks exact boundaries and borrowed bytes. The planned
[`CORE011-SCAN-005`](EXPERIMENT-INDEX.md) addresses the separate question
of clearing pooled buffers. External throughput or memory figures cannot
establish a local win or change `fastcdc.gear.chunkshift.v1.64k`.
