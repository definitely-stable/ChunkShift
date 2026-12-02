import unittest
from anchor_temp_eio_oracle import trace_check,marker_check,result_check,BEFORE,FAILED,COMPLETE
from integrated_crash_oracle import sha


class TempJournalTraceTests(unittest.TestCase):
    def trace(self,fault):
        p="/private/fault";t=p+"/anchor-1.tmp";d=f"7<{p}>"
        lines=[f'openat({d}, "anchor-1.tmp", O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC, 0600) = 8<{t}>',
               f'write(8<{t}>, "data", 160) = 160',
               f'fsync(8<{t}>) = '+("-1 EIO (Input/output error)" if fault else "0"),
               f'close(8<{t}>) = 0']
        def reader(name,n):
            fd=f"8<{p}/{name}>"
            return [f'openat({d}, "{name}", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK) = {fd}',
                    f'read({fd}, "data", {n+1}) = {n}',
                    f'read({fd}, "", 1) = 0',f'close({fd}) = 0']
        if not fault:
            lines += reader("anchor-1.tmp",160)+reader("anchor.lab",160)
            lines += [f'renameat({d}, "anchor-1.tmp", {d}, "anchor.lab") = 0',f'fsync({d}) = 0']
            lines += reader("anchor.lab",160)
            lines += [f'openat({d}, "anchor-1.tmp", O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK) = -1 ENOENT (No such file or directory)']
            lines += reader("intent.lab",192)
        lines += [f'close({d}) = 0',f'close(4<{p}>) = 0']
        return lines

    def check(self,lines,fault):
        return trace_check("\n".join(lines),"/private/fault",7,4,fault)

    def test_control_and_fault(self):
        for fault in (False,True):
            self.check(self.trace(fault),fault)

    def test_reject_early_failure_or_retry(self):
        lines=self.trace(True)
        for mutation in (lines[:1]+lines[2:],lines[:2]+lines[3:],
                         lines[:2]+[lines[2].replace("EIO (Input/output error)","EROFS (Read-only file system)")]+lines[3:],
                         lines[:3]+[lines[2]]+lines[3:],lines[:-1],
                         lines[:3]+['renameat(7</private/fault>, "anchor-1.tmp", 7</private/fault>, "anchor.lab") = 0']+lines[3:],
                         lines[:4]+[lines[5],lines[4]],
                         lines+['fsync(4</private/fault>) = 0'],
                         lines[:4]+['openat(7</private/fault>, "anchor.lab", O_RDONLY|O_CLOEXEC|O_NOFOLLOW) = 8</private/fault/anchor.lab>']+lines[4:]):
            with self.assertRaises(ValueError):
                self.check(mutation,True)

    def test_reject_missing_or_reordered_control_steps(self):
        lines=self.trace(False)
        for i in range(len(lines)):
            with self.subTest(removed=i),self.assertRaises(ValueError):
                self.check(lines[:i]+lines[i+1:],False)
        for i in range(len(lines)-1):
            with self.subTest(swapped=i),self.assertRaises(ValueError):
                self.check(lines[:i]+[lines[i+1],lines[i]]+lines[i+2:],False)

    def test_marker_and_result_fail_closed(self):
        data=bytes(384)
        for mode in ("control","fault"):
            fault=mode=="fault"
            marker=dict(mode=mode,kind="anchor-temp-checkpoint",stage="CREATE_TEMP",completed=BEFORE,
                        prior_count=0,stopped=True,pid=101,worker_pid=102,lease_fd=4,parent_fd=7,
                        receipt=dict(command="append-1",pid=102,count=1,state="Observed",
                            observed_bytes=192,owned=True,writer_closed=True,reader_closed=True,
                            parent_closed=True,sha256=sha(data[:192])))
            result=dict(kind="anchor-temp-result",mode=mode,stage="FLUSH_TEMP" if fault else "RETURN_ACK",
                        completed=FAILED if fault else COMPLETE,count=0 if fault else 1,
                        stopped=fault,history_count=1 if fault else 2,ledger_receipts=2,
                        ledger_sha256=sha(data[:192]),errno=5 if fault else 0,reuse_rejected=fault,
                        acknowledged=not fault,worker_closed=True,authority="NONE")
            marker_check(marker,mode,data)
            result_check(result,mode,data)
            for field,value in (("parent_fd",4),("stopped",False),("receipt",{}),("completed",[])):
                with self.assertRaises(ValueError):
                    marker_check(dict(marker,**{field:value}),mode,data)
            for field,value in (("acknowledged",fault),("errno",30),("authority","TRUSTED"),
                                ("worker_closed",False),("completed",[]),("ledger_receipts",3)):
                with self.assertRaises(ValueError):
                    result_check(dict(result,**{field:value}),mode,data)
