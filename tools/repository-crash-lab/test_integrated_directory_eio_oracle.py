import unittest
from pathlib import Path
from integrated_directory_eio_oracle import trace_witness, NAME, MARKER, checkpoint, result, PACK_BYTES, sha


class IntegratedDirectoryEioTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path("/private/dir")
        p, f, m = str(self.parent), str(self.parent / NAME), str(self.parent / MARKER)
        self.rows = [
            f'1.000001 openat(AT_FDCWD, "{p}", O_RDONLY|O_DIRECTORY|O_CLOEXEC) = 3<{p}>',
            f'1.000002 openat(AT_FDCWD, "{f}", O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC, 0666) = 4<{f}>',
            f'1.000003 fsync(4<{f}>) = 0', f'1.000004 close(4<{f}>) = 0',
            f'1.000005 openat(AT_FDCWD, "{f}", O_RDONLY|O_CLOEXEC) = 4<{f}>',
            f'1.000006 close(4<{f}>) = 0',
            f'1.000007 openat(AT_FDCWD, "{m}", O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC, 0666) = 4<{m}>',
            f'1.000008 close(4<{m}>) = 0',
            f'1.000009 fsync(3<{p}>) = -1 EIO (Input/output error)',
            f'1.000010 close(3<{p}>) = 0',
        ]

    def test_exact_witness(self):
        self.assertEqual(trace_witness(["\n".join(self.rows)], self.parent, True)["directory_fsync_errno"], 5)
        rows = self.rows.copy()
        rows[8] = rows[8].replace("-1 EIO (Input/output error)", "0")
        self.assertEqual(trace_witness(["\n".join(rows)], self.parent, False)["directory_fsync_errno"], 0)

    def test_invalid_witness(self):
        for i in range(len(self.rows)):
            with self.subTest(missing=i), self.assertRaises(ValueError):
                trace_witness(["\n".join(self.rows[:i] + self.rows[i+1:])], self.parent, True)
        for i, before, after in ((8, "EIO", "EROFS"), (8, "3<", "9<"), (2, "= 0", "= -1 EIO (Input/output error)"),
                                  (6, "O_EXCL", "O_TRUNC"), (8, "fsync", "fdatasync")):
            rows = self.rows.copy()
            rows[i] = rows[i].replace(before, after)
            with self.subTest(i=i, after=after), self.assertRaises(ValueError):
                trace_witness(["\n".join(rows)], self.parent, True)
        with self.assertRaises(ValueError):
            trace_witness(["\n".join(self.rows + [self.rows[8].replace("000009", "000011")])], self.parent, True)

    def test_lifecycle(self):
        data = bytes(PACK_BYTES)
        marker = dict(kind="directory-checkpoint", pid=42, path=str(self.parent / NAME),
                      state="Running", attempted="FlushParentDirectory", completed="VerifyClosedObject",
                      owned=True, writer_closed=True, reader_closed=True, parent_owned=True,
                      parent_close_attempted=False, parent_closed=False, source_position=PACK_BYTES,
                      pack_sha256=sha(data))
        checkpoint(marker, data, 42, self.parent / NAME)
        row = dict(kind="integrated-directory-eio", mode="fault", state="ReconciliationRequired",
                   attempted="FlushParentDirectory", completed="VerifyClosedObject", owned=True,
                   writer_closed=True, reader_closed=True, parent_owned=True,
                   parent_close_attempted=True, parent_closed=True, marker_created=True,
                   barrier_completed=False, source_open=True, source_position=PACK_BYTES,
                   pack_sha256=sha(data), operation="fsync", domain="errno", errno=5)
        result(row, data, True)
        for key, value in (("state", "ExperimentalPackPrepared"), ("completed", "FlushParentDirectory"),
                           ("reader_closed", False), ("parent_closed", False), ("errno", 30),
                           ("marker_created", False), ("barrier_completed", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                result(dict(row, **{key: value}), data, True)
