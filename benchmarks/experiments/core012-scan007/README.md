# SCAN-007 reproduction laboratory

This is an isolated research experiment on the engineering base named in [PROTOCOL.md](PROTOCOL.md). It exercises the real `Scan007BenchmarkHarness.ScanSpeculativeParallelAsync` through the linked differential oracle. There is no dependency from product tests to an executable benchmark. The laboratory builds use the existing friend identity and remain outside the solution. Keep this branch separate from the release. Passing the experiment does not authorize an API, a default or a release.

## Requirements

Use a clean checkout, Linux x64, Python 3.12 or later, Git, an isolated SDK 10.0.405 installation with .NET 8 and 10 runtimes, and a local-only NuGet feed containing the pinned dependencies and targeting packs. Set `sdk` to the SDK root containing `dotnet`, `feed` to the local package directory and `corpus` to an existing read-only directory with the nine files in [inputs.json](inputs.json). The filenames, exact lengths and SHA-256 digests are part of the selection. No network or data generation is needed.

Set `work` to a new directory outside the checkout with space for three isolated source exports, build products, a private package cache and raw evidence. Use the same host, boot, checkout, paths and work directory throughout the four phases. Set `control` to the pre-fix diagnostic commit. Its SCAN-007 harness blob must be `77122dfadb06470c110932fa68a42e038200fe68`. The two revisions must share the unmodified base Core, oracle, PRNG, package versions and build properties. Use distinct numbers in 1–999 for the four phases. The driver records the full RunId with UTC date, commit and platform in each spec.json. Do not start a later phase until the earlier one completed. Reserve an exclusive CPU slot before running the measurements.

## Commands

From the checkout root, in Bash, with the variables above supplied by the operator.

```bash
lab=benchmarks/experiments/core012-scan007
common=(--control "$control" --sdk "$sdk" --feed "$feed" --corpus "$corpus" --work "$work")

python3 -B "$lab/run.py" verify  "${common[@]}" --run-id "$verify_id"
python3 -B "$lab/run.py" profile "${common[@]}" --run-id "$profile_id"
python3 -B "$lab/run.py" pilot   "${common[@]}" --run-id "$pilot_id"
python3 -B "$lab/run.py" matrix  "${common[@]}" --run-id "$matrix_id"
```

Each call creates one new `$work/evidence/<phase>` directory and refuses to replace it. The launcher exports only the required tracked paths, isolates home, temp and NuGet caches, invokes one MSBuild at a time and removes inherited runtime overrides. It retains each command, exit code, stdout, stderr and digests, including failed controls. Each phase validates the streaming input hashes before and after the work. On failure retain the directory, diagnose the mismatch and begin a new series in a different directory. No single slow, failed or unexpected observation can be retried in place.

## What to inspect

* `verify` expects 27 named scenarios per TFM and revision. The original instrumented revision is expected to reject ten cases for specific reasons, an intentionally malformed delivery must be caught by the oracle, and the repaired revision must pass every case. The names and causes in `run.py` are predeclared hypotheses. A disagreement stops the experiment. Inspect the raw observations before drawing conclusions. The 320 unmutated calls per revision and TFM cover two profiles and both suites. For every nonempty split list compare `splits`, `actual` and `launched`. The memory witness logs actual read requests. The irregular file case also checks every fragment of the positional reads including nonzero base position.
* `profile` contains 32 untimed runs, K=4 first, across both TFMs, workloads, suites and all K. Inspect `samples.json` for per-file physical lease lengths, simultaneous peak bytes and counts, outstanding segment slots, read calls, requested and received bytes, payload copies, convergence distances, unused speculative bytes and skipped hashes. The queue includes submitted slots until ordered consumption, even if a worker finished early. Neither a sum of independent memory peaks nor the queue count describes instantaneous running threads.
* K=1 calls the production scanner. Only in diagnostics, a forwarding stream identifies the actual read buffer and the offsets reveal pending-prefix copies. The ArrayPool event listener matches that array to a rent and a return before replaying overlapping leases. Missing or ambiguous evidence stops the phase. K>1 uses the real FileStream positional path with a metered shared pool. The meter serializes only diagnostic rent and return observation. Peak bytes count scanner arrays, excluding result storage and runtime bookkeeping.
* `pilot` checks all 16 cells once without an adoption decision. `matrix` requires ten full blocks and 160 fresh processes. Only plain binaries without the diagnostic symbol can time the workload. Inputs are pre-read after a warm batch. File opens, output array allocation, digest computation and idle wait are outside the timer. The timed interval includes the common start gate, delivery, joins and scanner returns. CPU and allocations are process deltas bracketing the interval. First delivery is measured both at the earliest file and when every file has delivered at least one chunk.
* Each ordered digest is SHA-256 over repeated little-endian 64-bit offset, 32-bit length and 32 raw ID bytes. Every arm must match the corresponding K=1 profile output. A missing LOH snapshot is represented by null if no GC occurred. The LOH number is from the last collection. The process RSS peak also includes startup and warm-up. The idle sample follows a one-second delay without forcing a GC.
* `summary.json` records technical completion and the statistics from the preregistered rules. Inspect both protected workloads and the CPU bound even when wall time improves. No decision follows from a pilot, an incomplete schedule or an isolated throughput increase.
