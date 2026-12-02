from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from reconciliation_read_eio_oracle import (ROLES, LIMITS, SIZES, witness, check_result,
                                            buffer_bytes, geometry_name, check_emitted)

IMAGES = {n: bytes(range(size)) for n,size in zip(ROLES,SIZES)}


class ReadEioOracleTests(unittest.TestCase):
    def trace(self,target,fault):
        lines=["flock(3</private>, LOCK_EX|LOCK_NB) = 0"]
        plan=list(range(2))*2 if not fault else list(range(ROLES.index(target)+1))
        for i in plan:
            name=ROLES[i]
            tag=f"4</private/{name}>"
            lines.append(f'openat(3</private>, "{name}", O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC) = {tag}')
            failed=fault and name==target
            result="-1 EIO (Input/output error)" if failed else str(SIZES[i])
            payload="0x1234" if failed else '"'+''.join(f"\\x{b:02x}" for b in IMAGES[name])+'"'
            lines.append(f'read({tag}, {payload}, {LIMITS[i]+1}) = {result}')
            if not failed:
                lines.append(f'read({tag}, "", {LIMITS[i]+1-SIZES[i]}) = 0')
            lines.append(f"close({tag}) = 0")
        lines.append("close(3</private>) = 0")
        return lines

    def check(self,lines,target,fault):
        return witness({"101":"\n".join(f"{i+1:06}.000001 {s}" for i,s in enumerate(lines))},
                       "/private",target,fault,IMAGES)

    def test_control_and_fault(self):
        for target in ROLES:
            for fault in (False,True):
                row=self.check(self.trace(target,fault),target,fault)
                self.assertEqual(row["errno"],5 if fault else 0)
                self.assertEqual(len(row["events"]),ROLES.index(target)+1 if fault else 4)

    def test_every_event_removed_or_swapped(self):
        for target in ROLES:
            for fault in (False,True):
                lines=self.trace(target,fault)
                for i in range(len(lines)):
                    with self.subTest(target=target,fault=fault,removed=i),self.assertRaises(ValueError):
                        self.check(lines[:i]+lines[i+1:],target,fault)
                for i in range(len(lines)-1):
                    with self.subTest(target=target,fault=fault,swapped=i),self.assertRaises(ValueError):
                        self.check(lines[:i]+[lines[i+1],lines[i]]+lines[i+2:],target,fault)

    def test_wrong_errno_fd_retry(self):
        for target in ROLES:
            lines=self.trace(target,True)
            i=next(i for i,s in enumerate(lines) if "EIO" in s)
            for changed in (lines[i].replace("EIO (Input/output error)","EROFS (Read-only file system)"),
                            lines[i].replace("read(4<","read(8<"),
                            lines[i].replace("-1 EIO (Input/output error)","0")):
                with self.assertRaises(ValueError):
                    self.check(lines[:i]+[changed]+lines[i+1:],target,True)
            with self.assertRaises(ValueError):
                self.check(lines[:i+1]+[lines[i]]+lines[i+1:],target,True)

    def test_failed_open_and_extra_flock_rejected(self):
        for target in ROLES:
            lines=self.trace(target,True)
            extra='openat(3</private>, "'+target+'", O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC) = -1 ENOENT (No such file or directory)'
            for line in (extra,"flock(3</private>, LOCK_UN) = 0"):
                with self.assertRaises(ValueError):
                    self.check(lines[:1]+[line]+lines[1:],target,True)

    def test_payload_and_lease_identity(self):
        for fault in (False,True):
            lines=self.trace("intent.lab",fault)
            i=next(i for i,s in enumerate(lines) if "read(" in s)
            for changed in (lines[i].replace(r"\x00",r"\xff",1),
                            lines[i].replace(r"\x00","",1),
                            lines[i].replace(r"\x00",r"\xzz",1)):
                with self.assertRaises(ValueError):
                    self.check(lines[:i]+[changed]+lines[i+1:],"intent.lab",fault)
        for fd in ("0","3"):
            lines=[s.replace("4</private/anchor.lab>",fd+"</private/anchor.lab>")
                   for s in self.trace("anchor.lab",True)]
            with self.assertRaises(ValueError):
                self.check(lines,"anchor.lab",True)

    def test_c_string_decoder(self):
        self.assertEqual(buffer_bytes(r'"A\000\001\xff\n\r\t\\\""'),
                         b'A\x00\x01\xff\n\r\t\\"')
        for s in (r'"\q"',r'"\x0"',r'"data"...','"a" "b"'):
            with self.assertRaises(ValueError):
                buffer_bytes(s)

    def test_disjoint_geometry_and_observer_image_namespaces(self):
        for target in ("anchor","intent"):
            with TemporaryDirectory() as root:
                evidence=Path(root)
                for phase in ("prepared","control","fault"):
                    for role in ROLES:
                        (evidence/geometry_name(target,phase,role)).write_bytes(bytes(88))
                for phase in ("control","fault"):
                    label=target+"-"+phase
                    check_emitted(evidence,label,True)
                    # The exact old failing layout must still be rejected.
                    old=evidence/(label+"-anchor.lab-fiemap.bin")
                    old.write_bytes(bytes(88))
                    with self.assertRaises(ValueError):
                        check_emitted(evidence,label,True)
                    old.unlink()
                    anchor=evidence/(label+"-anchor.bin")
                    ledger=evidence/(label+"-ledger.bin")
                    anchor.write_bytes(IMAGES["anchor.lab"])
                    with self.assertRaises(ValueError):
                        check_emitted(evidence,label,False)
                    ledger.write_bytes(IMAGES["intent.lab"])
                    check_emitted(evidence,label,False)
                    with self.assertRaises(ValueError):
                        check_emitted(evidence,label,True)
                    # Neither a temp image nor old geometry nor unknown image
                    # may be ignored under the observer's reserved prefix.
                    for name in ("temp.bin","anchor.lab-fiemap.bin","unknown.bin"):
                        extra=evidence/(label+"-"+name)
                        extra.write_bytes(b"unexpected")
                        with self.assertRaises(ValueError):
                            check_emitted(evidence,label,False)
                        extra.unlink()
                    anchor.unlink()
                    ledger.unlink()
                    check_emitted(evidence,label,True)

    def test_exact_refusal(self):
        err="Traceback (most recent call last):\nOSError: [Errno 5] Input/output error\n"
        check_result(1,"",err,True)
        for code,out,e in ((0,"",err),(1,"{}",err),(1,"",err.replace("5","30"))):
            with self.assertRaises(ValueError):
                check_result(code,out,e,True)
