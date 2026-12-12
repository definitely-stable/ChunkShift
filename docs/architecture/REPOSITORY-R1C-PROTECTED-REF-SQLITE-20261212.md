# R1-C.3c.6c.9b.1 — physical protected-ref SQLite baseline

Status: IMPLEMENTED / QUALIFICATION PENDING. Entry: #598 accepted at
da8d62c4c3fc57a4d083545ae92d92e0e4597b83; main push CI, CodeQL, R0 model
3/3 PASS. Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope: PHYSICAL_PROTECTED_REF_SQLITE_BASELINE_ONLY.

Use a disposable local SQLite database, DELETE journal / synchronous FULL,
one scope, two trusted owners, two activations, two operation IDs, three
symbolic generations. Use separate tables for active resource, grants,
prepared candidates and complete request-bound committed operations.
SQLite is not repository content truth, a global index, or a selected
production dependency. Authenticated owner, trusted controller and
complete immutable view remain assumptions. No actual lease authority.

Require exact canonical typed input, no automatic creation/reset by an
operation, explicit SQL BEGIN IMMEDIATE before state reads, strict schema,
parameterized SQL, owner/epoch/ref/revision predicates, same-transaction
candidate and operation-ID checks. Ref update and operation insertion
share one commit. Activation grant and resource epoch share one commit.
Semantic denials roll back; a storage exception produces UNKNOWN with
observed SQLite error code, not a semantic denial or retry permission.
Historical reconciliation uses a separate read-only connection and exact
request binding; absence is UNKNOWN. A local successful commit status
retains the 9a symbolic label MODEL_COMMITTED, not production ACK.

Frozen plan in protected_ref_plan.py includes normal and negative
admission, same-owner and different-owner activation, distinct ref and
revision checks, candidate parent, two publications in one epoch,
historical binding and absence, non-dispatch, a two-process CAS race,
a held write transaction and independent zero-timeout contender, and
five controlled process terminations (after-ref, after-record,
post-commit publication; after-grant and post-commit activation).
The zero-timeout contender must return SQLITE_BUSY specifically at BEGIN IMMEDIATE after successful configuration, with UNKNOWN rather than CONFLICT. The ordinary race
may have either winner but exactly one commit. Cut markers block the
worker before response; never infer nonexecution from missing response.
No automatic retry. A fresh SQLite open after process death may itself
recover a journal: not a read-only native recovery claim.

Frozen per-host population: 10 scenarios, 63 observations, 64 worker processes, 5 terminations, 1 two-worker CAS race and 1 held-lock control.
Archive exact plan/input, before/after state, process IDs, exit codes,
markers, returned status/configuration, standalone quiescent SQLite backup images per row
and raw pre-recovery DB/journal copies for process cuts. A non-hot journal
may remain after a killed process; do not delete it or treat its presence
as a failed semantic recovery. Record its post-observation presence.
Independent oracle replays every observation and checks separate read-only
SQL projections of snapshots, integrity, exact manifest/population and
nonclaims. Reopen isolated copies of the original crash images with the
same SQLite engine to verify recovery reproducibility; not an independent
journal parser or a power-loss simulation. Linux x64/ARM64 and Windows hosted jobs;
Windows process termination is not POSIX SIGKILL. Logical results must
match, database bytes and race winner need not. Require independent
audit of all three original ZIPs, exact-head applicable CI including
unchanged previous gates, and final base/head check before acceptance.
No production API, format or dependencies change.

SQLite references: https://www.sqlite.org/lang_transaction.html ,
https://www.sqlite.org/pragma.html#pragmasynchronous ,
https://www.sqlite.org/atomiccommit.html . FULL/EXTRA differentiation,
real native I/O faults, power loss, native lease composition, immutable
Pack/Index/Catalog publication and operation-specific recovery remain
separate gates. The 9a joint rollback counterexample remains unchanged;
no physical rollback replacement is required by this baseline.
Authority NONE / ACK UNKNOWN / Production DEFER.
