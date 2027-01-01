# REPO-REMOTE-011 · exact reads with a live publication receipt

Refs #13, #148. Linux x64, .NET 10 Release JIT. Local SeaweedFS and Miniflare
only. Does [range-scoped admission](../../docs/architecture/REPOSITORY-REMOTE-METADATA-13.md#one-exact-range-after-verified-publication)
work on the same conditional object services as the
[independent full client](../repository-remote-lab/COLD.md)?

## Frozen protocol

* Use the pinned [local tools](../repository-remote-lab/providers/README.md), literal
  loopback, disposable stores and ephemeral credentials. Run SeaweedFS mini 4.60
  then Miniflare 5.20261217.1 with workerd 1.20261217.1. Start one private
  worker per service, one logical CPU and one range slot. Timeout after 150 s
  with a 170 s outer guard. No application retries. Scope one receipt to the
  same process as its publisher. No receipt serialization, external endpoint,
  service inventory, raw diagnostics or transport state in results.
* Reuse the [006](../repository-remote-lab/README.md) first synthetic source,
  524,365 bytes, SHA-256, six distinct Raw frames, direct A, Fixed24. Use one
  pack, the indexed full CSM and a forward-only manifest for the first chunk.
  Limit segment locations to one. The six GIXs deliberately isolate selection.
  Publish G1 normally. Repeat that publication. Require a live receipt and full
  verification of all 12 immutable objects both times, with zero writes on replay.
* Measure a full G1 metadata admission from an empty 16-file cache. Separately
  admit one exact range of the indexed CSM, zero-based offset 13, length 257,
  from an empty five-file cache. The byte limit is 8 MiB each. Expect 11 versus
  five immutable downloads. Both read the ref twice. Selective reads must omit
  the other CSM and five GIXs. Reopen using the verified replay receipt. Expect
  five hits, zero immutable GETs and two mandatory ref GETs. Disk charges exclude
  the marker. Metadata byte counts include both 128-byte refs.
* Reject missing, renamed, altered-head and altered-version receipts before the
  signer. Reject a shifted start, shorter length or different manifest at restore
  before binding or writing. Force a wrong pack version with one presigned GET.
  Require HTTP 412, a permanent attempt, no accepted bytes and no installed file.
* During a separate empty-cache G1 admission, advance the remote ref to a rebuilt
  G2 after five immutable GETs and just before authorizing the second ref GET.
  Require that admission to fail. Clear the cache to check release. The stale
  receipt must then fail on the first ref GET. Remove the writer tree. Re-admit
  G2 from the new receipt with a cold cache. The rebuild changes the namespace,
  retaining both manifests and pack. Retain the same admission limits.
* Reconstruct the same exact range under the full, cold, warm and G2 pins. Cover
  streams and new files. Require one useful authenticated GET grant per restore,
  no HEAD or bootstrap probe, exactly one complete first frame at pack offset 64,
  correct decoded bytes and zero outboard proof bytes. Python regenerates the source
  separately, checks all emitted bytes, inspects CBLK and direct A rows, matches
  admitted files to the grants and checks object, status and byte ledgers. Every
  successful provider must agree on all non-timing counters.
* Adopt this local test only if both fixtures pass every check. Defer on incomplete
  evidence. Reject a reproducible correctness failure. Record any failed attempt
  before diagnosis and use a new RunId after a fix. No speed threshold. This
  diagnostic layout cannot predict savings for broad overlapping segments.
  The selected read cannot certify unrelated objects or grant deletion authority.
  Other processes lacking the live receipt must continue using full admission.

## Reproduction

New captures require the updated [provider lock](../repository-remote-lab/providers/README.md#lab-runtime-update)
with ws 8.23.4, the exact provider source digest
`0b3596b10042791c2f7bbda4c5561d389684f8754d475dfc84757cca57a53419`
and a fresh private installation. The original 001 record predates the explicit
ws field. Only that archived record retains its separate source and record
digest for offline replay. Both paths apply the same receipt and byte checks.

Use an external private tools directory prepared for 006, CPython 3.12, Node.js
24, SDK 11 and .NET 10. Run from a clean checkout. Choose a new sequence for the
UTC day and an unused external output path. Work on a private host only.

```sh
lab=tools/repository-remote-range-lab
export DOTNET_PROCESSOR_COUNT=1
dotnet restore "$lab"
dotnet build "$lab" -c Release --no-restore -m:1 -p:UseSharedCompilation=false --disable-build-servers
(cd "$lab" && python3 -B -m unittest -v test_scope)
PYTHONPATH="$tools/site" taskset -c 1 python3 -B "$lab/capture.py" --tools "$tools" --output /tmp/scoped.json --sequence 2
python3 -I -S -B "$lab/scope.py" /tmp/scoped.json
```

The definition uses the [006 digest rule](../repository-remote-lab/README.md#reproduce)
over tracked files under both remote labs, `src/ChunkShift` and
`src/ChunkShift.Repository` plus root `Directory.Build.props` and
`Directory.Packages.props`. The record pins the source commit, service builds,
three assemblies, workload digest, UTC times and individual application observations.
Timers include in-process verification and local I/O for that operation.
Ref-change timing includes the nested G2 publication. Elapsed times and host
load are diagnostic only. No timing comparison with other trials.
