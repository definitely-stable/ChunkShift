# R1-C.3c.4b.5d — retained Pack namespace detachment

Status: ACCEPTED / INTEGRATED_PACK_RETAINED_NAMESPACE_ONLY (#568).
Refs #10 #133 #144. #567 accepted at 5f6c856f62080c495d843df8e8ad60e7dea1b3bc.
Four cases per suite and hosted architecture (16 observations):
control, identical bytes replacement, different valid PackId replacement,
unlink. Same owned writable ext4, retained checkpoint after first successful
verifier exit, before original retained reread. Only noncooperating
test supervisor modifies the private fixture. Replacement created before
rename; original inode still live, nlink becomes zero. Exact independent
before/changed/after physical capture and unchanged history.
At release actual original /proc tracee FD link must be deleted, same inode,
same mount and zero nlink, no aliases or replacement FD. Supervisor
temporarily opens only verified proc FD (not pathname), captures all old
bytes and EOF, verifies metadata and evicts/mincore checks its 17 pages
separately from current pathname. Supervisor copy closed before release.
Original raw strace preserved. Strict projection admits only exact
deleted tag on root lseek/read/read/read/close after release; no other
operations, aliases, wrong task, regular pathname substitution, or extra
opens. Then previous strict FD lifecycle runs on projection; full verifier
reads original bytes and retained reread original prefix/tail/EOF; checked
close, exact Pack changed during verification refusal before second
snapshot, no exports. Control unchanged; exact review. Unlink and
replacement expected to change original stamp via nlink; does not isolate
pathname comparison or digest-only guard. Prior strict gates unchanged by
default. Synthetic projection, incorrect tag, pipe, operation, tail/EOF
controls; compile all Python sources on hosted CI. Independent original
ZIP audit mandatory. No ABA, arbitrary external writer or power-loss
proof. Production unchanged. Production DEFER.

Accepted at 1e1a6ec7b54a60a8a6b9e3111ab30b56c788889e; 41 applicable workflows PASS; original audit #568 comment 7398505391.
