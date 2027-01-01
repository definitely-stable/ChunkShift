# REPO-PUBLISH-005 · Bounded independent replay

**REPO-PUBLISH-005/EVIDENCE-20270101-002** · 2027-01-01 · #11 and #145

**ADOPT** the independent streaming check for this exact private fixture.
Leave larger physical scale open. The [first run](REPO-PUBLISH-005-EVIDENCE-20270101-001.md)
had an independent Python check of the selected G5 at one million keys.
This follow-up reuses those real pack and catalog files, walks the entire
history and bounds the state needed for the next scale gate.

[Method, invocation and rejection rules](../../../tools/repository-pack-lab/physical_oracle/README.md) ·
[All checks, report hashes, run IDs and estimates](data/REPO-PUBLISH-005-20270101-001/oracle.json)
(SHA-256 `1dd78cb3e52fdc79bfdf878c52b53327fe3d4f3b9a0ebcefc31cc9e72b545ee3`).

## Rule and observations

Require every physical coordinate, projected address, generation pin,
logical byte and ordered projection to agree. Check every Fixed24
ordinal and the extra copy of zero. Reject a missing, repeated or
invented address even if the derived files have been resealed. The
Python implementation parses the files independently, maintains an
ordinal bitmap and derives expected bodies directly. Its proof is
specific to the four-byte integer fixture. It does not infer general
repository safety from a sample or a matching stream hash.

Linux x64, CPython 3.14.10, one CPU on a shared host. Runs
`REPO-PUBLISH-005/RUN-20270101-NNN-5698745-linux-x64` identify the
replay at the retained source in `5698745`. IDs were assigned during
integration. Original producer pins and measurements remain in the
first report. The two largest replays used a 128 MiB address-space cap.

| Run | Origin | Physical rows | GIX decodes | CPU s | Wall s | Peak RSS KiB |
|---|---|---:|---:|---:|---:|---:|
| 006 | control | 4,097 | 7 | 0.093 | 0.494 | 13,924 |
| 007 | uninterrupted | 4,097 | 7 | 0.140 | 0.825 | 13,900 |
| 008 | split | 4,097 | 7 | 0.143 | 0.991 | 13,892 |
| 009 | 100k | 100,001 | 16 | 3.619 | 19.052 | 16,640 |
| 010 | 1M | 1,000,001 | 16 | 35.568 | 127.104 | 31,928 |

All three 4,096-key runs had the same projection. On 1M the verifier
read 64,003,760 pack bytes and 186,021,426 segment bytes plus metadata,
with at most 15,501,768 bytes in a single segment. G1 through G5 matched.
All four unit tests and all 32 rejection controls (011) passed. The
latter include changed ordinals, predecessor and root substitution,
and changes propagated through the index, generation, ref and report.
A separately supplied incorrect report pin was rejected.

## Prospective bounds

Estimates 012 and 013 use 50,000 frames per pack. The maximum GIX and
bitmap sum to 32,265,449 bytes at 10M and 43,652,249 bytes at 100M,
plus interpreter, metadata and verification scratch. The verifier
uses no temporary files. This excludes the worker's own repository and
external sort. The projected read bounds for packs and index files are
2,501,038,306 and 25,092,446,626 bytes respectively. A linear estimate
based on one shared-host result gives 356 and 3,557 CPU seconds for
this verifier alone. Neither estimate is a measurement of those
physical scales. See the [capacity plan](data/REPO-PUBLISH-006-20270101-001/PLAN-10M-100M.md).
