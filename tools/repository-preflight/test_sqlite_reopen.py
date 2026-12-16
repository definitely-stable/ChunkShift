import unittest

from sqlite_reopen_oracle import (DB,J,B,SIZE,Image,admission,digest,expected_reply,
    io_trace,qualify_trace,journal_records,canonical,negative_cases,cross_source_negatives)
from sqlite_journal_sync_eio_oracle import MAGIC,checksum

D="/tmp/chunkshift-reopen-example"
P=D+"/"+DB
JP=D+"/"+J


class Tests(unittest.TestCase):
    def test_provenance(self):
        files={DB:b"db",J:b"journal"}
        origin=dict(source="db-fault",image_sha256="a"*64,files={
            k:dict(size=len(v),sha256=digest(v)) for k,v in files.items()})
        admission(origin,origin,files)
        for other,payload in ((dict(origin,source="journal-fault"),files),
            (origin,{DB:b"db"}),(origin,dict(files,**{J:b"journam"})),
            (origin,dict(files,unexpected=b"x"))):
            with self.assertRaises(AssertionError):
                admission(origin,other,payload)

    def test_cross_source(self):
        def origin(label,files):
            return dict(source=label,image_sha256=digest(label.encode()),files={
                k:dict(size=len(v),sha256=digest(v)) for k,v in files.items()})
        hot={DB:b"before",J:b"journal"}
        control={DB:b"after"}
        cold={DB:b"before"}
        ho=origin("db-fault",hot)
        co=origin("db-control",control)
        jo=origin("journal-fault",cold)
        self.assertEqual(len(negative_cases(ho,hot)),6)
        self.assertEqual(len(cross_source_negatives(ho,hot,co,control,jo,cold)),3)

    def test_reply(self):
        self.assertEqual(expected_reply("db-fault","ro","exact")["sqlite_error"],"SQLITE_READONLY_ROLLBACK")
        self.assertEqual(expected_reply("db-fault","recovered","exact")["status"],"UNKNOWN")
        self.assertEqual(expected_reply("journal-fault","ro","exact")["status"],"UNKNOWN")
        self.assertEqual(expected_reply("db-control","ro","exact")["status"],"HISTORICAL_COMMIT")
        self.assertEqual(expected_reply("journal-control","ro","changed")["status"],"BINDING_CONFLICT")

    def test_journal(self):
        import struct
        before=b"SQLite format 3\0\x10\x00"+bytes(B-18)+b"".join(bytes([n])*B for n in range(2,10))
        nonce=37
        data=MAGIC+b"\0\0\0\x06"+struct.pack(">IIII",nonce,9,512,B)+bytes(512-28)
        for n in (2,9,8,7,6,1):
            page=before[(n-1)*B:n*B]
            data+=n.to_bytes(4,"big")+page+checksum(nonce,page).to_bytes(4,"big")
        self.assertEqual(journal_records(data,before),[2,9,8,7,6,1])
        for bad in (data[:-1],bytes([0])+data[1:],data[:-1]+bytes([data[-1]^1])):
            with self.assertRaises(AssertionError):
                journal_records(bad,before)
        with self.assertRaises(AssertionError):
            Image(bytes(SIZE))

    def test_trace(self):
        def marker(s):
            n=len("CS_REOPEN:"+s+"\n")
            return f'write(1<pipe:[1]>, "CS_REOPEN:{s}\\n", {n}) = {n}'
        def lines(probe):
            return [f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_reopen.py", "--worker", "{P}", "{probe}", "exact"], 0x123 /* 10 vars */) = 0',
                marker("entry"),f'openat(AT_FDCWD, "{P}", '+("O_RDWR" if probe=="recover" else "O_RDONLY")+f'|O_CLOEXEC) = 3<{P}>',
                f'openat(AT_FDCWD, "{JP}", O_RDONLY|O_CLOEXEC) = 4<{JP}>']
        tail=[f'close(4<{JP}>) = 0',f'close(3<{P}>) = 0',marker("returned")]
        ro=lines("ro")+tail
        self.assertEqual(qualify_trace(io_trace("\n".join(ro),D,"ro","exact"),"ro",True)["db_writes"],0)
        before=b"x"*(9*B)
        payload="x"*256
        writes=[f'pwrite64(3<{P}>, "{payload}"..., 4096, {(n-1)*B}) = 4096' for n in (2,9,8,7,6,1)]
        rw=lines("recover")+[f'fdatasync(4<{JP}>) = 0']+writes+[f'fdatasync(3<{P}>) = 0',tail[0],
            f'unlinkat(AT_FDCWD</repo>, "{JP}", 0) = 0',*tail[1:]]
        self.assertEqual(qualify_trace(io_trace("\n".join(rw),D,"recover","exact",before),"recover")["db_writes"],6)
        for bad,probe in ((ro[:4]+[writes[0]]+ro[4:],"ro"),
                          (rw[:4]+rw[5:],"recover"),
                          ([l for l in rw if not l.startswith("fdatasync")],"recover"),
                          ([l for l in rw if not l.startswith(f'fdatasync(4<{JP}>)')],"recover"),
                          ([l.replace(payload,"y"+payload[1:]) for l in rw],"recover"),
                          ([l.replace("= 4096","= 1") for l in rw],"recover"),
                          ([l.replace(f"3<{P}>","3") if l.startswith("pwrite64") else l for l in rw],"recover")):
            with self.assertRaises(AssertionError):
                qualify_trace(io_trace("\n".join(bad),D,probe,"exact",before),probe)


if __name__=="__main__":
    unittest.main()
