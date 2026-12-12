import json
import sys
from hashlib import sha256
import tempfile
from pathlib import Path
import unittest

import protected_ref_sqlite as backend
from sqlite_sync_oracle import parse_trace, qualify
from sqlite_sync_plan import plan, prediction, markers, COMMITS

P="/tmp/chunkshift-order-example/full-activate-first"
D=P+"/resource.db"
J=D+"-journal"
CMD=dict(mode="activate",arg="A")


def trace(extra):
    def mark(p):
        n=len("CS_MARK:"+p+"\n")
        return f'write(1<pipe:[7]>, "CS_MARK:{p}\\n", {n}) = {n}'
    mode="EXTRA" if extra else "FULL"
    argv=json.dumps(json.dumps(CMD,sort_keys=True,separators=(",",":")))
    lines=[f'execve("/usr/bin/python", ["/usr/bin/python", "-B", "/repo/run_sqlite_sync_order.py", "--worker", "{D}", "{mode}", {argv}], 0x123 /* 10 vars */) = 0',
           mark("entry"),f'openat(AT_FDCWD, "{D}", O_RDWR|O_CLOEXEC) = 3<{D}>',
           mark("before-begin"),mark("locked"),
           f'openat(AT_FDCWD, "{J}", O_RDWR|O_CREAT|O_CLOEXEC, 0644) = 4<{J}>',
           f'pwrite64(4<{J}>, "x"..., 512, 0) = 512',
           mark("after-grant"),mark("before-commit"),
           f'fdatasync(4<{J}>) = 0',
           f'openat(AT_FDCWD, "{P}", O_RDONLY|O_CLOEXEC) = 5<{P}>',
           f'fdatasync(5<{P}>) = 0',f'close(5<{P}>) = 0',
           f'pwrite64(4<{J}>, "x", 1, 0) = 1',f'fdatasync(4<{J}>) = 0',
           f'pwrite64(3<{D}>, "x"..., 4096, 0) = 4096',
           f'fdatasync(3<{D}>) = 0',f'close(4<{J}>) = 0',f'unlink("{J}") = 0']
    if extra:
        lines += [f'openat(AT_FDCWD, "{P}", O_RDONLY|O_CLOEXEC) = 4<{P}>',
                  f'fsync(4<{P}>) = 0',f'close(4<{P}>) = 0']
    return lines+[mark("after-commit"),f'close(3<{D}>) = 0',mark("returned")]


MARKS=markers(CMD,"ACTIVATED")


class OrderingTests(unittest.TestCase):
    def verify(self, lines, mode):
        return qualify(parse_trace("\n".join(lines),P),mode,MARKS,True,CMD)

    def test_paired_trace(self):
        self.assertEqual(self.verify(trace(False),"FULL")["post_unlink_directory_syncs"],0)
        self.assertEqual(self.verify(trace(True),"EXTRA")["post_unlink_directory_syncs"],1)

    def test_unlinkat_native_forms(self):
        for extra in (False,True):
            mode="EXTRA" if extra else "FULL"
            raw=trace(extra)
            direct=f'unlink("{J}") = 0'
            for cwd in ("AT_FDCWD","AT_FDCWD</home/runner/work/ChunkShift/ChunkShift>"):
                with self.subTest(mode=mode,cwd=cwd):
                    variant=[l.replace(direct,f'unlinkat({cwd}, "{J}", 0) = 0') for l in raw]
                    self.assertEqual(self.verify(variant,mode),self.verify(raw,mode))
            for invalid in (f'unlinkat(AT_FDCWD<relative>, "{J}", 0) = 0',
                            f'unlinkat(4<{P}>, "{J}", 0) = 0',
                            f'unlinkat(AT_FDCWD</repo>, "{J}", AT_REMOVEDIR) = 0',
                            f'unlinkat(AT_FDCWD</repo>, "{J}-other", 0) = 0',
                            f'unlinkat(AT_FDCWD</repo>, "{J}", 0) = -1 EIO (Input/output error)',
                            f'unlinkat("{J}") = 0',
                            f'unlink(AT_FDCWD</repo>, "{J}", 0) = 0'):
                with self.subTest(invalid=invalid),self.assertRaises(AssertionError):
                    self.verify([l.replace(direct,invalid) for l in raw],mode)

    def test_manifest_lexical_relative_paths(self):
        # Regression for pathlib component ordering vs POSIX string ordering.
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"repository-crash-lab"))
        try:
            from run_sqlite_sync_order import write_manifest
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            (root/"cases").mkdir()
            payloads={"cases/after.db":b"a","cases.jsonl":b"b","summary.json":b"c"}
            for name,data in payloads.items():
                (root/name).write_bytes(data)
            write_manifest(root)
            expected="".join(sha256(payloads[n]).hexdigest()+"  "+n+"\n"
                             for n in ("cases.jsonl","cases/after.db","summary.json"))
            self.assertEqual((root/"sha256.txt").read_bytes(),expected.encode("ascii"))

    def test_negative_mutations(self):
        raw=trace(True)
        mutants=[
            [l for l in raw if not l.startswith(f'fdatasync(4<{J}>)')],
            [l for l in raw if not l.startswith(f'fdatasync(3<{D}>)')],
            [l for l in raw if not l.startswith(f'fsync(4<{P}>)')],
            [l.replace(f'fsync(4<{P}>) = 0',f'fsync(4<{P}>) = -1 EIO (Input/output error)') for l in raw],
            [l.replace(f'pwrite64(3<{D}>',f'pwrite64(4<{D}>') for l in raw],
            [l.replace(f'fdatasync(3<{D}>',f'fdatasync(3<{J}>') for l in raw],
            [l.replace(f'unlink("{J}") = 0',f'unlink("{J}") = -1 EIO (Input/output error)') for l in raw],
            [l.replace('4096, 0) = 4096','4096, 0) = 1') for l in raw],
            [l for l in raw if not l.startswith(f'close(3<{D}>)')],
            raw[:-1],
            raw[1:],
            [*raw[:15], "pwrite64(3, \"x\", 1, 0) = 1", *raw[15:]],
            [raw[0].replace('"EXTRA"','"FULL"',1),*raw[1:]],
            [raw[0].replace('\\"A\\"','\\"B\\"',1),*raw[1:]],
        ]
        for a,b in ((f'fdatasync(3<{D}>) = 0',f'unlink("{J}") = 0'),
                    (f'fdatasync(4<{J}>) = 0',f'pwrite64(3<{D}>, "x"..., 4096, 0) = 4096')):
            swapped=raw.copy()
            i,j=swapped.index(a),swapped.index(b)
            if a.startswith(f'fdatasync(4<{J}>)'):
                i=max(k for k,l in enumerate(raw) if l==a)
            swapped[i],swapped[j]=swapped[j],swapped[i]
            mutants.append(swapped)
        for i,mutated in enumerate(mutants):
            with self.subTest(i=i),self.assertRaises(AssertionError):
                self.verify(mutated,"EXTRA")
        with self.assertRaises(AssertionError):
            self.verify([raw[0].replace('"EXTRA"','"FULL"',1),*raw[1:]],"FULL")

    def test_nonmutating_trace(self):
        raw=trace(False)
        lines=raw[:5]+raw[-2:]
        marks=["entry","before-begin","locked","returned"]
        self.assertEqual(qualify(parse_trace("\n".join(lines),P),"FULL",marks,False,CMD)["db_writes"],0)
        with self.assertRaises(AssertionError):
            qualify(parse_trace("\n".join(lines[:5]+[next(l for l in raw if l.startswith(f"pwrite64(3<{D}>"))]+lines[5:]),P),"FULL",marks,False,CMD)

    def test_mode_allowlist_and_population(self):
        self.assertEqual(len(plan()),14)
        self.assertEqual(sum(prediction(s,c)[2] in COMMITS for _,s,c in plan()),6)
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"resource.db"
            backend.initialize(path)
            cmd=dict(mode="activate",arg="A")
            for bad in ("OFF","NORMAL","extra",3,True,None):
                with self.assertRaises(ValueError):
                    backend.operate(path,cmd,synchronous=bad)
            reply=backend.operate(path,cmd,synchronous="EXTRA")
            self.assertEqual(reply["config"]["synchronous"],3)
            self.assertEqual(reply["status"],"ACTIVATED")


if __name__=="__main__":
    unittest.main()
