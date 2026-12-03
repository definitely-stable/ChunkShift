"""Mutation tests for the shared strict trace protocol."""
import unittest
from pathlib import Path
from pack_fd_lifecycle import prove,FULL

PATH=Path("/fixture")
SCRIPT=Path("/lab/observer.py")


def synthetic(refusal=False,gap=False):
    seq={"11":[]};tick=0
    def add(pid,c):
        nonlocal tick
        tick+=1
        seq.setdefault(str(pid),[]).append(f"{tick}.000000 {c}")
    add(11,'execve("/python", ["/python", "/lab/observer.py"], []) = 0')
    add(11,'openat(AT_FDCWD</cwd>, "/fixture", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3</fixture>')
    add(11,'flock(3</fixture>, LOCK_EX|LOCK_NB) = 0')
    markers=[]
    for i in range(1 if refusal else 2):
        add(11,'openat(3</fixture>, ".", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 4</fixture>')
        add(11,'close(4</fixture>) = 0')
        for name in ("anchor.lab","intent.lab"):
            add(11,f'openat(3</fixture>, "{name}", O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC) = 4</fixture/{name}>')
            add(11,f'close(4</fixture/{name}>) = 0')
        add(11,'openat(3</fixture>, "pack.lab", O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC) = 4</fixture/pack.lab>')
        vp=20+i*10;tid=vp+1
        markers.append(dict(pid=vp,fd=4))
        add(11,f'vfork() = {vp}')
        add(vp,'execve("/dotnet", ["dotnet", "lab.dll", "pack-observation-fd", "4"], []) = 0')
        add(vp,f'clone(child_stack=NULL, flags=CLONE_FILES|CLONE_THREAD) = {tid}')
        for offset,count in FULL[:3] if refusal else FULL:
            add(tid,f'pread64(4</fixture/pack.lab>, "data", {count}, {offset}) = {count}')
        add(tid,'close(4</fixture/pack.lab>) = 0')
        add(vp,f'exit_group({1 if refusal else 0}) = ?')
        if not refusal:
            add(11,'lseek(4</fixture/pack.lab>, 0, SEEK_SET) = 0')
            for n in (65536,314,0):
                add(11,f'read(4</fixture/pack.lab>, "data", 65536) = {n}')
        add(11,'close(4</fixture/pack.lab>) = 0')
        if gap and i==0:
            add(11,'flock(3</fixture>, LOCK_UN) = 0')
            add(11,'flock(3</fixture>, LOCK_EX|LOCK_NB) = 0')
    add(11,'close(3</fixture>) = 0')
    if not refusal:
        add(11,'write(1<pipe:[9]>, "result", 6) = 6')
    add(11,f'exit_group({1 if refusal else 0}) = ?')
    return {k:"\n".join(v) for k,v in seq.items()},markers


def run(traces,markers,**kw):
    return prove(traces,11,3,PATH,SCRIPT,markers,**kw)


class StrictLifecycleTests(unittest.TestCase):
    def test_positive_and_refusal(self):
        for refusal in (None,"header"):
            t,m=synthetic(bool(refusal))
            self.assertTrue(run(t,m,refusal=refusal)["continuous"])

    def test_mutations(self):
        for refusal in (None,"header"):
            t,m=synthetic(bool(refusal))
            def replace(k,a,b):
                self.assertIn(a,t[k])
                return dict(t,**{k:t[k].replace(a,b,1)})
            alias=replace("11","3.000000 flock", "2.500000 fcntl(3</fixture>, F_DUPFD_CLOEXEC, 900) = 900</fixture>\n3.000000 flock")
            no_reads={k:"\n".join(l for l in s.splitlines() if not ("pread64(" in l or
                       "read(4</fixture/pack.lab>" in l)) for k,s in t.items()}
            first=next(l for l in t["21"].splitlines() if "pread64(" in l)
            eio=replace("21",first,first.rsplit(" = ",1)[0]+" = -1 EIO (Input/output error)")
            wrong=replace("21",", 65810) = 40",", 65809) = 40")
            short=replace("21",", 65810) = 40",", 65810) = 39")
            missing=dict(t);del missing["21"]
            reopen=replace("11",'10.000000 openat(3</fixture>, "pack.lab",',
                           '9.500000 openat(AT_FDCWD</cwd>, "/fixture/pack.lab", O_RDONLY) = 9</fixture/pack.lab>\n10.000000 openat(3</fixture>, "pack.lab",')
            alias_gap=replace("11","3.000000 flock", "2.500000 fcntl(3</fixture>, F_DUPFD_CLOEXEC, 900) = 900</fixture>\n3.000000 flock")
            alias_gap["11"]=alias_gap["11"].replace("10.000000 openat", "9.700000 flock(900</fixture>, LOCK_UN) = 0\n9.800000 flock(900</fixture>, LOCK_EX|LOCK_NB) = 0\n9.900000 close(900</fixture>) = 0\n10.000000 openat")
            for bad in (alias,no_reads,eio,wrong,short,missing,reopen,alias_gap):
                with self.assertRaises(ValueError):
                    run(bad,m,refusal=refusal)
        t,m=synthetic()
        bad=dict(t,**{"11":t["11"].replace('read(4</fixture/pack.lab>, "data", 65536) = 0',
                                           'read(4</fixture/pack.lab>, "data", 65536) = 1',1)})
        with self.assertRaises(ValueError):
            run(bad,m)

    def test_descriptor_number_recycled_after_release(self):
        t,m=synthetic(True)
        root=t["11"].splitlines()
        last=root[-1]
        stamp=int(last.split(".")[0])
        root[-1:]=[f"{stamp}.000000 openat(AT_FDCWD</cwd>, \"/traceback.py\", O_RDONLY) = 3</traceback.py>",
                   f"{stamp+1}.000000 close(3</traceback.py>) = 0",
                   f"{stamp+2}.000000 exit_group(1) = ?"]
        self.assertTrue(run(dict(t,**{"11":"\n".join(root)}),m,refusal="header")["continuous"])
        # Same number closed under another annotation while lease is live.
        bad=dict(t,**{"11":t["11"].replace("3.000000 flock","2.500000 close(3</other>) = 0\n3.000000 flock")})
        with self.assertRaises(ValueError):
            run(bad,m,refusal="header")

    def test_unlock_placement(self):
        t,m=synthetic(gap=True)
        self.assertFalse(run(t,m,gap=True)["continuous"])
        with self.assertRaises(ValueError):
            run(t,m)
        root=t["11"].splitlines()
        gap=[l for l in root if "LOCK_UN" in l or ("LOCK_EX" in l and not l.startswith("3."))]
        self.assertEqual(len(gap),2)
        root=[l for l in root if l not in gap]
        root[3:3]=["3.100000 "+gap[0].split(" ",1)[1],"3.200000 "+gap[1].split(" ",1)[1]]
        # Insert before the first member open, keeping timestamp ordering.
        root[2:5]=sorted(root[2:5],key=lambda s:float(s.split()[0]))
        with self.assertRaises(ValueError):
            run(dict(t,**{"11":"\n".join(root)}),m,gap=True)
        # A gap after the second listing begins is not between snapshots.
        root=[l for l in t["11"].splitlines() if l not in gap]
        indices=[i for i,l in enumerate(root) if 'openat(3</fixture>, "."' in l]
        index=indices[1]
        stamp=int(root[index].split(".")[0])
        root[index+1:index+1]=[f"{stamp}.100000 "+gap[0].split(" ",1)[1],
                                f"{stamp}.200000 "+gap[1].split(" ",1)[1]]
        with self.assertRaises(ValueError):
            run(dict(t,**{"11":"\n".join(root)}),m,gap=True)
