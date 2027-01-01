# CORE012 engineering archive

This branch preserves the research state of [#631](https://github.com/definitely-stable/ChunkShift/pull/631),
its campaign controller [#633](https://github.com/definitely-stable/ChunkShift/pull/633)
and the original independent writer branch [#636](https://github.com/definitely-stable/ChunkShift/pull/636).
Its first parent is `d48b7cf`. All other parents preserve historical checkouts.
Outside this directory the tree is exactly the first parent's tree.
Do not merge this archival commit into a product or release branch.

- [sources.tsv](sources.tsv) fixes the three review heads and ten checkouts
  used by the experiments, including the writer 550 and 812 source and wrapper.
  Inspect an alternate tree with `git show <sha>:<path>`. The campaign controller
  has its own version of `.github/workflows/core012-consumers.yml`.
- [paths.tsv](paths.tsv) records all 148 paths from the research delta since
  `4a7ffea`, their original blob identities, the comparison at
  `6d18b2e56add39172a991db540f1ae62b8e607c0` and the intended destination.
  A destination identifies responsibility. It does not assert that a PR was
  merged. The superseding verifier and multi-target checks stay on main.
- [SHA256SUMS](SHA256SUMS) covers all seven original ZIPs, including writer 550
  (CSV evidence) and six grouped datasets. The latter have 49 jobs.
  The original [reports](../..) and [data](../../core012) retain the
  decisions and machine conditions of the actual runs. The historical
  reader and writer studies answer different questions.

Use a full, single-branch clone to verify reachability. From its root run

```sh
here=docs/research/results/data/CORE012-20261230
python3.14 -B "$here/verify.py"
python3.14 -B "$here/verify.py" --repeat
for path in benchmarks/core012 tools/csp-fixtures tools/release-compat
do
    python3.14 -B -m unittest discover -s "$path" || exit 1
done
```

The default pass checks Git objects, file coverage, member integrity and
archive hashes without replaying old binaries. The second pass recomputes
the summaries from recorded samples with the preserved evaluator. The
January 1 replay succeeded for all 49 jobs. The three historical unit
suites passed 32, 11 and 2 tests. A replay provides no new performance
measurements and grants no new promotion decision. Historical workflows
and pinned environments are evidence only. Use separate reviewed changes
for active consumers, toolchains and experiments.
