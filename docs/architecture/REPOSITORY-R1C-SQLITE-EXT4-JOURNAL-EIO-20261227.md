# R1-C.3c.6c.9b.3d — native SQLite ext4 journal barrier EIO

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #605 accepted at 63c2a58de9a12766a2cf285293a1bd634f6cd610;
75 applicable exact-head workflow IDs PASS, original dual ZIP audit
8104324021. Main CI 52015120517, CodeQL 52015120470, R0 52015120509
all PASS. Refs #10 #11 #133 #139 #144 #147, RFC-0001 §12.
Scope SQLITE_EXT4_JOURNAL_BARRIER_EIO_ONLY.

Prior slices qualified selective EIO on a database data page (9b.3a),
selective EIO on a preflushed SQLite rollback-journal header sync
(9b.3b), restored file-set reconciliation (9b.3c.1), and clean-image
remount (9b.3c.2). This gate tests the filesystem-journal layer itself:
real ext4 internal journal (`inode <8>`) barrier EIO with
`errors=remount-ro` during a preflushed SQLite `DELETE/FULL` commit on
GitHub-hosted Linux x64 and ARM64. No production source, API, VFS
replacement, injected syscall result, prior runner or workflow changes.

Use the unchanged #602 worker (`run_sqlite_db_sync_eio.py --worker`)
and `protected_ref_sqlite.py` (`DELETE/FULL`). Format fresh paired
16 MiB ext4 loop/UUID-bound mapper fixtures (`-b 4096 -m 0 -J size=4
-O ^fast_commit -e remount-ro -E lazy_itable_init=0,lazy_journal_init=0`).
After initial setup and clean checked unmount, archive `initial.img`,
inspect ext4 internal journal `inode <8>` only while unmounted via
`dumpe2fs -h` and `debugfs -R "stat <8>"`, verify jbd2 magic
`c03b3998`, and verify all nine DB blocks are disjoint from the
internal journal extents.

Remount linear, park the traced worker at `CS_MARK:before-commit`
(five original-page rollback-journal records, zero 12-byte header), and
execute an identical linear-to-linear `switch_live` preflush on both
`control` and `fault` lanes. Verify `parked-journal.bin`, all nine DB
FIEMAP queries, and rollback-journal offset-zero extent disjoint from
both DB blocks and `inode <8>`. Run the second normal `switch_live`
replacing the internal journal `inode <8>` extents with `dm-error` on
`fault` (keeping DB and rollback-journal data blocks linear) while
`control` stays linear. Reverify mount policy (`barrier`,
`data=ordered`, `errors=remount-ro`, `commit=600`, no
`discard`/`nobarrier`) and inode/FD bindings before releasing the
worker.

On `fault`, the worker appends the sixth rollback-journal record
(extending `resource.db-journal` from 21032 to 25136 B, requiring new
extent and `i_size` metadata commit), then the first `fsync`/`fdatasync`
on `journal_fd` must fail with real kernel `EIO` as the FIRST target
error before any directory sync, 12-byte header write, second journal
sync, or DB write. Kernel `errors=remount-ro` marks the superblock
read-only (evidenced by post-abort `unlink(..., EROFS)` in the raw trace
and `s_state & 0x2 != 0` in the unmounted superblock, while `findmnt`
VFS mount options are recorded as observed). SQLite must return
`SQLITE_IOERR_FSYNC / commit / UNKNOWN`, with no `after-commit` marker,
no DB writes/syncs/truncates anywhere in the trace, and no application
retry. The unmounted `fault/unmounted.img` must record ext4 superblock
error state (`s_state & 0x2 != 0`), preserve all nine reconstructed DB
pages byte-for-byte equal to `before.db`, and retain jbd2 magic. Never
mount, replay, repair, or open the fault DB via SQLite after the fault;
restore the linear table only after checked unmount.

On `control`, require the full positive commit (`1st journal sync 0`,
`directory sync 0`, 12-byte header write, `2nd journal sync 0`, six DB
writes, `DB sync 0`, journal unlink, `after-commit`), `rw` unmount,
`s_state == 1`, all nine DB pages equal `after.db`, independent SQL
state equal to target, and no rollback journal present.

Expected two-host population: 4 native cases (2 fault, 2 control),
8 full 16 MiB ext4 images (`initial.img` + `unmounted.img`),
8 4 MiB ext4 journal dumps (`before`/`after`), 16 DB map observations
(144 page FIEMAP queries), 8 rollback-journal extent observations,
20 parked journal records. Require exact-head hosted CI and independent
original dual ZIP audit before acceptance.

No dirty ext4 journal replay/remount, filesystem repair, arbitrary
directory EIO timing, device persistence, power loss, native lease,
authenticated provenance or production qualification.
References: https://www.sqlite.org/atomiccommit.html ;
https://docs.kernel.org/filesystems/ext4/journal.html ;
https://www.sqlite.org/rescode.html .
Authority NONE / ACK UNKNOWN / Production DEFER.

## Hosted failure correction (run 52016520303)

Initial HEAD `d3c00d667c07d5e31a5e58057e9189656ec8b029` failed both lanes
at `unexpected final mount mode`. Diagnostic artifacts retained:
x64 `17938987491` (`238987` B,
`sha256:391259858ce6ef48957be936cb80dba790feaa6652e2a17a11d4292f89e0268d`)
and ARM64 `17938871950` (`238528` B,
`sha256:bb6c973c197bb437c56502aba399c11131abce013dfc8fbff02981e9a9d11daa`).
On both ABIs `control` completed cleanly, and `fault` triggered real
`fdatasync(journal_fd) = -1 EIO`, post-abort `unlinkat(journal) = -1 EROFS`,
`SQLITE_IOERR_FSYNC / commit / UNKNOWN`, `s_state = 3`
(`EXT4_VALID_FS | EXT4_ERROR_FS`), intact `before.db`, and retained jbd2
magic, while `findmnt` mount-entry options remained `rw` because ext4
`errors=remount-ro` sets superblock read-only state rather than VFS
`MNT_READONLY`.

Updated checks record actual `unmount_options` (`rw` still required on
`control`; unambiguous `ro`/`rw` required on both) and strictly require
post-abort `unlink(..., EROFS)` alongside `s_state & 2 != 0` on `fault`.
No safety or physical invariant is weakened. Failed artifacts are not
acceptance evidence; fresh exact-head hosted qualification is required.
