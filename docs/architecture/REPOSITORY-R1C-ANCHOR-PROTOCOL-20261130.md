# R1-C.3b.2 — anchor establishment and uncertain advance (model)

Status: ACCEPTED / MODEL_ONLY (#525). Exact-head d04d2623301b2e9e97f851e6bef7f87df0f8b5a6; run 46320337243 42/42 per OS; six applicable workflows PASS. Refs #10 #133 #144.
#524 accepted at dd9f265fbc549ca9d8ed24b2ce8794e4e9bfa35c, tree f3b40e0671cfd157f6a4a97064d61db98816659a
equals exact qualified 83f5003103307562f8fdf52a60722e2551503687.
Six applicable workflow PASS; R0 model 46304409301, 33/33 each Linux/Windows;
original jobs 141476369102 and 141476368860 reviewed.

## Protocol and explicit authority boundary

The frame hash chain from R1-C.3b does not establish freshness. An independent
authority is modeled as an externally allocated ledger identity, current anchor,
atomic compare-and-advance, and positively fresh read or unavailable. This is an
assumption, not a concrete service, filesystem checkpoint or cryptographic
anti-rollback mechanism. Single serialized writer, stable exclusive namespace.
A virgin allocation is distinct from a missing anchor. Establish genesis only
from positively allocated virgin identity plus empty image; never derive it from
existing bytes or recreate a lost anchor. Bootstrap ACK/lost-before/lost-after
are modeled; no automatic retry. A new independently authorized attempt may
observe current authority, not resume a lost invocation.

For each intent/prepared record:

1. Start only against an exact anchored image.
2. Append exactly one semantically valid frame; ACK abstracts successful write,
   flush and exact closed readback. Model lost-before, partial and lost-after
   effects separately. An unacknowledged append stops the attempt.
3. Recheck exact complete bytes at stable boundary, then compare-and-advance
   authority from old anchor to next count/tip. ACK/lost-before/lost-after.
   Never advance on uncertain append, never blindly retry a CAS.
4. Create only after live intent anchor ACK (and current observation); prepared
   only after acknowledged full preparation, not byte equality. No successful
   preparation acknowledgement after uncertain anchor update.
5. Crash invalidates live phase. A fresh read of the current authority plus
   exact anchored image may yield only the existing read-only verdicts.
   No automatic resume, repair, truncate, delete, adoption or publication.

Ledger and authority may agree on the old or new state, but a valid extension
beyond anchor, ledger behind anchor, partial/corrupt image or unavailable authority
quarantines. Lost-after anchor ACK may leave PREPARED_REVIEW at restart but
never success for the original invocation. The authority does not independently
prove filesystem flush/readback; the writer's modeled ACK is a precondition.

## Joint rollback and backend choice

An intact older ledger+anchor pair is indistinguishable from a genuine old state
without an independent freshness source. The model demonstrates this by scanning
the valid old pair and rejecting the same old image against the current authority.
Joint rollback of all trust sources is outside the guarantee. Do not label a
local checksum/rename/fsync sequence anti-rollback. Initial concrete backend
candidate: a trusted, private, exclusive local Linux ext4 laboratory, process
termination and bounded native error evidence only; no external service required
for the lab, but no trusted-current recovery verdict until authority semantics
are independently established for that support tier. A separately qualified
local anchor may serve crash-consistency under an explicitly limited nonrollback
failure model; hostile rollback needs an independent trusted witness. Windows,
remote, concurrent writers, fencing, ledger rollover and power-loss guarantees
remain separate. Do not make a production availability choice by assumption.

## Tests and next

Nine new methods: three bootstrap outcomes and missing-anchor rejection,
24 append/anchor combinations across intent/prepared, 382 partial-frame cuts,
seven ordered crash cuts, changed image and stale/unavailable CAS, lost
acknowledgement vs live permission, failed preparation, rollback boundary and
invalid CAS. Existing 33 model tests retained. Hosted Linux/Windows exact-head
qualification only. No public API/format/dependency/production code changes.

Next R1-C.3c.1: concrete private ledger append/flush/close/readback capability
with fixed bounded lab framing and separate authority observation seam. Lock
file ownership and error contract first; no anchor promotion, recovery authority
or automatic repair from successful I/O. Then concrete restart/anchor protocol
under selected explicit failure model before commit/CAS publication. Production DEFER.
