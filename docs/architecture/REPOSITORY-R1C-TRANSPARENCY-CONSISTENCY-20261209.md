# R1-C.3c.6c.8f — transparency consistency proof qualification

Status: IMPLEMENTED / QUALIFICATION PENDING / TRANSPARENCY_CONSISTENCY_ONLY.
Entry: #593 ACCEPTED at 7e293ea69af5d4abb6629f7a13cd363a31b148d7,
post-merge CI, CodeQL, R0 model 3/3 PASS.
Refs #10 #133 #139 #144; tools only; no persisted format, API or dependency change.

## Scope and design

[RFC 9162 §§2.1.1, 2.1.4](https://www.rfc-editor.org/rfc/rfc9162.html)
defines SHA-256-compatible binary Merkle geometry and consistency proof
verification. [C2SP witness v1.1.0](https://c2sp.org/tlog-witness@v1.1.0)
uses consistency relative to a witness's retained checkpoint. This is a
bounded primitive experiment, not CT, C2SP wire compatibility or a witness
protocol implementation. Retain the accepted external anchor predecessor
chain and quorum contract unchanged; no Merkle root replaces any identity.

Lab leaves hash 0x00 || ASCII domain including NUL || 32-byte scope ||
32-byte synthetic payload; internal nodes hash 0x01 || left || right.
Split at the largest power of two strictly below subtree size. Scope binds
a distinct synthetic log; no claim to authenticate it. Synthetic payloads
are not validated Repository records. Checkpoint = exact scope, size
(1..128), 32-byte root. No empty-tree bootstrap, automatic trust, or
growth beyond lab bounds. Equal-size consistency accepts only identical
roots and empty path. Smaller candidate fails. Strict extension uses
RFC 9162 iterative verification of both roots and exhausts path exactly.
At most eight 32-byte nodes. Strict canonical ASCII JSON <=2048 bytes
with exact keys/types, lowercase fixed-width hex, bounded array; reject
duplicate keys, numeric aliases, extra nodes and noncanonical bytes.
A separately supplied exact retained checkpoint is mandatory. A request
cannot nominate its own trust anchor. Proof verification does not
authenticate the new checkpoint, establish latest state, validate leaf
semantics, enforce CAS or establish storage durability.

## Frozen experiment

Two deterministic 128-payload corpora: one distinct and one repeating
payloads in a separate scope. Independent bottom-up frontier oracle
retains interval nodes, merges equal-size peaks then folds right fringe.
An iterative interval walk produces sibling path independently of the
candidate recursive generator. No candidate imports in oracle.
Compare all 256 prefix roots and all 16,512 ordered size pairs per host,
including 256 equal-size pairs. Real verifier processes full canonical
request for each. Compare exact ordered paths, not only verifier verdicts.

For each corpus and twelve predeclared geometries (1,2), (1,128), (2,3),
(3,4), (3,5), (7,8), (8,9), (31,65), (63,64), (64,65), (65,127),
(127,128), deny truncated/extra paths, single-bit mutation of every
node, reordered paths when different, modified new root, foreign scope
and substituted old root. Deny malformed/oversize JSON, duplicate keys,
unexpected fields, bool/float/zero/negative/oversize size, wrong digest
types/extent/case, excessive nodes, equal-size fork, nonempty equal path,
rollback and changed-prefix extension. Retained size 64 denies an
otherwise valid size16->32 proof; if the independently supplied trusted
floor itself is rolled back to 16, the proof accepts. Two explicit
joint-rollback counterexamples; no global freshness claim. The proof
for size 1->3 may verify for a claimed size 4 with the same root/path:
the right sibling is an opaque hash and the path geometry is identical.
Archive one such size-alias counterexample per corpus; this does not
prove the existence of a genuine four-leaf history. A future witness
must authenticate the complete candidate scope/size/root and must not
infer leaf cardinality or semantic validity from consistency alone.
Also test a wrong retained root supplied consistently in the trusted
argument and request for every selected geometry; Merkle reconstruction,
not merely request binding, must deny.

Evidence: full request bytes as hex, trusted checkpoint, exact
expected/actual verdict and nonauthority on every row; both leaf
inventories and all roots; summary and SHA-256 manifest. Preserve
partial rows on failure; no summary or manifest until gates pass.
Positive count per host 16,516 (16,512 pairs + 2 joint-rollback +
2 size-alias counterexamples). Exactly 314 denied rows per host: 144
fixed geometry negatives, 106 single-node bit flips, 16 reordered paths,
48 fixed wire/semantic negatives. Total 16,830 observations. Verify exact geometry and frozen per-label counts;
independent audit of both original ZIPs reconstructs leaves, roots,
paths, negative mutations, retained checkpoints and all verdicts
without candidate imports.

## Acceptance and nonclaims

Exact-head GitHub-hosted Linux x64 and ARM64, all previous applicable
workflows required unchanged, independent original dual ZIP audit.
No product code, new dependencies, publication or security promotion.
Authority NONE / ACK UNKNOWN / Production DEFER. No signing, quorum
composition, atomic durable witness, trusted time, distributed consensus,
independent physical/admin domains or resource-side fencing. Next
candidate: stateful witness admission (separate CAS, persist-before-sign,
ambiguous outcome and rollback gates), not automatic production adoption.
