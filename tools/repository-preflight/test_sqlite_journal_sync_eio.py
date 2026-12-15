import struct
import unittest

from sqlite_journal_sync_eio_oracle import (
    BLOCK,SIZE,SECTOR,RECORD,HEADER,checksum,parked_records,db_offsets,extract_db,
    qualify_journal,physical_witness,PREFIX,mount_evidence)

D="/tmp/chunkshift-sqlite-eio-journal-example/mount/private"
DB=D+"/resource.db"
J=DB+"-journal"
NONCE=0x12345678
PAGES=[2,9,8,7,6]
BEFORE=b"SQLite format 3\0\x10\x00"+bytes(BLOCK-18)+b"".join(bytes([p])*BLOCK for p in range(2,10))


def record(n):
    page=BEFORE[(n-1)*BLOCK:n*BLOCK]
    return n.to_bytes(4,"big")+page+checksum(NONCE,page).to_bytes(4,"big")


JOURNAL=bytes(12)+struct.pack(">IIII",NONCE,9,512,4096)+bytes(SECTOR-28)+b"".join(record(n) for n in PAGES)


def trace(fault):
    mode="fault" if fault else "control"
    def mark(p):
        n=len("CS_MARK:"+p+"\n")
        return f'write(1<pipe:[1]>, "CS_MARK:{p}\\n", {n}) = {n}'
    def pwrite(fd,path,data,offset):
        payload='"'+''.join("\\%03o"%b for b in data[:256])+'"'
        if len(data)>256:
            payload+="..."
        return f'pwrite64({fd}<{path}>, {payload}, {len(data)}, {offset}) = {len(data)}'
    def writes(n,index):
        off=SECTOR+index*RECORD
        data=record(n)
        return [pwrite(4,J,data[:4],off),pwrite(4,J,data[4:-4],off+4),
                pwrite(4,J,data[-4:],off+4+BLOCK)]
    p=[f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_db_sync_eio.py", "--worker", "{DB}", "{mode}"], 0x123 /* 10 vars */) = 0',
       mark("entry"),f'openat(AT_FDCWD, "{DB}", O_RDWR|O_CLOEXEC) = 3<{DB}>',
       mark("before-begin"),mark("locked"),
       f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 4<{J}>',
       pwrite(4,J,JOURNAL[:SECTOR],0),*writes(PAGES[0],0),mark("after-ref")]
    for i,n in enumerate(PAGES[1:],1):
        p.extend(writes(n,i))
    p.extend((mark("after-record"),mark("before-commit")))
    f=p+[mark("released"),*writes(1,5),f'fdatasync(4<{J}>) = 0',
         f'openat(AT_FDCWD, "{D}", O_RDONLY|O_CLOEXEC) = 5<{D}>',
         f'fdatasync(5<{D}>) = 0',f'close(5<{D}>) = 0',
         pwrite(4,J,HEADER,0),f'fdatasync(4<{J}>) = '+("-1 EIO (Input/output error)" if fault else "0")]
    if not fault:
        for n in sorted(PAGES+[1]):
            f.append(pwrite(3,DB,bytes(BLOCK),(n-1)*BLOCK))
        f.append(f'fdatasync(3<{DB}>) = 0')
    f.append(f'close(4<{J}>) = 0')
    if not fault:
        f.extend((f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = 0',mark("after-commit")))
    f.extend((f'close(3<{DB}>) = 0',mark("returned")))
    return p,f


def verify(p,f,fault,journal=JOURNAL):
    return qualify_journal("\n".join(f),"\n".join(p),D,"fault" if fault else "control",journal,BEFORE)


class Tests(unittest.TestCase):
    def test_journal_records(self):
        self.assertEqual(parked_records(JOURNAL,BEFORE),(NONCE,PAGES))
        for bad in (JOURNAL[:-1],b"x"+JOURNAL[1:],
                    JOURNAL[:SECTOR+4]+b"x"+JOURNAL[SECTOR+5:],
                    JOURNAL[:SECTOR+4+BLOCK]+b"x"+JOURNAL[SECTOR+5+BLOCK:],
                    JOURNAL[:SECTOR]+record(9)+JOURNAL[SECTOR+RECORD:]):
            with self.assertRaises(AssertionError):
                parked_records(bad,BEFORE)

    def test_pair(self):
        for fault in (False,True):
            witness=verify(*trace(fault),fault)
            self.assertEqual(witness["errno"],"EIO" if fault else None)
            self.assertEqual(witness["commit_records"],PAGES+[1])

    def test_fail_closed(self):
        p,f=trace(True)
        sync=f'fdatasync(4<{J}>) = 0'
        fail=f'fdatasync(4<{J}>) = -1 EIO (Input/output error)'
        header=next(l for l in f if l.startswith(f"pwrite64(4<{J}>") and l.endswith(", 12, 0) = 12"))
        sixth=next(l for l in f if l.startswith(f"pwrite64(4<{J}>") and l.endswith(", 4096, 21036) = 4096"))
        variants=[
            [l.replace(sixth,sixth.replace("\\123","\\124",1)) for l in f],
            [l.replace(sync,fail) for l in f],
            [l.replace(fail,sync) for l in f],
            [l.replace(fail,fail.replace("EIO","ENOSPC")) for l in f],
            [l for l in f if l!=header],
            [l.replace(header,header.replace("= 12","= 1")) for l in f],
            [l.replace(header,header.replace("\\331","\\330",1)) for l in f],
            [l.replace(header,header.replace("\\006","\\005",1)) for l in f],
            [l.replace(fail,fail.replace(f"4<{J}>",f"3<{DB}>")) for l in f],
            [l for l in f if not l.startswith(f'fdatasync(5<{D}>)')],
            [l.replace("CS_MARK:returned","CS_MARK:after-commit") for l in f],
            f[:f.index(fail)]+[f'pwrite64(3<{DB}>, "x"..., 4096, 0) = 4096']+f[f.index(fail):],
        ]
        for i,bad in enumerate(variants):
            with self.subTest(i=i),self.assertRaises(AssertionError):
                verify(p,bad,True)

    def test_mount_policy(self):
        visible="rw,nodev,nosuid,noexec,noatime,commit=600"
        effective="rw\nbarrier\ndata=ordered\nerrors=remount-ro\ncommit=600\n"
        mount_evidence(visible,effective)
        for v,e in ((visible+",discard",effective),(visible,effective+"nobarrier\n"),
                    (visible,effective.replace("barrier\n","")),
                    (visible+",data=writeback",effective),
                    (visible,effective.replace("errors=remount-ro","errors=panic")),
                    (visible,effective+"commit=30\n")):
            with self.subTest(v=v,e=e),self.assertRaises(AssertionError):
                mount_evidence(v,e)

    def test_physical_map(self):
        offsets=[BLOCK*(500+i) for i in range(9)]
        raw=b"".join(struct.pack("<QQIIIIQQQQQIIII",i*BLOCK,BLOCK,0,1,1,0,
                                 0,offsets[0],9*BLOCK,0,0,1,0,0,0) for i in range(9))
        self.assertEqual(db_offsets(raw,len(BEFORE)),offsets)
        with self.assertRaises(AssertionError):
            db_offsets(raw[:-1],len(BEFORE))
        bad=bytearray(raw)
        struct.pack_into("<Q",bad,88+40,offsets[0]-BLOCK)
        with self.assertRaises(AssertionError):
            db_offsets(bad,len(BEFORE))
        image=bytearray(SIZE)
        for i,x in enumerate(offsets):
            image[x:x+BLOCK]=BEFORE[i*BLOCK:(i+1)*BLOCK]
        target=BLOCK*700
        image[target:target+BLOCK]=JOURNAL[:BLOCK]
        self.assertEqual(extract_db(image,offsets),BEFORE)
        self.assertTrue(physical_witness(image,offsets,target,JOURNAL,BEFORE,None,True)["db_equals_before"])
        image[offsets[-1]]^=1
        with self.assertRaises(AssertionError):
            physical_witness(image,offsets,target,JOURNAL,BEFORE,None,True)
        image[offsets[-1]]^=1
        image[target]^=1
        with self.assertRaises(AssertionError):
            physical_witness(image,offsets,target,JOURNAL,BEFORE,None,True)


if __name__=="__main__":
    unittest.main()
