# REPO-REMOTE-010 · selective metadata admission

This is a predeclared functional comparison for [#13](https://github.com/definitely-stable/ChunkShift/issues/13)
on the [private reader](../../docs/architecture/REPOSITORY-REMOTE-METADATA-13.md)
at cf52ee5397237f62e993236b0bf004494bd56c7f. Use the same single
generation, direct A, Fixed24, .NET 10 Release and one CPU. No selection
by timing. Do not infer a provider qualification, a general trust
mechanism, an independent reader path, or a new format or default.

## Locked plan

1. Generate two SHA-256 FastCDC inputs with the default stable profile.
   For indexed CSM concatenate three copies of the first 4 MiB from
   SHAKE256 of ASCII `indexed`. For forward CSM take 3 MiB from SHAKE256
   of ASCII `forward`. Use one deduplicated raw pack per input, at most
   two locations per GIX and at least 32 real segments. Random PackIds
   and generation IDs are expected. Use actual local publication then
   RemotePublisher and the existing loopback CommitOrigin for immutable
   objects and a conditional ref. Retain the in-process receipt. Remove
   the local publishing tree. The fixture retains both packs in memory.
2. On the same published generation compare ordinary PinAsync with head
   and strong validator to PinRangeAsync with that receipt. Compare the
   indexed byte at offset 17, a forward interval spanning the first cut
   (25 bytes before and 36 after), and indexed bytes [37, length − 73).
   Require multiple windows and repeated keys in the last case. Give
   each case and mode an empty private cache then repeat immediately
   on that cache after releasing the first pin. Use the exact full
   metadata byte quota (all immutable metadata plus 128 selector bytes)
   and exact file count throughout these pairs. Bound image memory to
   the largest segment per view. Use a single live reader per restore.
3. Separately use exactly the byte and file budget of one selected
   indexed byte. Require refusal of a full pin with cold and warmed
   metadata, and exact recovery of the admitted byte after refusal.
   Require explicit failures when one byte or one slot short for the
   selected admission. Check one-byte-short view, global decoded and
   largest-pack decoded ceilings, a missing receipt, a different
   restore interval, and corruption of a selected segment. Damage an
   omitted CSM separately. Require successful narrow recovery and failed
   full admission. Keep the negative traces and all failed attempts.
4. Every successful restore uses real single-range HTTP via a second
   loopback listener serving the same immutable pack objects. One
   concurrent request, zero gap, 4 MiB request limit and one attempt.
   Verify the exact output length and SHA-256 against source slices.
   Keep the actual GET sequence, response body counts, loaded object
   sets, disk occupancy, restore windows and HTTP ranges. Exclude PUTs,
   publication verification, headers and error bodies from successful
   read costs. A warm pin must make exactly two conditional ref GETs.
   A scoped pin must fetch exactly the required CSM and segment set,
   each at most once. No payload cache and no HEAD, LIST or probes.
5. The Python check regenerates source, independent scalar cuts, keys
   and expected output, checks the captured inventory, intervals and
   A projection, accounts separately for immutable bytes, refs and
   pack ranges, and compares cold/warm pairs. Mutate evidence to verify
   rejection. Report measured process high-water RSS and allocations as
   diagnostics only. They include the synthetic origin and runtime.
   Disk quotas exclude filesystem rounding and do not bound RSS.

## Capture

Use a clean source revision with .NET SDK 11.0.101, the .NET 10 runtime
and Python 3.11+ with the standard library. Run from repository root
with a new output directory outside the tree. Capture stderr, exit
status, revision, runtime versions and all attempts.

```sh
export DOTNET_PROCESSOR_COUNT=1
lab=tools/repository-pin-screen
taskset -c 3 dotnet build "$lab" -c Release -m:1 --disable-build-servers -p:UseSharedCompilation=false
taskset -c 3 timeout 90s dotnet "$lab/bin/Release/net10.0/ChunkShift.Repository.VerificationLab.dll" > "$out/trace.jsonl"
taskset -c 3 python3 -B "$lab/audit.py" "$out/trace.jsonl" --mutate
```

The worker only binds literal loopback addresses on ephemeral ports.
The test write policy asserts the isolated fixture's capabilities. It
grants no production authority. Do not save URLs, secrets or credentials.
