# REPO-REMOTE-007 · fresh local provider clients

[#13](https://github.com/definitely-stable/ChunkShift/issues/13) and
[#148](https://github.com/definitely-stable/ChunkShift/issues/148). Linux x64, net10.0 Release.
This is a fixed correctness comparison of direct A and Fixed24 on the disposable
[SeaweedFS and Miniflare services](providers/README.md). Only literal loopback is supported.

## Frozen protocol and rule

Can a fresh process restore the G2 file from the verified head without publisher-side
metadata or transport validators? Repeat the entire [006 control](README.md) with the
current strict publisher on each provider. Require every control, including verified
replay, stale publication, stale pins, wrong version and actual restored bytes. Compare
all control counters with the [006 decision archive](../../docs/research/results/data/REPO-REMOTE-006-20270101-002/local-commit.json)
except clocks, first output times, peak concurrency and overlap masks. The 006 oracle and
archive remain authoritative for that run. Use the 002 control with the
patched provider runtime. Older captures replay against the 001 control.
The checker pins both files and rejects an unknown digest or a mismatched
provider definition. The 002 control also matches the original logical
counters and grant totals.

* Launch one server at a time, SeaweedFS 4.60 then Miniflare 5.20261217.1 with workerd
  1.20261217.1. Use the same private signer, synthetic scope, Revision check, 150 s worker
  timeout, 170 s outer watchdog, two logical CPUs, two range slots and one transport attempt.
  The publisher deletes its two local writing trees. Its process exits and the driver then
  deletes its entire private directory, including restored files and the metadata cache.
* For each cap start a fresh process and empty directory. Send only the loopback origin
  and the independently selected name and head (main, sequence 2 and generation digest).
  The parent may authorize GETs via the private channel. No publisher validator, PackId
  list, local catalog, manifest selector, chunk map, seed or expected bytes enter the reader.
  Delete the first reader's directory before starting the second.
* Open an empty 8 MiB / 16 file / 2 pin metadata cache. Require two ref comparisons,
  seven immutable downloads and zero hits. The metadata byte count must equal the
  immutable G2 publication closure less both packs plus 256 ref bytes. Index bytes
  equal the two control pin index transfers less the 208-byte G1-only catalog. Reopen
  and revalidate the cache for the warm pass. Require seven hits, two ref responses
  and no immutable downloads. Validate the seven cached metadata files independently.
* Choose the only forward-only CSM by verifying locally admitted manifests. Restore its
  full logical interval to a new file via `HttpRangeSource.ForRepository` and
  `BindRepositoryPack`. Both metadata and pack requests use the production query-only
  grant checks. Each useful range receives its own GET grant. Serialize the pipe exchange
  only. There is no HEAD or one-byte validator probe in the fresh clients.
* Keep the planner cap at 4 MiB. The independent endpoint cap is 4 MiB then 64 KiB.
  Require the two complete Raw prefixes to cover the same intervals as 006 with no
  holes or overlaps. Compare call counts with the sum of each prefix rounded up to
  the cap. Require zero retries, zero rejected packs, no outboard proof and exact output.
* Repeat the full remote restore with warm metadata and the same HTTP source, fresh
  per-window bindings and no data seed. Require identical bytes and request counts.
  Then scan the first verified file locally to build bounded existing-output inputs.
  Require every distinct chunk to pass verification and zero pack grants, requests and
  accepted range bytes. The local scan is outside the seeded restore timer.
* Require the C# full-file verifier and a separately generated Python byte oracle for
  every file. Count application sends, body bytes, pack authorizations, elapsed µs and
  slot samples as in 006. Slot samples are outside the semantic equality test.
  Signed targets, transport validators, authorization material, raw diagnostics and the
  handed-off head are excluded from all records.

Adopt only this **local interoperability test** if both services pass every check.
Defer on unavailable evidence or incomplete execution. Reject the tested profile on
a reproducible correctness failure. Keep every attempted result, diagnose a failed
run before any new run and assign a new sequence. No speed threshold or default change.
Warm connections, provider-side caches and scheduler state are uncontrolled. A cold
client does not imply cold service storage. Hosted systems, remote durability, WAN
latency, large files and automatic credential renewal remain separate questions.

## Reproduction

Use the [006 setup](README.md#reproduce) with a fresh private tools directory and
the pinned SDK and runtime. In a clean checkout run the following from the root,
choosing an unused sequence and external output path for the day.

```sh
lab=tools/repository-remote-lab
export DOTNET_PROCESSOR_COUNT=2
export PYTHONPATH="$PWD/$lab:$tools/site"
dotnet restore "$lab"
dotnet build "$lab" -c Release --no-restore -m:2 -p:UseSharedCompilation=false --disable-build-servers
(cd "$lab" && python3 -B -m unittest -v test_commit test_cold providers.test_session)
python3 -B "$lab/audit.py" docs/research/results/data/REPO-REMOTE-006-20270101-002/local-commit.json
taskset -c 0-3 python3 -B "$lab/cold_run.py" --tools "$tools" --output /tmp/remote-cold.json --sequence 1
python3 -B "$lab/cold_audit.py" /tmp/remote-cold.json
```

The definition digest follows 006 and includes this protocol. The new record also pins
the exact 006 decision bytes. Archive validation requires only CPython and the checkout.
