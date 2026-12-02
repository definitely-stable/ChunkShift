import unittest
from anchor_temp_eio_oracle import trace_check


class TempJournalTraceTests(unittest.TestCase):
    def trace(self,fault):
        p="/private/fault";t=p+"/anchor-1.tmp"
        lines=[f'openat(7<{p}>, "anchor-1.tmp", O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC, 0600) = 8<{t}>',
               f'write(8<{t}>, "data", 160) = 160',
               f'fsync(8<{t}>) = '+("-1 EIO (Input/output error)" if fault else "0"),
               f'close(8<{t}>) = 0']
        if not fault:
            lines += [f'renameat(7<{p}>, "anchor-1.tmp", 7<{p}>, "anchor.lab") = 0',f'fsync(7<{p}>) = 0']
        lines += [f'close(7<{p}>) = 0',f'close(4<{p}>) = 0']
        return lines

    def test_control_and_fault(self):
        for fault in (False,True):
            trace_check("\n".join(self.trace(fault)),"/private/fault",7,4,fault)

    def test_reject_early_failure_or_retry(self):
        lines=self.trace(True)
        for mutation in (lines[:1]+lines[2:],lines[:2]+lines[3:],
                         lines[:2]+[lines[2].replace("EIO (Input/output error)","EROFS (Read-only file system)")]+lines[3:],
                         lines[:3]+[lines[2]]+lines[3:],lines[:-1],
                         lines[:3]+['renameat(7</private/fault>, "anchor-1.tmp", 7</private/fault>, "anchor.lab") = 0']+lines[3:]):
            with self.assertRaises(ValueError):
                trace_check("\n".join(mutation),"/private/fault",7,4,True)
