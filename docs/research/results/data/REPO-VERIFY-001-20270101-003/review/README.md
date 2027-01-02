# REPO-VERIFY-001 · independent review of v3

**2027-01-01 · Local replay confirmed. Keep DEFER for hosted qualification.**
Reviewed `tools/repository-retention-model` at
`8b8c3e062fa66eb50208f4cf967e8f6fdee36002` and the first capture
`REPO-VERIFY-001/RUN-20270101-003-8b8c3e0-linux-x64`.
The raw bytes match the version retained at
`9c42d4594501f0fb2c7d0f14b261b1570231dcd9`. All six definition files
match. The contract snapshot is `d7e707bb3d5eafeef4c721856b4fdc51bd8bb63f`.

- Definition SHA-256 `5086abc67a4c17fc51587aa6b4010c37546ec1231c9dd54ae6769cbebc2ad5f8`
- Raw JSON SHA-256 `5ccf6f19cc41486bb87f0847331c5806fc303cf02d673b39bc334150227af7de`

CPython 3.12.14 and 3.14.10 passed the 18 checker tests and replayed
the v3 record with hash seed 193. The three-snapshot offline driver
also replayed all records and their 10, 14 and 18 tests from a Git-free
archive on CPython 3.14.10.

A separate traversal imported only `machine.py` from the project. It
used a priority queue ordered by path length and full ASCII action
sequence, separate event predicates and independent counts of field
changes. Both interpreters, using seeds 251 and 337 respectively,
reproduced the following results and all recorded coverage counts,
graph digests, shortest witnesses, terminal pairs and failure classes.

| Baseline | States | Checked edges | Named faults detected |
| --- | ---: | ---: | ---: |
| Append and repack | 3,596 | 14,220 | 13 |
| Append and compact | 1,524 | 5,914 | 1 |
| Retirement | 510 | 1,514 | 13 |
| Recovery | 97 | 253 | 18 |
| Lease | 43 | 140 | 15 |
| Protected ref | 39 | 107 | 4 |
| **Total** | **5,809** | **22,148** | **64/64** |

The six separate baselines include 2,858 self-loops. Fault searches
checked 16,882 edges through first failure. Witnesses span 1–9 events
and 48 classes. Field probes total 210,115 attempts, including possible
overlap. The independent count uses observed field domains and changes.
Rejection of those attempts was checked by the project's replay.

## Targeted review

The project oracle now rejects all six earlier review probes at the
altered event. No pending state survives cancellation or close while
busy with a right to finish successfully. Revoked owners keep their
pin until exit. Seven release edges occurred in each of the cancelled,
closing and failed phases. A physical proof mismatch cannot preserve
the live witness. Retirement re-observation cannot inherit grace, and
a stale sibling invalidates publication.

The no-replace loser cannot acquire ownership. Four additional direct
probes rejected a failed move claiming ownership, a failed move losing
its source, a failed return deleting the destination and a successful
return without a restored source. A valid sequence of interruption
after installation, a failed return, successful return and another
interruption did not offer a second return.

A separate reviewer check held each baseline source and event fixed
and substituted every **different** target state reachable through
another event at that same source, deduplicating equal target states.
The project oracle rejected all 75,797 substitutions on both interpreters.
This count is supplementary and may overlap the recorded field probes.

These results address the reviewed gaps under the
[reader lifetime][session] and [local GC][recovery] contracts. The
independent traversal shares the transition generator. The checks
cannot establish completeness of offered actions, cover arbitrary
label edits or prove real-world process, storage or power-loss
behavior. GC assumes atomic rename, stable private names and no
PackId reuse. The stronger managed-ingest receipt protocol remains
separate. No hosted approval or production policy change follows.

[session]: https://github.com/definitely-stable/ChunkShift/blob/d7e707bb3d5eafeef4c721856b4fdc51bd8bb63f/src/ChunkShift.Repository/Verification/VerifiedPackSession.cs#L223-L361
[recovery]: https://github.com/definitely-stable/ChunkShift/blob/d7e707bb3d5eafeef4c721856b4fdc51bd8bb63f/docs/architecture/REPOSITORY-COLLECTION-147.md#L217-L258

## Replay

From the checkout or extracted artifact root, use the standard library only.

```sh
review=docs/research/results/data/REPO-VERIFY-001-20270101-003/review
python3 -I -S -B "$review/graph.py"
python3 -I -S -B "$review/probes.py"
```

The retained review scripts name the exact v3 input, require enabled
assertions and are formatted for reuse. The review graph uses the model
transition generator alone. The substitution script calls both the model
and its event oracle to exercise the latter.
