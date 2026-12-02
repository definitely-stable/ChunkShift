# R1-C.3c.3a — integrated read-only reconciliation observation model

Status: ACCEPTED / OBSERVATION_MODEL_ONLY (#551).
Refs #10 #133 #144. #550 accepted at 6d2ae9d7fc65423d5d06c0452edf426641dde76a; qualified tree 10eddecdad18ca5cdf10135aff7b9e2668d27dc3.
25 applicable workflows PASS; original independent audit #550 comment 7348124104.

## Scope and gate

Bridge native anchor/ledger failure evidence to integrated restart design.
This is a new model-only slice, not permission to reopen the native backend.
Use immutable bounded Read inputs with independently supplied repository and
ledger identities; stable exclusive observation is a modeled precondition.
No OS calls, allocation, bootstrap, Session/worker changes, trusted-current
read, live ACK, recovery, repair, adoption, deletion, publication or power-loss
authority. Do not mount/replay the failed EIO fixture. Production DEFER.

Classify missing/unavailable/unstable observations distinctly. Residual temp
always blocks exact-pair classification; never adopt or delete it. Validate
anchor framing with independent identity; scan entire ledger without passing
observed current as trusted_anchor. Fail closed on size, partial frame,
integrity or semantic history. Compare valid ledger count and prefix tip:
behind, conflicting tip, valid extension, exact observed only. Exact old and
new pairs can be indistinguishable after joint rollback or lost ACK.
All output labels are diagnostic only. No path returns a recovery verdict.

Tests: 3x3 count matrix, 27 observation triples plus unstable controls,
382 partial-frame cuts across two frames, every byte corruption
of a 384-byte ledger and 160-byte anchor, bounded length, checksum-valid
conflict, invalid semantic history, foreign identity, explicit joint
rollback and modeled shapes from accepted process/EIO cases. No claim
of re-executing physical evidence. Existing preflight suite and all applicable
exact-head GitHub-hosted CI gates must pass; no changes to workflow selection.
Next: explicit native stable read-only observation/restart design under
qualified process-only support tier; additional native readback/other fault
gates remain independent before any concrete recovery authority.

Accepted at d668894e2a626faa64b5c7e8d60d72ca67dce71c; 17 applicable workflows PASS, original model logs 59/59 per OS, audit #551 comment 7348398919. Next R1-C.3c.3b.1 process observation only.
