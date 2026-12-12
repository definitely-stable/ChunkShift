import tempfile
from pathlib import Path
import unittest

import protected_ref_sqlite as backend
from sqlite_sync_oracle import parse_trace, qualify
from sqlite_sync_plan import plan, prediction, markers, COMMITS

P="/tmp/chunkshift-order-example/full-activate-first"
D=P+"/resource.db"
J=D+"-journal"


def trace(extra):
    def mark(p):
        n=len("CS_MARK:"+p+"\n")
        return f'write(1<pipe:[7]>, "CS_MARK:{p}\\n", {n}) = {n}'
    lines=[mark("entry"),f'openat(AT_FDCWD, "{D}", O_RDWR|O_CLOEXEC) = 3<{D}>',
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


MARKS=markers(dict(mode="activate",arg="A"),"ACTIVATED")


class OrderingTests(unittest.TestCase):
    def verify(self, lines, mode):
        return qualify(parse_trace("\n".join(lines),P),mode,MARKS,True)

    def test_paired_trace(self):
        self.assertEqual(self.verify(trace(False),"FULL")["post_unlink_directory_syncs"],0)
        self.assertEqual(self.verify(trace(True),"EXTRA")["post_unlink_directory_syncs"],1)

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
            self.verify(raw,"FULL")

    def test_nonmutating_trace(self):
        raw=trace(False)
        lines=[raw[0],raw[1],raw[2],raw[3],raw[-2],raw[-1]]
        marks=["entry","before-begin","locked","returned"]
        self.assertEqual(qualify(parse_trace("\n".join(lines),P),"FULL",marks,False)["db_writes"],0)
        with self.assertRaises(AssertionError):
            qualify(parse_trace("\n".join(lines[:4]+[raw[14]]+lines[4:]),P),"FULL",marks,False)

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
