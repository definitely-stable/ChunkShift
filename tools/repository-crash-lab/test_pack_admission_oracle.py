import os
import stat
import unittest
from pathlib import Path
from pack_fd_lifecycle import prove
from pack_admission_oracle import check_refusal,stat_witness,ADMISSION,ELOOP


class AdmissionTests(unittest.TestCase):
    def trace(self,symlink=False):
        root=[
            '1.000000 execve("/python", ["/python", "/lab/observer.py"], []) = 0',
            '2.000000 openat(AT_FDCWD</cwd>, "/fixture", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3</fixture>',
            '3.000000 flock(3</fixture>, LOCK_EX|LOCK_NB) = 0',
            '4.000000 vfork() = 20',
            '8.000000 openat(3</fixture>, ".", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 4</fixture>',
            '9.000000 close(4</fixture>) = 0',
            '10.000000 openat(3</fixture>, "anchor.lab", O_RDONLY) = 4</fixture/anchor.lab>',
            '11.000000 close(4</fixture/anchor.lab>) = 0',
            '12.000000 openat(3</fixture>, "intent.lab", O_RDONLY) = 4</fixture/intent.lab>',
            '13.000000 close(4</fixture/intent.lab>) = 0',
            '14.000000 openat(3</fixture>, "pack.lab", O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC) = '+
                ('-1 ELOOP (Too many levels of symbolic links)' if symlink else '4</fixture/pack.lab>'),
        ]
        if not symlink:
            root+=['15.000000 fstat(4</fixture/pack.lab>, {st_dev=makedev(0x1, 0x2), st_ino=8, st_mode=S_IFREG|0600, st_nlink=2, st_size=65850}) = 0',
                   '16.000000 close(4</fixture/pack.lab>) = 0']
        root+=['17.000000 close(3</fixture>) = 0','18.000000 exit_group(1) = ?']
        child=['5.000000 openat(AT_FDCWD</cwd>, "/fixture", O_RDONLY|O_DIRECTORY) = 3</fixture>',
               '6.000000 flock(3</fixture>, LOCK_EX|LOCK_NB) = -1 EAGAIN (Resource temporarily unavailable)',
               '7.000000 close(3</fixture>) = 0','7.500000 exit_group(23) = ?']
        return {"11":"\n".join(root),"20":"\n".join(child)}

    def proof(self,t,name):
        return prove(t,11,3,Path("/fixture"),Path("/lab/observer.py"),[],admission=name)

    def test_exact_refusal_and_stat(self):
        for name in ("hardlink","symlink","dangling-symlink"):
            p=self.proof(self.trace(name!="hardlink"),name)
            m=dict(inode=[os.makedev(1,2),8],mode=stat.S_IFREG|0o600,nlink=2,size=65850)
            err="Traceback (most recent call last):\n in read_pack\n"+(ADMISSION if name=="hardlink" else ELOOP)+"\n"
            self.assertEqual(check_refusal(name,1,"",err,[],p,m),"REFUSED")
            for code,out,emitted in ((0,"",[]),(1,"{}",[]),(1,"",["snapshot"])):
                with self.assertRaises(ValueError):
                    check_refusal(name,code,out,err,emitted,p,m)
        p=self.proof(self.trace(),"hardlink")
        for field in ("st_ino=8","st_nlink=2","st_size=65850","S_IFREG"):
            with self.assertRaises(ValueError):
                stat_witness(p["phases"][0]["stat"].replace(field,field+"9"),
                             "hardlink",m)

    def test_mutations(self):
        t=self.trace()
        for old,new in (
            ('16.000000 close(4','15.500000 read(4</fixture/pack.lab>, "data", 4) = 4\n16.000000 close(4'),
            ('15.000000 fstat(', '15.000000 lseek('),
            ('16.000000 close(4','16.000000 close(5'),
            ('3.000000 flock','2.500000 fcntl(3</fixture>, F_DUPFD_CLOEXEC, 900) = 900</fixture>\n3.000000 flock'),
            ('17.000000 close(3','16.500000 openat(AT_FDCWD</cwd>, "/fixture/pack.lab", O_RDONLY) = 4</fixture/pack.lab>\n17.000000 close(3'),
            ('18.000000 exit_group(1)','18.000000 exit_group(0)'),
        ):
            with self.assertRaises(ValueError):
                self.proof(dict(t,**{"11":t["11"].replace(old,new,1)}),"hardlink")
        t=self.trace(True)
        with self.assertRaises(ValueError):
            self.proof(dict(t,**{"11":t["11"].replace("ELOOP","ENOENT")}),"symlink")
