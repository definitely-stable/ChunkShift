# R1-C.3c.6c.9b.3c.2 — clean SQLite image remount

Status: IMPLEMENTED / QUALIFICATION PENDING.
Entry #604 accepted at 0c1327cba8181bc21da9bd99570b588bc3c28b65;
74 applicable exact-head workflow IDs PASS, original audit 7809890641
and correction 7809904578. Main CI 50081338249, CodeQL 50081337887,
R0 50081338222 PASS. RFC-0001 §12; refs #10 #11 #133 #139 #144 #147.
Scope SQLITE_CLEAN_IMAGE_REMOUNT_ONLY.

Reproduce the two accepted native fault/control pairs on both hosted
Linux ABIs. Preserve all original unmounted images and native replay
evidence. Independently extract locked clean ext4 namespace and extent
bytes as in #604. No original image is ever mounted. Only a new
test-owned byte-exact clone per source is attached to a fresh loop.
No device-mapper error mapping on clone, no filesystem repair or
raw mounted reads. Bind the clone to the source by complete image bytes,
actual loop backing, capacity and mounted block device identity.

All four sources: attach loop read-only, mount ext4 ro,noload,nodev,
nosuid,noexec,noatime. Require actual blockdev getro, mount identity,
mount options and statvfs read-only. Exact and changed actual backend
reconcile probes, same outcomes as #604. Checked unmount and detach;
archive complete clone image and require byte-for-byte equality to
pre-phase image. Linux ext4 can replay even with ro alone, hence
noload and read-only block layer are both required.

Only db-fault source: separately reattach same verified clone RW with
normal ordered/barrier policy, no fault mapping. Check complete mounted
DB/journal bytes before engine reopen. Allow actual SQLite hot-journal
rollback via unchanged connection and SELECT; no application mutation,
publication or retry. Require previous #604 journal sync, six page
writes with exact visible prefixes, DB sync, unlink, SQL integrity/FK
and all original DB bytes. Checked unmount/detach, archive clone; narrow
ext4 extraction must verify DB bytes, stable DB extents and absent
journal. Reattach recovered clone RO/noload and run exact/changed
reconciliation again; UNKNOWN without error, complete image unchanged.
Clean unmount input only: not an ext4 crash journal replay test.

Record full native source evidence, mount policy and identity before
and after probes, trace and exact replies, full phase images, file-set
bytes, cleanup and canonical SHA256 inventory. Artifact auditor
replays previous native cases, all 6 phase transitions and 11 probes
per host, binds mounted paths to clone and compares whole physical
images; no host action during replay. Shared #604 trace oracle adds
an explicit worker-name allowlist parameter with original default,
no change to prior parsing criteria or workflow. Test negative mount
mode, source, clone, trace worker identity and read-only mutation.
Both hosts and all preceding applicable workflows required; independent
original ZIP audit before acceptance.

Expected per ABI: four native cases, six native images, four isolated
clones, six attachments (five RO, one RW), eleven probes (ten RO,
one engine), six complete post-phase images. Across both: 24 full
16 MiB images, 12 attachments, 22 probes. No filesystem replay of a
dirty volume, power loss, arbitrary recovery, device persistence,
authenticated provenance, native lease or production qualification.
References: https://docs.kernel.org/admin-guide/ext4.html ;
https://www.sqlite.org/lockingv3.html ; https://www.sqlite.org/rescode.html .
Authority NONE / ACK UNKNOWN / Production DEFER.

## Source-review tightening

Bind recorded loop major/minor to Linux dev_t independently of the
platform running the auditor. Require a fresh exclusive clone file,
fsync its bytes before first attachment, and require no existing loop
association before every phase. Add negative controls for wrong device
identity, RO image mutation, unauthorized writable phase, mismatched
input file set and missing journal removal. No earlier acceptance
criteria changed.
