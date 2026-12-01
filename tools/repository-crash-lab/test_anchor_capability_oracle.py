import unittest
from pathlib import Path
from anchor_capability_oracle import witness


class AnchorCapabilityOracleTests(unittest.TestCase):
    def trace(self):
        p="/lab/success"
        lines=[f'openat(2</lab>, "success", O_RDONLY|O_DIRECTORY|O_NOFOLLOW) = 3<{p}>',
               f'flock(3<{p}>, LOCK_EX|LOCK_NB) = 0']
        for n in range(3):
            t=f"{p}/anchor-{n}.tmp"
            check=[f'openat(4<{p}>, "anchor.lab", O_RDONLY|O_NOFOLLOW) = -1 ENOENT (No such file or directory)'] if n==0 else [
                f'openat(4<{p}>, "anchor.lab", O_RDONLY|O_NOFOLLOW) = 5<{p}/anchor.lab>',
                f'read(5<{p}/anchor.lab>, "x", 161) = 160',
                f'read(5<{p}/anchor.lab>, "", 1) = 0',f'close(5<{p}/anchor.lab>) = 0']
            install=(f'renameat2(4<{p}>, "anchor-0.tmp", 4<{p}>, "anchor.lab", RENAME_NOREPLACE) = 0'
                     if n==0 else f'renameat(4<{p}>, "anchor-{n}.tmp", 4<{p}>, "anchor.lab") = 0')
            lines += [f'openat(3<{p}>, ".", O_RDONLY|O_DIRECTORY|O_NOFOLLOW) = 4<{p}>']+check+[
                f'openat(4<{p}>, "anchor-{n}.tmp", O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, 0600) = 5<{t}>',
                f'write(5<{t}>, "x", 160) = 160',f'fsync(5<{t}>) = 0',f'close(5<{t}>) = 0',
                f'openat(4<{p}>, "anchor-{n}.tmp", O_RDONLY|O_NOFOLLOW) = 5<{t}>',
                f'read(5<{t}>, "x", 161) = 160',f'read(5<{t}>, "", 1) = 0',f'close(5<{t}>) = 0']+check+[
                install,f'fsync(4<{p}>) = 0',
                f'openat(4<{p}>, "anchor.lab", O_RDONLY|O_NOFOLLOW) = 5<{p}/anchor.lab>',
                f'read(5<{p}/anchor.lab>, "x", 161) = 160',
                f'read(5<{p}/anchor.lab>, "", 1) = 0',f'close(5<{p}/anchor.lab>) = 0',
                f'openat(4<{p}>, "anchor-{n}.tmp", O_RDONLY|O_NOFOLLOW) = -1 ENOENT (No such file or directory)',
                f'close(4<{p}>) = 0']
        return lines+[f'close(3<{p}>) = 0']

    def verify(self,calls):
        return witness("\n".join(calls),Path("/lab/success"))

    def test_exact_and_missing(self):
        calls=self.trace()
        self.assertEqual(self.verify(calls)["atomic_replaces"],2)
        for i in range(len(calls)):
            with self.subTest(i=i),self.assertRaises(ValueError):
                self.verify(calls[:i]+calls[i+1:])

    def test_wrong_rename_fd_and_flags(self):
        calls=self.trace()
        pos=next(i for i,l in enumerate(calls) if l.startswith("renameat2"))
        for old,new in (("RENAME_NOREPLACE","0"),("4</lab/success>","9</lab/success>"),
                        ("= 0","= -1 EIO (Input/output error)")):
            bad=calls.copy()
            bad[pos]=bad[pos].replace(old,new,1)
            with self.assertRaises(ValueError):
                self.verify(bad)

    def test_current_readback_before_barrier_or_wrong_fd(self):
        calls=self.trace()
        pos=next(i for i,l in enumerate(calls) if l=="fsync(4</lab/success>) = 0")
        early=calls.copy()
        early[pos:pos+5]=early[pos+1:pos+5]+early[pos:pos+1]
        wrong=calls.copy()
        wrong[pos+2]=wrong[pos+2].replace("5</lab/success/anchor.lab>","9</lab/success/anchor.lab>")
        for bad in (early,wrong):
            with self.assertRaises(ValueError):
                self.verify(bad)

    def test_parent_descriptor_reuse_and_lease_order(self):
        calls=self.trace()
        self.assertTrue(self.verify(calls)["exclusive_lease"])
        parent_close='close(4</lab/success>) = 0'
        positions=[i for i,line in enumerate(calls) if line==parent_close]
        for i in positions:
            for replacement in ([],[parent_close,parent_close],['close(9</lab/success>) = 0']):
                with self.subTest(i=i,replacement=replacement),self.assertRaises(ValueError):
                    self.verify(calls[:i]+replacement+calls[i+1:])
        last=positions[-1]
        with self.assertRaises(ValueError):
            self.verify(calls[:last]+[calls[-1]]+calls[last:-1])

    def test_timestamped_realistic_trace_and_source_strings(self):
        calls=self.trace()
        source='read(9</lab/source.py>, "renameat2(4</lab/success>, fake) = 0", 4096) = 42'
        self.assertTrue(self.verify([f"1796109503.{i:06d} {l}" for i,l in enumerate([source]+calls)])["exclusive_lease"])
        # Actual renameat must exist; text resembling it in source is not proof.
        pos=next(i for i,l in enumerate(calls) if l.startswith("renameat("))
        with self.assertRaises(ValueError):
            self.verify(calls[:pos]+[source]+calls[pos+1:])
