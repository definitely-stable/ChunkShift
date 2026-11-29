import unittest
from directory_eio_oracle import journal_extent, journal_table, mount_policy, worker, syscall_witness


class DirectoryEioOracleTests(unittest.TestCase):
    def setUp(self):
        self.header = "Block size: 4096\nJournal inode: 8\nFilesystem features: has_journal extent\nBlock count: 4096\n"
        self.inode = "Inode: 8 Type: regular Mode: 0600\nSize: 4194304\nEXTENTS:\n(0-1023):1000-2023\n"
        self.path = "/private/dir"
        self.trace = [
            '10.000001 openat(AT_FDCWD, "/private/dir/fault-entry", O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC, 0666) = 3</private/dir/fault-entry>',
            '10.000002 close(3</private/dir/fault-entry>) = 0',
            '10.000003 openat(AT_FDCWD, "/private/dir", O_RDONLY|O_DIRECTORY|O_CLOEXEC) = 4</private/dir>',
            '10.000004 fsync(4</private/dir>) = -1 EIO (Input/output error)',
            '10.000005 close(4</private/dir>) = 0',
        ]
        self.result = dict(kind="native-directory-eio", mode="fault", entry_created=True,
                           state="FailedAfterOpenAttempt", attempted="Flush", completed="ValidateDirectory",
                           owned=True, close_attempted=True, closed=True, operation="fsync", domain="errno", errno=5)

    def test_effective_mount_policy(self):
        effective = "rw\nerrors=remount-ro\ncommit=600\ndata=ordered\n"
        for visible in ("rw,nodev,commit=600", "rw,nodev,errors=remount-ro,commit=600"):
            with self.subTest(visible=visible):
                mount_policy(visible, effective)

    def test_bad_effective_mount_policy_rejected(self):
        effective = "rw\nerrors=remount-ro\ncommit=600\n"
        visible = "rw,nodev,commit=600"
        for bad in ("", effective.replace("errors=remount-ro\n", ""),
                    effective.replace("remount-ro", "panic"),
                    effective.replace("remount-ro", "continue"),
                    effective.replace("remount-ro", "unknown"),
                    effective + "errors=panic\n", effective + "errors=remount-ro\n",
                    effective.replace("600", "5"), effective.replace("commit=600\n", ""),
                    effective + "commit=600\n", effective.replace("rw\n", "ro\n"),
                    effective + "ro\n", effective + "emergency_ro\n", effective + "shutdown\n"):
            with self.subTest(effective=bad), self.assertRaises(ValueError):
                mount_policy(visible, bad)
        for bad in ("ro,commit=600", "rw,ro,commit=600", "rw,commit=5", "rw",
                    "rw,commit=600,errors=panic", "rw,commit=600,errors=continue",
                    "rw,commit=600,errors=remount-ro,errors=continue",
                    "rw,commit=600,commit=600"):
            with self.subTest(visible=bad), self.assertRaises(ValueError):
                mount_policy(bad, effective)

    def test_exact_geometry(self):
        start, count = journal_extent(self.header, self.inode)
        self.assertEqual((start, count), (1000, 1024))
        self.assertEqual(journal_table("7:2", start, count),
                         "0 8000 linear 7:2 0\n8000 8192 error\n16192 16576 linear 7:2 16192")

    def test_bad_journal_rejected(self):
        for inode in (self.inode.replace("Type: regular", "Type: directory"),
                      self.inode.replace("4194304", "4096"), self.inode.replace("1000-2023", "4000-5023"),
                      self.inode.replace("1000-2023", "1000-2022"),
                      self.inode.replace("(0-1023):1000-2023", "(0-511):1-512, (512-1023):2000-2511")):
            with self.subTest(inode=inode), self.assertRaises(ValueError):
                journal_extent(self.header, inode)
        with self.assertRaises(ValueError):
            journal_extent(self.header.replace("Journal inode: 8", "Journal inode: 9"), self.inode)
        with self.assertRaises(ValueError):
            journal_table("/dev/sda", 1000, 1024)

    def test_exact_syscall_and_state(self):
        worker(self.result, True)
        self.assertEqual(syscall_witness(["\n".join(self.trace)], self.path, True),
                         dict(entry_create=True, same_directory_fd=True, fsync_errno=5, close_confirmed=True))

    def test_wrong_trace_rejected(self):
        for rows in (self.trace[1:], self.trace[:-1], self.trace[:3]+self.trace[4:],
                     self.trace[:3]+[self.trace[3].replace("EIO", "EROFS")]+self.trace[4:],
                     self.trace[:3]+[self.trace[3].replace("4<", "5<")]+self.trace[4:],
                     self.trace[:3]+[self.trace[3].replace("fsync", "fdatasync", 1)]+self.trace[4:],
                     self.trace+[self.trace[3].replace("000004", "000006")],
                     [self.trace[0].replace("O_EXCL", "O_TRUNC")]+self.trace[1:]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                syscall_witness(["\n".join(rows)], self.path, True)
        for key, value in (("errno", 30), ("state", "BarrierObserved"), ("closed", False),
                           ("entry_created", False), ("completed", "Flush")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                worker(dict(self.result, **{key: value}), True)


if __name__ == "__main__":
    unittest.main()
