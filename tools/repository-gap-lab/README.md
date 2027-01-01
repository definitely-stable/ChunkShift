# REPO-REMOTE-013 · Optional gaps under one window budget

Refs #148 and #13. Lock this protocol before capturing any transport
results. The question is whether a high per-request cost can prevent a
valid sparse read, and whether a caller can bound avoidable transfer
separately from required frames. Keep direct A, Raw Fixed24 and the
existing 8 MiB decoded, 16 MiB transfer ceilings. No multipart or sidecars.

## Input and observation

On one pinned generation publish two real deterministic packs with
16 useful Raw frames each. Each useful body is 64 KiB of a repeated
byte from 0 to 31 in logical order. Between adjacent useful frames add
one distinct 960 KiB Raw body with byte 128 plus the previous useful
byte. Use the SHA-256 suite. The first and second PackIds are 32 copies
of 1 and 2. Require an initial physical offset of 64, useful stride
1 MiB, 31 frames per pack and the original physical pins. Request each
useful frame once in a single 2 MiB forward output. Use the same
verified snapshot and one fresh real HTTP/1.1 loopback session per row.
Each session has two transfer slots, one attempt, exact strong validators
and no other server endpoints. The server must see only expected single
GETs. Compare the complete ordered output and prescribed physical spans.

| Policy | Per gap price in bytes | Total optional bytes | Read cap | Expected GETs |
| --- | ---: | ---: | ---: | ---: |
| exact | 0 | implicit | 4 MiB | 32 |
| threshold | 983039 | implicit | 4 MiB | 32 |
| zero | 983040 | 0 | 4 MiB | 32 |
| bounded | 983040 | 2 MiB | 4 MiB | 30 |
| spare | 983040 | implicit | 4 MiB | 18 |
| smaller | 983040 | implicit | 1 MiB | 32 |
| bounded-repeat | 983040 | 2 MiB | 4 MiB | 30 |

The implicit allowance cannot exceed the 16 MiB cap less required
coverage. After reserving all 2 MiB, fourteen such gaps can fit. Each
4 MiB request can cover at most four useful frames. Resolve ties by
the first PackId and increasing physical offset. A 1 MiB request cannot
fit even one intervening gap and both neighbors. The byte price is an
input to the comparison. No network price is a format parameter.
The pre-change planner must be rejected if optional gaps prevent
restoration. Retain the unit-test failure separately from the fresh runs.

## Checks and reporting

Use a clean Release .NET 10 worker built by SDK 11 on Linux x64 and a
single CPython 3.14 independent replay. Pin the source revision, protocol,
UTC, SDK, runtime and retained result. Limit one capture to 90 seconds
and the worker GC heap to 384 MiB. No throughput decision. Stop if a
check fails. Keep failed attempts and number fresh captures separately.
Retain event offsets and lengths, total responses, completed windows,
verification counts, bytes and SHA-256 of the result. Check all seven rows,
the exact range trace for each pack independent of arrival order,
unchanged pins and equality under repetition. Mutate transfer counts,
the gap price, span offsets, output pin, row ordering and the effective
cap separately to check rejection. Separate the no-overfetch fallback
from a normal configured remote policy. No single setting can guarantee
a reduction on arbitrary fragmented layouts without either more bytes,
more replicas or support for disjoint transport reads.
