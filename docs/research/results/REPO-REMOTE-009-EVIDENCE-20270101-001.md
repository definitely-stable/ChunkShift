# REPO-REMOTE-009 · static distributions and edge fills

**REPO-REMOTE-009/EVIDENCE-20270101-001** · #13, #148 · 2027-01-01

**ADOPT** the interoperability check for this local configuration.
**REJECT** assuming multipart on a cold proxy. **DEFER** default
selection. No live CDN, WAN timing, production uploads or credentials.

## Reproduction and provenance

[Protocol](../../../tools/repository-static-lab/README.md) at `85cf903`
has SHA-256 `feab3ceb3835b96eff4b377e71c8c5a16b087278252e49822aee25756c402e11`.
The [original protocol](https://github.com/definitely-stable/ChunkShift/blob/5e96be5da47fb401a14bb9a551895542999cb5a2/tools/repository-static-lab/README.md)
was recorded before the negative result. Records include clean revisions,
SHA-256 of each input, log rows, Python 3.14.10, .NET 10 Release
assembly hashes and UTC boundaries. Both trials used the same three
DLLs from `5e96be5` on Linux x64 and the same nginx 1.26.3 binary.
The Debian amd64 package `1.26.3-3+deb13u10` was checked against the
signed trixie index. Package SHA-256
`222f1f296cb91a67323fdca0e37c4f34a7be78d14de043f15b2f76acdd8750a9`.

| REPO-REMOTE-009 run | UTC | Outcome |
| --- | --- | --- |
| [RUN-20270101-901-10ad3b5-linux-x64](data/REPO-REMOTE-009-20270101-001/dev-preflight.json) | 21:41:58–21:42:09 | Developer preflight stopped before reading. Missing empty cache directory. |
| [RUN-20270101-001-5e96be5-linux-x64](data/REPO-REMOTE-009-20270101-001/run-001.json) | 21:46:15–21:46:36 | Rejected. Audit failed at metadata GET. Cold proxy contradicted the original gate. |
| [RUN-20270101-002-85cf903-linux-x64](data/REPO-REMOTE-009-20270101-001/run-002.json) | 21:50:26–21:50:48 | Follow-up passed. Six cells and two fresh clients, 16 verified files. |

In 001 the JSON access log encoded absent fields as empty strings.
Correcting the log reader confirms the four direct controls, but the
first multipart cache miss returned a 200. It remains a failed trial.
nginx sent 126,308 discarded bytes on that connection and 4,161,536 on
the limited origin. The follow-up explicitly separates cold fill from
a new process reading a primed cache.

## Read ledger for 002

Every restore emitted the same 2,097,229 bytes from 29 disjoint raw
frames in one 2,338,445-byte Fixed24 pack. Direct A, 8,192-byte gaps,
one BIDX manifest, parallelism two. The columns count pack response
bodies separately from metadata. Accepted bytes include MIME framing.
Discarded 200 bytes use nginx's per-response counter.

| Endpoint and plan | First GETs | Accepted B | Discarded B | Repeat GETs | Repeat accepted B |
| --- | ---: | ---: | ---: | ---: | ---: |
| Static singles | 29 | 2,097,229 | 0 | 29 | 2,097,229 |
| Static joined | 1 | 2,326,605 | 0 | 1 | 2,326,605 |
| Static multipart | 4 | 2,100,622 | 0 | 4 | 2,100,622 |
| Static single-range limit, multipart probe | 31 | 2,097,229 | 4,676,890 | 29 | 2,097,229 |
| Cold proxy, multipart probe | 23 | 2,098,149 | 2,338,445 | 29 | 2,097,229 |
| Cold proxy, joined | 1 | 2,326,605 | 0 | 1 | 2,326,605 |
| New client, primed by probe | 4 | 2,100,622 | 0 | 4 | 2,100,622 |
| New client, primed by join | 4 | 2,100,622 | 0 | 4 | 2,100,622 |

A 200 was never admitted as a range. With one or two such replies the
upper bound on discarded bodies here is one or two complete packs. Both
bounds were reached in 002. TCP, headers and client buffer consumption
on aborted bodies are unknown. The overlapping 206 cache hit completed
one job while the other returned 200. The same reader remembered this
failure and used singles. A new process learned multipart independently.

Every fresh client fetched 6,150 metadata bytes in seven GETs including
two 128-byte ref reads. Repeating cost two GETs and 256 bytes. A new
client against the same proxy required the same client-side accounting.
Each proxy's origin sent just one full pack, five immutable metadata
objects and eight uncached refs across four restores. There were no
per-object HEADs or special chunk lookups. A small gap limit traded
229,376 extra physical bytes for 28 fewer requests on this fixture.

## Independent checks

Run `python3.14 -B -m unittest discover -s tools/repository-static-lab`.
[Replay and mutations](../../../tools/repository-static-lab/test_static.py)
pin all three records and keep failed trials ineligible for promotion.
Python regenerated the logical bytes separately during capture. Offline
replay checks digest, interval coverage, observed If-Match presence after
bounded discovery, precise 64-bit nginx MIME lengths, metadata inventory,
fresh origin traffic and cache behavior. Nineteen semantic mutations
were rejected with the outer digest gate bypassed. Log rows preserve
validator presence, not the value. Strong validator matching and
rejection of changed bytes are exercised by the transport tests.
