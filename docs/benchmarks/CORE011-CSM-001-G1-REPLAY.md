# Replaying the G1 reader controls

Refs #154 and #152. The historical G1-J qualification contract remains at v1
with decision runs disabled. The v2 and v3 source lists apply only to exploratory
builds. It grants no performance or product verdict. The writer is independent.

## Historical checkout

Use the original PR merge checkout for the lane. The original implementation,
generator, dependencies, tests and v1 evaluations belong together.

| Lane | Actions run | Exact checkout | Unit tests at that revision |
| --- | --- | --- | ---: |
| G1-I | 38248559381 | dba8eaccc42762352e46636810fff41e436a3207 | 16 |
| G1-J1 | 38268324222 | ade97f1ae4e463ac4572a3c6f0eb2d47ad327b87 | 28 |
| G1-J2 | 38272499324 | 20db892228e6f4332a7af550d01b74e43716c8df | 40 |

For example, replay the J2 guard from a full clone in a fresh directory.

```bash
revision=20db892228e6f4332a7af550d01b74e43716c8df
git fetch --no-tags origin "$revision"
git worktree add --detach ../g1-j2-original "$revision"
cd ../g1-j2-original
python3 -m unittest benchmarks/scripts/test_core011_csm_g1j{_contract,1_isolation,2_plan}.py
```

For J1 omit the last module. For I run only
`benchmarks/scripts/test_core011_csm_g1i_caps.py`. Use the historical
workflow at each revision on GitHub-hosted runners for physical calibration.
Use its evaluator with its original artifacts. The synthetic checks alone
cannot reproduce a machine or its measurements.

## Post-#619 control

Runs 52668824081, 52668824029 and 52668824112 checked out
`82ec0db0c54cf6badaa1918fa1b8024af67b9e97` (the #625 merge tree).
Replaying the three commands above there produced 14 failures and one
error for I, then one failure and nine errors each for J1 and J2.
The J2 job stopped in its J1 prerequisite. The reader blob changed from
`ff56ccddaa0efc9970fd0b019e20523d6c2933d6` to
`a3d6c3e3a0704b2a0e161404dea61cd63e24cf17`. Inspect the change with
`git show 614efa0fd3c281f9ec91457e7b1341a1d6aaf3e2 -- src/ChunkShift/Manifest/CsmReader.cs`.
It added three internal getters. The G1-G, G1-H, G1-I and G1-J1
transformations had not changed since the J2 checkout.

[Versioned input list](../../benchmarks/experiments/core011-csm-g1-reader-sources.v2.json)
binds both eager sources and their lazy, hybrid1, hybrid2 and hybrid4
derivatives. Text is read as UTF-8 with universal newlines and hashed
as UTF-8 LF. The control file itself is pinned byte for byte.
The tests remove exactly the new getter block from each derived source
and require the historical digest. They exercise a mutated temporary reader,
altered lane hashes and missing provenance. J1 supplies the same build
checks to J2, J2B and J2C. Later forensic scripts do not compile these
variants. The build records and summaries carry the source-control digest
and checkout, so mixing lanes or substituting an old data set fails.

```bash
python3 -m unittest benchmarks/scripts/test_core011_csm_g1*.py
python3 benchmarks/scripts/core011_csm_g1j_contract.py \
  --contract benchmarks/experiments/core011-csm-g1j-contract.v1.json
```

The same command with `--decision-ready` must still fail. Source identity
and the CSM/CSP byte oracles are separate gates. Changes in the scanner,
verification code or dependencies since the historical builds preclude
reusing the old timings for a new comparison.

## Logical ranges, issue #134

[Version 3](../../benchmarks/experiments/core011-csm-g1-reader-sources.v3.json)
pins the reader with opt-in, transient block digests. The ordinary read path
collects no digests. The previously private entry type is internal so the
session can retain the verified BIDX projection. Its private validator now
takes the concrete list it always receives (CA1859). All five variants
must reverse these exact edits to recover the v2 hashes, then reverse the
three getters to recover the original hashes. The v2 control bytes also
have their own pinned digest. Replays use their original checkout. No
historical timing or qualification result transfers to this reader.
