import struct
import unittest

from sqlite_ext4_journal_eio_oracle import (
    BLOCK, SIZE, SECTOR, RECORD, HEADER, JBD2_MAGIC, JOURNAL_BLOCKS,
    validate_ext4_journal_extents, ext4_journal_extents, ext4_journal_table,
    ext4_journal_bytes, disjoint_from_ext4_journal, superblock_state,
    qualify_ext4_journal, physical_ext4_witness, normalize_table,
)
from sqlite_journal_sync_eio_oracle import checksum

D = "/tmp/chunkshift-sqlite-eio-ext4j-example/mount/private"
DB = D + "/resource.db"
J = DB + "-journal"
NONCE = 0x12345678
PAGES = [2, 9, 8, 7, 6]
BEFORE = b"SQLite format 3\0\x10\x00" + bytes(BLOCK - 18) + b"".join(bytes([p]) * BLOCK for p in range(2, 10))
AFTER = bytes([BEFORE[0] ^ 1]) + BEFORE[1:]


def record(n):
    page = BEFORE[(n - 1) * BLOCK:n * BLOCK]
    return n.to_bytes(4, "big") + page + checksum(NONCE, page).to_bytes(4, "big")


JOURNAL = bytes(12) + struct.pack(">IIII", NONCE, 9, 512, 4096) + bytes(SECTOR - 28) + b"".join(record(n) for n in PAGES)

DUMPE2FS = """Block size:               4096
Block count:              4096
Journal inode:            8
Filesystem features:      has_journal ext_attr resize_inode dir_index filetype extent 64bit flex_bg sparse_super large_file huge_file dir_nlink extra_isize metadata_csum
"""
DEBUGFS = """Inode: 8   Type: regular    Mode:  0600   Flags: 0x80000
Size: 4194304
EXTENTS:
(0-511):1000-1511, (512-1023):2000-2511
"""


def trace(fault, first_errno="EIO", with_erofs_unlink=True):
    mode = "fault" if fault else "control"

    def mark(p):
        n = len("CS_MARK:" + p + "\n")
        return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'

    def pwrite(fd, path, data, offset):
        payload = '"' + "".join("\\%03o" % b for b in data[:256]) + '"'
        if len(data) > 256:
            payload += "..."
        return f"pwrite64({fd}<{path}>, {payload}, {len(data)}, {offset}) = {len(data)}"

    def writes(n, index):
        off = SECTOR + index * RECORD
        data = record(n)
        return [pwrite(4, J, data[:4], off), pwrite(4, J, data[4:-4], off + 4),
                pwrite(4, J, data[-4:], off + 4 + BLOCK)]

    p = [
        f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_db_sync_eio.py", "--worker", "{DB}", "{mode}"], 0x123 /* 10 vars */) = 0',
        mark("entry"),
        f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 3<{DB}>',
        mark("before-begin"),
        mark("locked"),
        f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 4<{J}>',
        pwrite(4, J, JOURNAL[:SECTOR], 0),
        *writes(PAGES[0], 0),
        mark("after-ref"),
    ]
    for i, n in enumerate(PAGES[1:], 1):
        p.extend(writes(n, i))
    p.extend((mark("after-record"), mark("before-commit")))
    f = p + [mark("released"), *writes(1, 5)]
    if fault:
        f.append(f"fdatasync(4<{J}>) = -1 {first_errno} (Injected error)")
        f.append(f"close(4<{J}>) = 0")
        if with_erofs_unlink:
            f.append(f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = -1 EROFS (Read-only file system)')
        f.extend((f"close(3<{DB}>) = 0", mark("returned")))
    else:
        f.extend((
            f"fdatasync(4<{J}>) = 0",
            f'openat(AT_FDCWD, "{D}", O_RDONLY|O_CLOEXEC) = 5<{D}>',
            f"fdatasync(5<{D}>) = 0",
            f"close(5<{D}>) = 0",
            pwrite(4, J, HEADER, 0),
            f"fdatasync(4<{J}>) = 0",
        ))
        for n in sorted(PAGES + [1]):
            f.append(pwrite(3, DB, bytes(BLOCK), (n - 1) * BLOCK))
        f.extend((
            f"fdatasync(3<{DB}>) = 0",
            f"close(4<{J}>) = 0",
            f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',
            mark("after-commit"),
            f"close(3<{DB}>) = 0",
            mark("returned"),
        ))
    return p, f


def verify(p, f, fault):
    return qualify_ext4_journal("\n".join(f), "\n".join(p), D, "fault" if fault else "control", JOURNAL, BEFORE)


class Tests(unittest.TestCase):
    def test_extents_and_table(self):
        extents = ext4_journal_extents(DUMPE2FS, DEBUGFS)
        self.assertEqual(extents, [(0, 1000, 512), (512, 2000, 512)])
        tbl = ext4_journal_table("7:5", extents)
        self.assertEqual(
            normalize_table(tbl),
            f"0 8000 linear 7:5 0 8000 4096 error 12096 3904 linear 7:5 12096 16000 4096 error 20096 {SIZE // 512 - 20096} linear 7:5 20096",
        )
        # Adjacent extents coalesce into one error span.
        adj = [(0, 1000, 512), (512, 1512, 512)]
        self.assertEqual(
            normalize_table(ext4_journal_table("7:5", adj)),
            f"0 8000 linear 7:5 0 8000 8192 error 16192 {SIZE // 512 - 16192} linear 7:5 16192",
        )
        disjoint_from_ext4_journal([500 * BLOCK, 1600 * BLOCK], extents)
        with self.assertRaises(AssertionError):
            disjoint_from_ext4_journal([1000 * BLOCK], extents)
        with self.assertRaises(AssertionError):
            validate_ext4_journal_extents([(0, 1000, 500)])
        with self.assertRaises(AssertionError):
            validate_ext4_journal_extents([(0, 1000, 512), (512, 1500, 512)])
        with self.assertRaises(AssertionError):
            ext4_journal_extents(DUMPE2FS.replace("has_journal", "sparse_super"), DEBUGFS)
        with self.assertRaises(AssertionError):
            ext4_journal_extents(DUMPE2FS, DEBUGFS.replace("4194304", "2097152"))

    def test_pair_and_tail(self):
        c = verify(*trace(False), False)
        self.assertIsNone(c["errno"])
        self.assertEqual(c["db_writes_total"], 6)
        self.assertFalse(c["post_abort_erofs"])
        ft = verify(*trace(True), True)
        self.assertEqual(ft["errno"], "EIO")
        self.assertEqual(ft["directory_syncs_before_fault"], 0)
        self.assertEqual(ft["db_writes_total"], 0)
        self.assertTrue(ft["post_abort_erofs"])
        self.assertEqual(ft["subsequent_io_errors"], 1)

    def test_fault_negatives(self):
        p, f = trace(True)
        fail = f"fdatasync(4<{J}>) = -1 EIO (Injected error)"
        idx = f.index(fail)
        sixth = next(l for l in f if l.startswith(f"pwrite64(4<{J}>") and l.endswith(", 4096, 21036) = 4096"))
        variants = [
            verify_args for verify_args in [
                (p, trace(True, first_errno="EROFS")[1]),
                (p, trace(True, with_erofs_unlink=False)[1]),
                (p, f[:idx] + [f'openat(AT_FDCWD, "{D}", O_RDONLY|O_CLOEXEC) = 5<{D}>', f"fdatasync(5<{D}>) = 0", f"close(5<{D}>) = 0"] + f[idx:]),
                (p, f[:idx] + [f'pwrite64(4<{J}>, "\\331\\325\\005\\371\\040\\241\\143\\327\\000\\000\\000\\006", 12, 0) = 12'] + f[idx:]),
                (p, f[:idx] + [f'pwrite64(3<{DB}>, "x"..., 4096, 0) = 4096'] + f[idx:]),
                (p, f[:idx + 1] + [f'pwrite64(3<{DB}>, "x"..., 4096, 0) = 4096'] + f[idx + 1:]),
                (p, [l for l in f if l != sixth]),
                (p, [l.replace("CS_MARK:returned", "CS_MARK:after-commit") for l in f]),
                (p[:-1], f),
            ]
        ]
        for i, (bad_p, bad_f) in enumerate(variants):
            with self.subTest(i=i), self.assertRaises(AssertionError):
                verify(bad_p, bad_f, True)

    def test_physical_ext4_witness(self):
        extents = [(0, 1000, JOURNAL_BLOCKS)]
        offsets = [BLOCK * (500 + i) for i in range(9)]
        img = bytearray(SIZE)
        struct.pack_into("<HH", img, 1024 + 56, 0xef53, 1)
        for i, x in enumerate(offsets):
            img[x:x + BLOCK] = AFTER[i * BLOCK:(i + 1) * BLOCK]
        img[1000 * BLOCK:1000 * BLOCK + 4] = JBD2_MAGIC
        self.assertEqual(superblock_state(img), 1)
        w = physical_ext4_witness(img, offsets, extents, BEFORE, AFTER, False)
        self.assertEqual(w["superblock_state"], 1)
        self.assertFalse(w["db_equals_before"])
        with self.assertRaises(AssertionError):
            physical_ext4_witness(img, offsets, extents, BEFORE, None, True)

        fimg = bytearray(SIZE)
        struct.pack_into("<HH", fimg, 1024 + 56, 0xef53, 3)
        for i, x in enumerate(offsets):
            fimg[x:x + BLOCK] = BEFORE[i * BLOCK:(i + 1) * BLOCK]
        fimg[1000 * BLOCK:1000 * BLOCK + 4] = JBD2_MAGIC
        fw = physical_ext4_witness(fimg, offsets, extents, BEFORE, None, True)
        self.assertEqual(fw["superblock_state"], 3)
        self.assertTrue(fw["db_equals_before"])
        struct.pack_into("<H", fimg, 1024 + 58, 2)
        self.assertEqual(physical_ext4_witness(fimg, offsets, extents, BEFORE, None, True)["superblock_state"], 2)
        with self.assertRaises(AssertionError):
            physical_ext4_witness(fimg, offsets, extents, BEFORE, AFTER, False)
        fimg[1000 * BLOCK] ^= 1
        with self.assertRaises(AssertionError):
            physical_ext4_witness(fimg, offsets, extents, BEFORE, None, True)
        fimg[1000 * BLOCK] ^= 1
        fimg[offsets[0]] ^= 1
        with self.assertRaises(AssertionError):
            physical_ext4_witness(fimg, offsets, extents, BEFORE, None, True)
        with self.assertRaises(AssertionError):
            ext4_journal_bytes(img[:-1], extents)


if __name__ == "__main__":
    unittest.main()
