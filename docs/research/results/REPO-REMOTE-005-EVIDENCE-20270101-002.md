# Patched local S3 runtime and anonymous startup configuration

**REPO-REMOTE-005/EVIDENCE-20270101-002** · 2027-01-01 · **ADOPT for local testing only**

Refs [#13](https://github.com/definitely-stable/ChunkShift/issues/13) and
[#148](https://github.com/definitely-stable/ChunkShift/issues/148).
Repeat the [protocol](../../../tools/repository-remote-lab/providers/README.md)
after updating the harness. Preserve the [001 capture](REPO-REMOTE-005-EVIDENCE-20270101-001.md).

## Change and admission

The upstream Miniflare dependency tree specified ws 8.23.1. The Linux x64 lab now
pins 8.23.4 with npm overrides. A clean installation resolved one copy of ws.
The prior tools directory was rejected before server launch. SeaweedFS 4.60
and workerd 1.20261217.1 still match the original binary digests. The driver
passes the synthetic settings through a sealed anonymous memory descriptor.
Startup tests cover both configurations, two reads, refused writes and truncation,
no named key file and descriptor closure on normal and exceptional exit.

Two development checks stopped before protocol qualification. SeaweedFS reopened
a consumed pipe and received an empty document. A standalone Python distribution
omitted the Linux seal constants. The final implementation uses a seekable memory
descriptor and the Linux UAPI constants in that case. Seal errors terminate startup.

## Reproduction and outcome

Run `REPO-REMOTE-005/RUN-20270101-002-8cbd805-linux-x64` at
`8cbd805f9d73d89c9483b97e44cdb523fb46521b` with the documented command,
`taskset -c 0,1` and `--sequence 2`. Linux x64, Python 3.12.14, Node 24.22.3,
botocore 1.45.11. The [capture](data/REPO-REMOTE-005-20270101-002/local-s3.json)
has SHA-256 `628960b2f482e3cc3b143f497da5acfb3c616864a56070ab9d18425a6c54fc0b`.

| Endpoint | Requests | Checks passed | Create pairs | Replace pairs |
| --- | ---: | ---: | ---: | ---: |
| SeaweedFS mini | 87 | 33 | 6 | 6 |
| Miniflare local R2 binding | 86 | 33 | 6 | 6 |

Every pair produced exactly one 200 and one 412. A fresh read and a reread
after another stale write returned the winning bytes. Both endpoints still
reused the same validator when identical content returned. Reference sequence
and trusted generation checks remain mandatory. No hosted service or external
account participated.
