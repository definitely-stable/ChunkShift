# REPO-REMOTE-009 · static reader with verified progress reporting

**REPO-REMOTE-009/EVIDENCE-20270102-002** · #13, #148 · 2027-01-02

**ADOPT** this local compatibility check. Keep the [earlier negative
result](REPO-REMOTE-009-EVIDENCE-20270101-001.md). **REJECT** assuming
multipart on a cold proxy. **DEFER** endpoint defaults.

## Reproduction

[REPO-REMOTE-009/RUN-20270102-003-da71e93-linux-x64](data/REPO-REMOTE-009-20270102-002/run-003.json)
ran on a clean `da71e93c6bd9fda4d0c2e93785f21cf836da1dc2` checkout,
01:04:32.198766–01:04:45.965769 UTC. Capture SHA-256
`ed6d299951b90aeb6404507d5998a04b0124f1de328a30c46879549b9db6c44d`.
The [protocol](../../../tools/repository-static-lab/README.md) remains
`feab3ceb3835b96eff4b377e71c8c5a16b087278252e49822aee25756c402e11`.
The instrumented client is shared with the
[separate delayed-link study](REPO-REMOTE-014-EVIDENCE-20270102-001.md).
This run used **no relay or traffic shaping**. Python 3.14.10, .NET
10.0.16 Release JIT, SDK 11.0.101, Linux x64, CPUs 3 and 4 and the same
nginx 1.26.3 binary as the first record. The host was shared.

## Requests and output

All 16 private files matched the 2,097,229-byte logical input. Direct A
and one 2,338,445-byte Fixed24 pack. Each client opened one trusted
generation twice. The table counts only pack requests and response
bodies, including accepted multipart framing. The extra columns show
the body bytes nginx recorded on discarded 200 responses and their
conservative whole-object bound. Every repeat discarded zero bytes.

| Service and request plan | First GETs | Accepted B | Discarded B | Bound B | Repeat GETs | Accepted B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Static singles | 29 | 2,097,229 | 0 | 0 | 29 | 2,097,229 |
| Static joined | 1 | 2,326,605 | 0 | 0 | 1 | 2,326,605 |
| Static multipart | 4 | 2,100,622 | 0 | 0 | 4 | 2,100,622 |
| Single-range limit, multipart probe | 31 | 2,097,229 | 3,211,264 | 4,676,890 | 29 | 2,097,229 |
| Cold proxy, multipart probe | 23 | 2,098,164 | 65,536 | 2,338,445 | 29 | 2,097,229 |
| Cold proxy, joined | 1 | 2,326,605 | 0 | 0 | 1 | 2,326,605 |
| Fresh reader, proxy primed by probe | 4 | 2,100,622 | 0 | 0 | 4 | 2,100,622 |
| Fresh reader, proxy primed by join | 4 | 2,100,622 | 0 | 0 | 4 | 2,100,622 |

The cold proxy served one 200 MISS and one simultaneous multipart 206
HIT. Different eight-range groups succeeded in runs 002 and 003.
Their decimal offsets changed the accepted MIME byte count by 15.
The reader disabled multipart after the failed probe. Neither the 200
nor the unrequested gap bytes were accepted as chunks. The two
single-range-limit probes discarded 1,474,560 and 1,736,704 B. Canceled
bodies can reach a full pack apiece as in run 002. An nginx counter
cannot establish client consumption or network billing.

Every fresh client needed seven metadata GETs for 6,150 B. Every
repeat needed two ref GETs for 256 B. Each proxy fetched just one
complete pack and five immutable metadata objects from the origin
across its four reads, plus eight uncached ref GETs. No HEADs.
A primed cache did not remove the need for fresh validation.

## Replay

```sh
python3.14 -I -S -B -m unittest discover -s tools/repository-static-lab
python3.14 -B tools/repository-static-lab/audit.py \
  docs/research/results/data/REPO-REMOTE-009-20270102-002/run-003.json
```

[Controls](../../../tools/repository-static-lab/test_static.py) retain
the rejected run, the blocked preflight and the original follow-up.
The new capture includes per-restore clocks in 100 ns ticks. They are
diagnostics only here. There are no independent body-release timestamps
for the unshaped run. The local proxy exercise says nothing about a
particular hosted CDN, provider, WAN or production price.
