import json
import unittest
from test_reconciliation_read_eio_oracle import ReadEioOracleTests, IMAGES
from reconciliation_read_eio_oracle import witness, ROLES, buffer_bytes

MARKER=json.dumps(dict(kind="first-snapshot-complete"))+"\n"
RESULT=json.dumps(dict(verdict="EXACT_OBSERVED_ONLY"))+"\n"
PIPES={"stdin":12,"stdout":11}


def make_trace(target,fault):
    base=ReadEioOracleTests()
    control=base.trace(target,False)
    first=control[1:9]
    rest=base.trace(target,True)[1:-1] if fault else control[9:-1]
    encoded=json.dumps(MARKER)
    return [control[0]]+first+[
        f"write(1<pipe:[11]>, {encoded}, {len(MARKER)}) = {len(MARKER)}",
        'read(0<pipe:[12]>, "continue\\n", 64) = 9',
    ]+rest+[control[-1]]+([] if fault else [
        f"write(1<pipe:[11]>, {json.dumps(RESULT)}, {len(RESULT)}) = {len(RESULT)}"])


def check(lines,target,fault):
    trace="\n".join(f"{i+1:06}.000001 {s}" for i,s in enumerate(lines))
    return witness({"101":trace},"/private",target,fault,IMAGES,checkpoint_line=MARKER,
                   result_line="" if fault else RESULT,pipes=PIPES)


class SecondSnapshotTests(unittest.TestCase):
    def test_completed_first_and_second_boundary(self):
        for target in ROLES:
            for fault in (False,True):
                row=check(make_trace(target,fault),target,fault)
                self.assertEqual([x["errno"] for x in row["events"][:2]],[0,0])
                self.assertEqual(len(row["events"]),3+ROLES.index(target) if fault else 4)
                self.assertEqual(row["errno"],5 if fault else 0)

    def test_missing_reordered_duplicate_handshake(self):
        for target in ROLES:
            for fault in (False,True):
                lines=make_trace(target,fault)
                for i in range(len(lines)):
                    with self.subTest(target=target,fault=fault,index=i),self.assertRaises(ValueError):
                        check(lines[:i]+lines[i+1:],target,fault)
                for i in range(len(lines)-1):
                    with self.subTest(target=target,fault=fault,swap=i),self.assertRaises(ValueError):
                        check(lines[:i]+[lines[i+1],lines[i]]+lines[i+2:],target,fault)
                for i in (9,10):
                    with self.assertRaises(ValueError):
                        check(lines[:i]+[lines[i]]+lines[i:],target,fault)

    def test_wrong_pipe_extra_output_and_early_result(self):
        for fault in (False,True):
            lines=make_trace("anchor.lab",fault)
            for i,old,new in ((9,"pipe:[11]","pipe:[88]"),(10,"pipe:[12]","pipe:[88]"),
                              (10,", 64)",", 65)")):
                with self.assertRaises(ValueError):
                    check(lines[:i]+[lines[i].replace(old,new)]+lines[i+1:],"anchor.lab",fault)
            extra='write(1<pipe:[11]>, "unexpected\\n", 11) = 11'
            for i in (0,10,len(lines)):
                with self.assertRaises(ValueError):
                    check(lines[:i]+[extra]+lines[i:],"anchor.lab",fault)
        lines=make_trace("anchor.lab",False)
        with self.assertRaises(ValueError):
            check(lines[:-2]+[lines[-1],lines[-2]],"anchor.lab",False)

    def test_first_snapshot_error_not_second(self):
        for target in ROLES:
            lines=ReadEioOracleTests().trace(target,True)
            with self.assertRaises(ValueError):
                check(lines,target,True)
