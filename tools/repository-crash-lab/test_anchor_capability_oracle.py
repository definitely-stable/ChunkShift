import unittest
from pathlib import Path
from anchor_capability_oracle import witness


class AnchorCapabilityOracleTests(unittest.TestCase):
    def trace(self):
        p="/lab/success"
        lines=[f'flock(3<{p}>, LOCK_EX|LOCK_NB) = 0']
        for n in range(3):
            t=f"{p}/anchor-{n}.tmp"
            flag="RENAME_NOREPLACE" if n==0 else "0"
            lines += [
                f'openat(4<{p}>, "anchor-{n}.tmp", O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, 0600) = 5<{t}>',
                f'write(5<{t}>, "x", 160) = 160',f'fsync(5<{t}>) = 0',f'close(5<{t}>) = 0',
                f'openat(4<{p}>, "anchor-{n}.tmp", O_RDONLY|O_NOFOLLOW) = 5<{t}>',
                f'read(5<{t}>, "x", 161) = 160',f'read(5<{t}>, "", 1) = 0',f'close(5<{t}>) = 0',
                f'renameat2(4<{p}>, "anchor-{n}.tmp", 4<{p}>, "anchor.lab", {flag}) = 0',
                f'fsync(4<{p}>) = 0',
                f'openat(4<{p}>, "anchor.lab", O_RDONLY|O_NOFOLLOW) = 5<{p}/anchor.lab>',
                f'read(5<{p}/anchor.lab>, "x", 161) = 160',
                f'read(5<{p}/anchor.lab>, "", 1) = 0',
                f'close(5<{p}/anchor.lab>) = 0',f'close(4<{p}>) = 0']
        return lines+[f'close(3<{p}>) = 0']

    def test_exact_and_missing(self):
        calls=self.trace()
        self.assertEqual(witness("\n".join(calls),Path("/lab/success"))["atomic_replaces"],2)
        for i in range(len(calls)):
            with self.subTest(i=i),self.assertRaises(ValueError):
                witness("\n".join(calls[:i]+calls[i+1:]),Path("/lab/success"))

    def test_wrong_rename_fd_and_flags(self):
        calls=self.trace()
        for old,new in (("RENAME_NOREPLACE","0"),("4</lab/success>","9</lab/success>"),
                        ("= 0","= -1 EIO (Input/output error)")):
            bad=calls.copy()
            bad[9]=bad[9].replace(old,new,1)
            with self.assertRaises(ValueError):
                witness("\n".join(bad),Path("/lab/success"))

    def test_current_readback_before_barrier_or_wrong_fd(self):
        calls=self.trace()
        early=calls.copy()
        early[10:15]=early[11:15]+early[10:11]
        wrong=calls.copy()
        wrong[12]=wrong[12].replace("5</lab/success/anchor.lab>","9</lab/success/anchor.lab>")
        for bad in (early,wrong):
            with self.assertRaises(ValueError):
                witness("\n".join(bad),Path("/lab/success"))

    def test_parent_descriptor_reuse_and_lease_order(self):
        calls=self.trace()
        # Descriptor 4 is reused for each parent lifetime; none can borrow
        # its predecessor's or successor's close.
        self.assertTrue(witness("\n".join(calls),Path("/lab/success"))["exclusive_lease"])
        parent_close='close(4</lab/success>) = 0'
        positions=[i for i,line in enumerate(calls) if line==parent_close]
        self.assertEqual(len(positions),3)
        for i in positions:
            for replacement in ([],[parent_close,parent_close],['close(9</lab/success>) = 0']):
                bad=calls[:i]+replacement+calls[i+1:]
                with self.subTest(i=i,replacement=replacement),self.assertRaises(ValueError):
                    witness("\n".join(bad),Path("/lab/success"))
        # All three renames can succeed even though the lease is lost before
        # final readback/close. That must still be rejected.
        last=positions[-1]
        early=calls[:last]+[calls[-1]]+calls[last:-1]
        with self.assertRaises(ValueError):
            witness("\n".join(early),Path("/lab/success"))
