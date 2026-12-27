import struct
import unittest

from sqlite_db_sync_eio_oracle import BLOCK, SIZE
from sqlite_pack_eio_recovery_oracle import (
    QUALIFICATION, PARK_MARKS, FIEMAP_EXTENTS, FIEMAP_BUF_BYTES,
    phases, expected_reconcile_reply, parse_multi_fiemap, assert_disjoint_from_block,
    verify_remount_record, parse_eio_trace, qualify_eio_trace,
)

D = "/tmp/chunkshift-sqlite-packeio-example/mount/private"
DB = D + "/resource.db"
J = DB + "-journal"


def _mark(p):
    n = len("CS_MARK:" + p + "\n")
    return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'


def _launch(mode):
    return (f'execve("/usr/bin/python", ["/usr/bin/python", "-B", '
            f'"/repo/run_sqlite_pack_eio_recovery.py", "--worker", "{DB}", "{mode}", '
            f'"/out/src.pack", "/out/inspect.json"], 0x1 /* 1 var */) = 0')


def _fiemap(ranges):
    buf = bytearray(FIEMAP_BUF_BYTES)
    struct.pack_into("<QQIIII", buf, 0, 0, 65850, 0, len(ranges), FIEMAP_EXTENTS, 0)
    logical = 0
    for i, (phys, elen) in enumerate(ranges):
        struct.pack_into("<QQQQQIIII", buf, 32 + i * 56, logical, phys, elen, 0, 0, 0, 0, 0, 0)
        logical += elen
    return bytes(buf)


def _publish(mode, fault):
    lines = [
        _launch(mode), _mark("lease-open"),
        f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
        f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
        _mark("lease-acquired"), _mark("pack-verified"), _mark("publish-entry"),
        f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
        _mark("before-begin"), _mark("locked"),
        f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 5<{J}>',
        f'pwrite64(5<{J}>, "j", 4096, 0) = 4096',
        _mark("after-ref"), _mark("after-record"), _mark("before-commit"),
        _mark("released"),
        f'fdatasync(5<{J}>) = 0',
        f'pwrite64(4<{DB}>, "d", 4096, 0) = 4096',
    ]
    if fault:
        lines.append(f'fdatasync(4<{DB}>) = -1 EIO (Input/output error)')
    else:
        lines.extend([
            f'fdatasync(4<{DB}>) = 0',
            f'close(5<{J}>) = 0',
            f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',
            _mark("after-commit"),
        ])
    if fault:
        lines.append(f'close(5<{J}>) = 0')
    lines.extend([f'close(4<{DB}>) = 0', _mark("publish-returned"), f'close(3<{D}>) = 0', _mark("lease-released")])
    return lines


def _recover():
    lines = [
        _launch("engine-recover"), _mark("lease-open"),
        f'openat(AT_FDCWD, "{D}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3<{D}>',
        f'flock(3<{D}>, LOCK_EX|LOCK_NB) = 0',
        _mark("lease-acquired"), _mark("recover-entry"),
        f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 4<{DB}>',
        f'openat(AT_FDCWD, "{J}", O_RDWR|O_CLOEXEC) = 5<{J}>',
        f'fdatasync(5<{J}>) = 0',
    ]
    for pno in (2, 9, 8, 7, 6, 1):
        lines.append(f'pwrite64(4<{DB}>, "x", 4096, {(pno - 1) * BLOCK}) = 4096')
    lines.extend([
        f'fdatasync(4<{DB}>) = 0',
        f'close(5<{J}>) = 0',
        f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',
        f'close(4<{DB}>) = 0',
        _mark("recover-returned"),
        f'close(3<{D}>) = 0',
        _mark("lease-released"),
    ])
    return lines


class Tests(unittest.TestCase):
    def test_fiemap_and_disjointness(self):
        buf = _fiemap([(4096 * 10, 4096 * 8), (4096 * 30, 4096 * 9)])
        ranges = parse_multi_fiemap(buf, 65850)
        self.assertEqual(len(ranges), 2)
        assert_disjoint_from_block(4096 * 5, ranges, "pack")
        with self.assertRaises(AssertionError):
            assert_disjoint_from_block(4096 * 12, ranges, "pack")

    def test_remount_record(self):
        dev = (7 << 8) | 42
        row = dict(
            mode="ro", loop="/dev/loop42", loop_identity="7:42",
            backing="/tmp/chunkshift-sqlite-packeio-remount-x/clone.img",
            mountpoint="/tmp/chunkshift-sqlite-packeio-remount-x/mount",
            device=dev, root_device=dev, source="/dev/loop42", fstype="ext4",
            options="ro,noload,nodev,nosuid,noexec,noatime",
            effective="noload\nerrors=remount-ro\n", block_ro=1, statvfs_ro=True, capacity=SIZE,
        )
        verify_remount_record(row, "initial-ro")
        with self.assertRaises(AssertionError):
            verify_remount_record(dict(row, options="ro,nodev,nosuid,noexec,noatime", effective="errors=remount-ro\n"),
                                  "initial-ro")

    def test_replies_and_phases(self):
        self.assertEqual(QUALIFICATION, "SQLITE_PACK_PUBLICATION_EIO_RECOVERY_ONLY")
        self.assertEqual(phases("control"), ("initial-ro",))
        self.assertEqual(phases("fault"), ("initial-ro", "engine-rw", "final-ro"))
        self.assertEqual(expected_reconcile_reply("fault", "initial-ro", "exact")["sqlite_error"],
                         "SQLITE_READONLY_ROLLBACK")
        self.assertEqual(expected_reconcile_reply("fault", "final-ro", "exact")["sqlite_error"], None)
        self.assertEqual(expected_reconcile_reply("control", "initial-ro", "exact")["status"],
                         "HISTORICAL_COMMIT")

    def test_traces_positive_and_negative(self):
        wc = qualify_eio_trace(parse_eio_trace("\n".join(_publish("publish-control", False)), D, "publish-control"),
                               "publish-control")
        self.assertIsNone(wc["errno"])
        wf = qualify_eio_trace(parse_eio_trace("\n".join(_publish("publish-fault", True)), D, "publish-fault"),
                               "publish-fault")
        self.assertEqual(wf["errno"], "EIO")
        wr = qualify_eio_trace(parse_eio_trace("\n".join(_recover()), D, "engine-recover"), "engine-recover")
        self.assertEqual(wr["db_writes"], 6)
        # Reconcile on hot journal requires RO journal open
        rec_hot = [
            _launch("reconcile-exact"), _mark("entry"),
            f'openat(AT_FDCWD, "{DB}", O_RDONLY|O_CLOEXEC) = 3<{DB}>',
            f'openat(AT_FDCWD, "{J}", O_RDONLY|O_CLOEXEC) = 4<{J}>',
            f'close(4<{J}>) = 0', f'close(3<{DB}>) = 0', _mark("returned"),
        ]
        qualify_eio_trace(parse_eio_trace("\n".join(rec_hot), D, "reconcile-exact"), "reconcile-exact", hot=True)
        # Reject RW journal open on reconcile
        rec_bad = [l.replace(f'"{J}", O_RDONLY|O_CLOEXEC', f'"{J}", O_RDWR|O_CLOEXEC') for l in rec_hot]
        with self.assertRaises(AssertionError):
            qualify_eio_trace(parse_eio_trace("\n".join(rec_bad), D, "reconcile-exact"), "reconcile-exact", hot=True)
        # Reject missing DB sync on recover
        bad_rec = [l for l in _recover() if f"fdatasync(4<{DB}>)" not in l]
        with self.assertRaises(AssertionError):
            qualify_eio_trace(parse_eio_trace("\n".join(bad_rec), D, "engine-recover"), "engine-recover")


if __name__ == "__main__":
    unittest.main()
