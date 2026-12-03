# R1-C.3c.4b.5a — bounded integrated Pack instability

Status: ACCEPTED / INTEGRATED_PACK_INSTABILITY_ONLY (#565).
Refs #10 #133 #144. #564 accepted at daf60e177474d492d312c459fdfa79a67c839acc.
Five cases per SHA-256/BLAKE3 and hosted Linux x64/ARM64 (20 total):
control, in-place valid PackId byte flip, identical bytes replacement,
different valid PackId replacement, removal. The opaque PackId is not
content-derived; alternate fixture independently checked and actually
verified. Exact old Anchor/Ledger bindings remain unchanged. No ABA claim.
Use existing owned writable ext4 runner, shared checkpoint supervisor and
strict FD lifecycle. Intentionally noncooperating supervisor mutates only
test-owned fixture after complete first snapshot and before second listing,
while observer holds advisory lease. Do not equate advisory flock with
protection against external writers. Replacement created before rename
so cannot reuse live inode. Fsync changed files and affected directories.
Independent physical before/changed/after capture in separate namespace;
exact transition bytes and inode, unchanged history, exact changed-to-after
metadata/bytes, no unexpected names. Checkpoint and release inventory must
contain no old or new member FD; same directory lease and pipes, blocked
contenders, cold cache for present post-mutation files.
First actual verifier and retained reread/EOF succeed. Second fresh verifier
and retained reread/EOF succeed for valid Pack, or exact ENOENT with no
second verifier for removal. A separate bounded diagnostic receipt of the
actual second snapshot bytes (length/digest/inode) is checked against the
physical transition; it is not an exported observation or publication.
Exact stability comparison refusal (not verifier failure), no normal
observer output or snapshot export, checked closes, final acquired contender.
Control must complete both original snapshots with EXACT_REVIEW. Synthetic
wrong transition, wrong diagnostic, wrong missing/present phase and exit
controls. Previous exact-head gates and independent ZIP audit mandatory.
Out of scope: absent-to-present, within-verifier instability, transient ABA,
power loss, recovery/publication. No production changes. Production DEFER.

Accepted #565 at ee5e9ab9d790eba63f634d5e207f18d3f113722e, qualified tree
538facfe9e22bd00560d4402b3aa39c99eb58a5a; 38 applicable workflows PASS,
independent audit 7384044418, final acceptance 7388074236.
Next bounded absent-to-present Pack appearance. Production DEFER.
