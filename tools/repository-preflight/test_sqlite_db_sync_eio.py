import struct
import unittest

from sqlite_db_sync_eio_oracle import (BLOCK,SIZE,PREFIX,extent,tables,trace_events,
    qualify,reply_expected,page_witness)

D="/tmp/chunkshift-sqlite-eio-example/mount/private"
DB=D+"/resource.db"
J=DB+"-journal"


def trace(fault):
    mode="fault" if fault else "control"
    def mark(p):
        n=len("CS_MARK:"+p+"\n")
        return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'
    parked=[f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_db_sync_eio.py", "--worker", "{DB}", "{mode}"], 0x123 /* 10 vars */) = 0',
        mark("entry"),f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 3<{DB}>',
        mark("before-begin"),mark("locked"),
        f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 4<{J}>',
        f'pwrite64(4<{J}>, "x"..., 4096, 512) = 4096',mark("after-ref"),
        mark("after-record"),mark("before-commit")]
    full=parked+[mark("released"),f'fdatasync(4<{J}>) = 0',
        f'pwrite64(3<{DB}>, "x"..., 4096, 0) = 4096',
        f'pwrite64(3<{DB}>, "x"..., 4096, 4096) = 4096',
        f'fdatasync(3<{DB}>) = '+("-1 EIO (Input/output error)" if fault else "0")]
    if fault:
        full += [f'pread64(4<{J}>, "x"..., 4096, 512) = 4096',
                 f'pwrite64(3<{DB}>, "x"..., 4096, 0) = 4096',
                 f'fdatasync(3<{DB}>) = -1 EIO (Input/output error)']
    full += [f'close(4<{J}>) = 0']
    if not fault:
        full += [f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',mark("after-commit")]
    full += [f'close(3<{DB}>) = 0',mark("returned")]
    return parked,full


def verify(parked,full,fault):
    mode="fault" if fault else "control"
    return qualify(trace_events("\n".join(full),D,mode),
                   trace_events("\n".join(parked),D,mode,True),fault)


class Tests(unittest.TestCase):
    def test_extent(self):
        def buf(logical=0,physical=BLOCK*500,length=BLOCK*9,flags=1):
            return struct.pack("<QQIIIIQQQQQIIII",0,BLOCK,0,1,1,0,logical,physical,length,0,0,flags,0,0,0)
        self.assertEqual(extent(buf()),BLOCK*500)
        for bad in (buf(logical=BLOCK),buf(physical=0),buf(length=0),buf(flags=4),
                    buf(physical=SIZE-BLOCK,length=BLOCK)):
            with self.assertRaises(AssertionError):
                extent(bad)
        self.assertEqual(tables("7:8",BLOCK*500)[1].split().count("error"),1)
        for target in (0,1,SIZE,True):
            with self.assertRaises(AssertionError):
                tables("7:8",target)

    def test_paired(self):
        for fault in (False,True):
            row=verify(*trace(fault),fault)
            self.assertEqual(row["errno"],"EIO" if fault else None)
            self.assertEqual(row["subsequent_io_errors"],int(fault))
            self.assertEqual(reply_expected(fault)["status"],"UNKNOWN" if fault else "MODEL_COMMITTED")

    def test_first_error_and_order(self):
        p,f=trace(True)
        dbsync=f'fdatasync(3<{DB}>) = -1 EIO (Input/output error)'
        page=f'pwrite64(3<{DB}>, "x"..., 4096, 0) = 4096'
        journal=f'fdatasync(4<{J}>) = 0'
        variants=[
            [l.replace(dbsync,f'fdatasync(3<{DB}>) = 0') for l in f],
            [l.replace(journal,f'fdatasync(4<{J}>) = -1 EIO (Input/output error)') for l in f],
            [l.replace(page,page.replace("= 4096","= 1")) for l in f],
            [l.replace(page,page.replace(", 0)",", 8192)")) for l in f],
            [l for l in f if l!=journal],
            [l.replace(dbsync,dbsync.replace("EIO","ENOSPC")) for l in f],
            [l.replace(dbsync,dbsync.replace(f"3<{DB}>",f"4<{J}>")) for l in f],
            [l.replace(dbsync,dbsync.replace(f"3<{DB}>","3")) for l in f],
            [l for l in f if "CS_MARK:released" not in l],
            [l for l in f if not l.startswith(f"close(3<{DB}>)")],
            [l.replace("CS_MARK:returned","CS_MARK:after-commit") for l in f],
        ]
        for i,v in enumerate(variants):
            with self.subTest(i=i),self.assertRaises(AssertionError):
                verify(p,v,True)
        early=p[:-1]+[page]+p[-1:]
        with self.assertRaises(AssertionError):
            verify(early,early+f[len(p):],True)

    def test_checkpoint_partial_and_descriptor_controls(self):
        p,f=trace(False)
        parked="\n".join(p)+"\n"
        # Preserve the complete prefix; a blocked stdin read is not a
        # target syscall and cannot manufacture a checkpoint.
        raw=parked+"read(0<pipe:[9]>, "
        self.assertEqual(trace_events(raw,D,"control",True),
                         trace_events(parked,D,"control",True))
        flags=f'fcntl(3<{DB}>, F_GETFD) = 0x1 (flags FD_CLOEXEC)'
        insert=3
        self.assertEqual(verify(p[:insert]+[flags]+p[insert:],
                                f[:insert]+[flags]+f[insert:],False)["errno"],None)
        for bad in (f'dup(3<{DB}>) = 6<{DB}>',
                    f'fcntl(3<{DB}>, F_DUPFD, 6) = 6',
                    f'fcntl(3<{DB}>, F_SETFD, FD_CLOEXEC) = 0x1 (flags FD_CLOEXEC)'):
            with self.subTest(bad=bad),self.assertRaises(AssertionError):
                verify(p[:insert]+[bad]+p[insert:],f[:insert]+[bad]+f[insert:],False)

    def test_physical(self):
        before=b"SQLite format 3\0\x10\x00"+bytes(BLOCK-18)
        after=before[:-1]+b"x"
        page_witness(before,before,None,True)
        page_witness(before,after,after,False)
        with self.assertRaises(AssertionError):
            page_witness(before,after,None,True)
        with self.assertRaises(AssertionError):
            page_witness(before,before,after,False)


if __name__=="__main__":
    unittest.main()
