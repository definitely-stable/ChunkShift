import unittest

import test_anchor_temp_eio_oracle as temp_tests
from anchor_temp_eio_oracle import COMPLETE, marker_check, result_check, trace_check
from integrated_crash_oracle import sha


class ParentJournalTraceTests(unittest.TestCase):
    def trace(self, fault):
        lines=temp_tests.TempJournalTraceTests().trace(False)
        index=next(i for i,s in enumerate(lines) if s=='fsync(7</private/fault>) = 0')
        if fault:
            return lines[:index]+[lines[index].replace("= 0","= -1 EIO (Input/output error)")]+lines[-2:]
        return lines

    def check(self, lines, fault):
        return trace_check("\n".join(lines),"/private/fault",7,4,fault,parent_barrier=True)

    def test_control_and_fault(self):
        for fault in (False,True):
            result=self.check(self.trace(fault),fault)
            self.assertEqual(result["fsync_errno"],0)
            self.assertEqual(result["parent_fsync_errno"],5 if fault else 0)
            self.assertTrue(result["installed"])
            self.assertEqual(result["parent_sync"],0 if fault else 1)

    def test_fault_requires_all_prior_steps_and_exact_parent_failure(self):
        lines=self.trace(True)
        for i in range(len(lines)):
            with self.subTest(removed=i),self.assertRaises(ValueError):
                self.check(lines[:i]+lines[i+1:],True)
        for i in range(len(lines)-1):
            with self.subTest(swapped=i),self.assertRaises(ValueError):
                self.check(lines[:i]+[lines[i+1],lines[i]]+lines[i+2:],True)
        i=next(i for i,s in enumerate(lines) if "EIO" in s)
        for replacement in ("fsync(7</private/fault>) = 0",
                            "fsync(4</private/fault>) = -1 EIO (Input/output error)",
                            "fsync(7</private/fault>) = -1 EROFS (Read-only file system)"):
            with self.subTest(replacement=replacement),self.assertRaises(ValueError):
                self.check(lines[:i]+[replacement]+lines[i+1:],True)
        with self.assertRaises(ValueError):
            self.check(temp_tests.TempJournalTraceTests().trace(True),True)
        with self.assertRaises(ValueError):
            self.check(lines[:i+1]+[lines[i]]+lines[i+1:],True)
        with self.assertRaises(ValueError):
            self.check(lines[:i+1]+self.trace(False)[i+1:-2]+lines[-2:],True)

    def test_marker_and_result(self):
        data=bytes(384)
        for mode in ("control","fault"):
            fault=mode=="fault"
            marker=dict(mode=mode,kind="anchor-parent-checkpoint",stage="REPLACE_CURRENT",
                        completed=COMPLETE[:8],prior_count=0,stopped=True,pid=101,worker_pid=102,
                        lease_fd=4,parent_fd=7,receipt=dict(command="append-1",pid=102,count=1,
                        state="Observed",observed_bytes=192,owned=True,writer_closed=True,
                        reader_closed=True,parent_closed=True,sha256=sha(data[:192])))
            result=dict(kind="anchor-parent-result",mode=mode,
                        stage="FLUSH_PARENT" if fault else "RETURN_ACK",
                        completed=COMPLETE[:9] if fault else COMPLETE,count=0 if fault else 1,
                        stopped=fault,history_count=1 if fault else 2,ledger_receipts=2,
                        ledger_sha256=sha(data[:192]),errno=5 if fault else 0,
                        reuse_rejected=fault,acknowledged=not fault,worker_closed=True,authority="NONE")
            marker_check(marker,mode,data,parent_barrier=True)
            result_check(result,mode,data,parent_barrier=True)
            for field,value in (("stage","FLUSH_PARENT"),("completed",COMPLETE[:9]),("receipt",{})):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    marker_check(dict(marker,**{field:value}),mode,data,parent_barrier=True)
            for field,value in (("stage","FLUSH_TEMP"),("completed",COMPLETE[:4]),("acknowledged",fault),
                                ("authority","TRUSTED"),("ledger_receipts",3),("reuse_rejected",not fault)):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    result_check(dict(result,**{field:value}),mode,data,parent_barrier=True)
