# R1-C.3c.6c.9b.3b — preflushed SQLite journal header sync EIO

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #602 accepted at cafe3370a96b078a95634e1b4964c354c564b080;
72 applicable exact-head workflow IDs PASS; independent original audit
7721469015. Main CI 49449211600, CodeQL 49449211647 and R0 49449211667 PASS.
Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_JOURNAL_HEADER_SYNC_EIO_ONLY.

Original #602 traces on both ABIs show five original-page records at
before-commit (21032 bytes), a sixth record for page 1 after release,
first journal sync, directory sync, 12-byte header write (magic and
record count six), second journal sync, then six DB page writes.
Use unchanged #602 actual protected-ref worker/park protocol, same
DELETE/FULL publication and fresh paired private 16 MiB ext4 fixtures
on GitHub-hosted Linux x64 and ARM64. No injected syscall result, VFS
replacement, backend or old workflow changes.

After parked marker, confirm live tracer/tracee, exact DB/journal fd
and inode/device identity. Normal filesystem-locking linear-to-linear
mapper suspend/load/resume on BOTH lanes, before arming, materializes
delayed allocation. Verify exact allocated ordinary journal offset-zero
extent, stable inode and DB map. Independently parse preflush journal:
zero first 12 bytes, sector 512, nine database pages of 4096, five
distinct page records with original bytes and correct SQLite nonce-based
checksums; no use of journal for recovery. The sixth journal record
must append at offset 21032; only the final 12-byte header write
modifies selected block after preflush. Selectively map exactly that
4 KiB block to error in fault lane. Recheck extent, DB map and ownership
before release. The control remains linear. Preflush is explicit and
limits applicability; not arbitrary journal failure timing.

Require successful first journal sync, successful intervening directory
sync, complete correct 12-byte header pwrite on same journal descriptor,
then actual second journal sync EIO as FIRST target failure before
any database write/sync/truncate or journal unlink. Check exact journal
write layout, small page-number/checksum/header payloads from raw strace,
typed reply SQLITE_IOERR_FSYNC / commit / UNKNOWN, no after-commit
marker, no application retry. Record engine cleanup tail, allow no
inference of successful rollback from it. Positive control must have
both journal syncs successful and actual DB publication with exact
state and journal removal. Earlier error/missed target, changed layout,
ambiguous ownership or cleanup fails, never alternate PASS.

Stronger physical evidence than 9b.3a: independently decode nine
per-page FIEMAP queries at initial/parked/armed/final phases, require
stable nonoverlapping ordinary DB blocks disjoint from journal target.
Archive full initial and final unmounted images per case. Reconstruct
all nine DB pages by raw extent offsets, compare to before DB in fault
case and positive after DB in control. Independently compare selected
journal block to original preflush bytes (fault) or exact new 12-byte
header plus unchanged remainder (control). This is only this fixture's
post-unmount bytes, not a recovery or power-loss claim. Do not mount
after fault, read raw mounted storage, open fault DB via SQLite or
retry. Preserve partial fault image if safely unmounted; restore table
only unmounted; fail closed on ambiguous ownership or transition.

Archive exact-head raw full/park traces, stdout/stderr, complete
preflush journal, inode/FD evidence, mount policies, all raw FIEMAP
buffers, full initial/final ext4 images, standalone before/positive
after DBs, canonical SHA256 inventory, runtime and cleanup. Unit
tests reject malformed journal records, checksum/header mutation,
early/wrong sync failure, wrong FD, early DB write, missing directory
sync, invalid map and physical bytes. Independent original dual ZIP
audit and all applicable exact-head previous gates required.

Expected two-host population: four native cases, two primary EIOs,
two controls, eight 16 MiB images, four preflush journals with 20
parked records, 24 journal records including sixth record per worker,
16 DB map observations (144 individual page queries), eight journal
extent observations. No device persistence, arbitrary journal failure,
directory EIO, post-fault recovery, native lease or production claim.
References: https://www.sqlite.org/atomiccommit.html ;
https://www.sqlite.org/fileformat2.html ; https://docs.kernel.org/filesystems/fiemap.html .
Authority NONE / ACK UNKNOWN / Production DEFER.

## Source-review tightening

Both cases use the second normal live suspend/resume, with only the
replacement table different. Require effective barrier, data=ordered,
errors=remount-ro, commit=600 and no discard/nobarrier at initial,
active, preflush and armed mount checks, before releasing the worker.
Recheck and archive all four policy observations per case. Require a
byte-exact parked raw prefix and validate the first 256 bytes of every
long journal write as printed by strace -s256, plus every complete
small write. Full parked record contents are independently compared
from the captured journal; do not claim hidden trace bytes observed.
