# Recheck conditional publication with patched local services

**REPO-REMOTE-006/EVIDENCE-20270101-002** · 2027-01-01 · **ADOPT for local testing only**

Refs [#13](https://github.com/definitely-stable/ChunkShift/issues/13) and
[#148](https://github.com/definitely-stable/ChunkShift/issues/148).
Use the [006 protocol](../../../tools/repository-remote-lab/README.md)
on the [updated harness](REPO-REMOTE-005-EVIDENCE-20270101-002.md).
Keep the [original](REPO-REMOTE-006-EVIDENCE-20270101-001.md) for reproduction
of earlier comparisons.

## Result

Both services completed all 21 rows. Compare each lane with its peer and
with the other service in the 001 control. Every row matched after excluding
elapsed time, first output time, peak concurrency and overlap masks. On
each endpoint the signer issued 39 immutable reads, 21 immutable writes,
19 reference reads, one reference creation and two conditional replacements.
The G1 cold metadata transfer was 2,098 bytes. G2 opened with a 2,604-byte
increment. Verified file bytes, split reads, losing writers, stale readers
and a retained earlier snapshot all passed.

## Reproduction

Run `REPO-REMOTE-006/RUN-20270101-002-8cbd805-linux-x64` at
`8cbd805f9d73d89c9483b97e44cdb523fb46521b` with a clean Release build,
`DOTNET_PROCESSOR_COUNT=2`, `taskset -c 0,1` and `--sequence 2`.
[Raw control](data/REPO-REMOTE-006-20270101-002/local-commit.json) SHA-256
`c6f8a2d4bcfc3c526bd3502294b46951f4687ef27ca10418b15a4bfd08930726`.
The [offline checker](../../../tools/repository-remote-ci/replay.py)
compares both the provider definition and recorded environment. Subsequent
cold-reader runs bind this control by digest. No external consistency,
latency or durability guarantee follows from these local observations.
