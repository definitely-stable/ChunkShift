"""Independent synthetic wire fixtures for retained-image audit tests."""
import hashlib
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from compression import zstd
from audit_a1b import crc32c
from audit_a2_4c_binary import check_pair, selftest_fixture, fallback_fixture

def sha(b):return hashlib.sha256(b).hexdigest()

def images(data):
    keys=[hashlib.sha256(d).digest() for d in data]
    sorted_keys=b"".join(struct.pack("<32sI",k,i) for i,k in sorted(enumerate(keys),key=lambda p:p[1]))
    n=len(data)
    raw_payload=b"".join(data)
    dirs=[];pos=64
    for d in data:
        dirs.append(struct.pack("<QQQIHH",pos,len(d),len(d),crc32c(d),0,0))
        pos+=len(d)
    raw_header=struct.pack("<8s4H32s16s",b"CSRAWPK0",1,64,2,0,bytes(32),bytes(16))
    ds=64+len(raw_payload);hs=ds+32*n;ft=hs+36*n
    footer=struct.pack("<8sII6Q",b"CSRAWFT0",n,0,len(raw_payload),ds,32*n,hs,36*n,0)
    trailer=struct.pack("<8sQIHHQ",b"CSRAWTR0",ft,64,1,0,ft+104)
    raw=raw_header+raw_payload+b"".join(dirs)+sorted_keys+footer+trailer+struct.pack("<II",crc32c(trailer),0)
    bodies=[];groups=[];entries=[];pos=64
    for i,d in enumerate(data):
        c=zstd.compress(d,level=3)
        encoding=int(len(c)<len(d))
        body=c if encoding else d
        bodies.append(body)
        groups.append(struct.pack("<q5iI",pos,len(body),len(d),i,1,encoding,crc32c(body)))
        entries.append(struct.pack("<3i20s",i,0,len(d),bytes(20)))
        pos+=len(body)
    payload=b"".join(bodies);gs=64+len(payload);cs=gs+32*n;hs=cs+32*n;ft=hs+36*n
    header=struct.pack("<8s6i2q16s",b"CSCLAB02",2,262144,n,n,len(raw_payload),0,len(payload),gs,bytes(16))
    footer=struct.pack("<8s4q4i16s",b"CSCLEND2",ft+104,gs,cs,hs,n,n,len(raw_payload),262144,bytes(16))
    comp=header+payload+b"".join(groups)+b"".join(entries)+sorted_keys+footer
    return raw,comp+hashlib.sha256(comp).digest()

class BinaryAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.raw=root/"a.raw";self.comp=root/"b.cslab2"
        self.data=[bytes(4096),bytes(range(31))]
        self.rb,self.cb=images(self.data)
        self.raw.write_bytes(self.rb);self.comp.write_bytes(self.cb)

    def verify(self,expected=None,keys=None,geometry=None):
        return check_pair(self.raw,self.comp,"sha256",self.data if expected is None else expected,
                          sha(self.raw.read_bytes()),sha(self.comp.read_bytes()),keys,geometry)

    def test_exact_mixed_pair(self):
        report=self.verify()
        self.assertEqual(report["keys"],[sha(d) for d in self.data])
        self.assertEqual(report["encodings"],[1,0])

    def test_raw_crc_rejects_even_with_new_image_hash(self):
        changed=bytearray(self.rb);changed[64]^=1
        self.raw.write_bytes(changed)
        with self.assertRaises(ValueError):self.verify()

    def test_compressed_crc_rejects_even_with_new_seal(self):
        changed=bytearray(self.cb[:-32]);changed[64]^=1
        self.comp.write_bytes(changed+hashlib.sha256(changed).digest())
        with self.assertRaises(ValueError):self.verify()

    def test_source_and_order_reject(self):
        with self.assertRaises(ValueError):self.verify(self.data[::-1])
        with self.assertRaises(ValueError):self.verify(keys=[sha(d) for d in self.data[::-1]])
        with self.assertRaises(ValueError):self.verify(geometry=[])

    def test_fixture_extents(self):
        self.assertEqual([len(d) for d in selftest_fixture()],[262144,65537,16385])
        self.assertEqual(len(fallback_fixture()),4194304)

if __name__=="__main__":unittest.main()
