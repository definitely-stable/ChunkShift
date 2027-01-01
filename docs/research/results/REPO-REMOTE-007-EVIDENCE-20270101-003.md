# Cold readers after the provider runtime update

**REPO-REMOTE-007/EVIDENCE-20270101-003** · 2027-01-01 · **ADOPT for local testing only**

Refs [#13](https://github.com/definitely-stable/ChunkShift/issues/13) and
[#148](https://github.com/definitely-stable/ChunkShift/issues/148).
Repeat the [fresh-process protocol](../../../tools/repository-remote-lab/COLD.md)
at `b5d556ce0a80ffe056a99b615fb20507c73a83f0` with
`DOTNET_PROCESSOR_COUNT=2`, `taskset -c 0,1` and `--sequence 4`.
Run `REPO-REMOTE-007/RUN-20270101-004-b5d556c-linux-x64` uses the
[patched provider control](REPO-REMOTE-006-EVIDENCE-20270101-002.md).
Both the control digest and provider definition must match. The
[original capture](REPO-REMOTE-007-EVIDENCE-20270101-001.md) still
requires its original control.

## Result

Each endpoint served one publisher and two new processes with no
publisher files or cache. Miniflare and SeaweedFS each reproduced
the 21 control rows and both cold-reader profiles. Every reader
opened G2 from the trusted reference and head, with fresh signed grants.

| Per endpoint and reader | 4 MiB limit | 64 KiB limit |
| --- | ---: | ---: |
| Cold metadata bytes | 3,794 | 3,794 |
| Reopened metadata bytes | 256 | 256 |
| Payload GETs per unseeded restore | 2 | 15 |
| Payload bytes per unseeded restore | 917,535 | 917,535 |
| Seeded input hits | 12 | 12 |
| Seeded pack GETs | 0 | 0 |

All output bytes were verified. The [capture](data/REPO-REMOTE-007-20270101-003/cold-readers.json)
has SHA-256 `9b3208ab06fce1ad89bf2e380130e6fe7bf1076ae5793c5f3cc68b1f9d7f5ed9`.
These observations cover full admission on the two local services.
The experiment does not qualify hosted infrastructure or issue any
deletion authority.
