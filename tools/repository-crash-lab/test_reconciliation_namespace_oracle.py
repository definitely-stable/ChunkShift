import unittest
from integrated_crash_oracle import sha
from reconciliation_namespace_oracle import MODES,transition,result
from reconciliation_read_eio_oracle import witness
from test_reconciliation_second_eio_oracle import make_trace,MARKER,PIPES,IMAGES


def second_for(mode):
    second=dict(IMAGES)
    if mode=="missing-anchor":
        del second["anchor.lab"]
    elif mode=="missing-ledger":
        del second["intent.lab"]
    elif mode=="residual-temp":
        second["anchor-1.tmp"]=bytes(160)
    return second


def receipt(images):
    ids={"anchor.lab":3,"intent.lab":4,"anchor-1.tmp":5}
    return dict(directory=dict(inode=[1,2]),peer=None,members={
        n:dict(inode=[1,ids[n]],size=len(v),sha256=sha(v),nlink=1)
        for n,v in images.items()})


def trace_for(mode):
    lines=make_trace("anchor.lab",False)[:-1]
    if mode in ("missing-anchor","missing-ledger"):
        i=11 if mode=="missing-anchor" else 15
        lines[i:i+4]=[lines[i].split(" = ")[0]+" = -1 ENOENT (No such file or directory)"]
    else:
        temp=[s.replace("anchor.lab","anchor-1.tmp") for s in lines[11:15]]
        temp[1]=temp[1].split(', "')[0]+', "'+r"\x00"*160+'", 161) = 160'
        lines[-1:-1]=temp
    return lines


def check(mode,lines):
    return witness({"101":"\n".join(f"{i+1:06}.000001 {s}" for i,s in enumerate(lines))},
        "/private","anchor.lab",False,IMAGES,checkpoint_line=MARKER,
        result_line="",pipes=PIPES,second_images=second_for(mode),unstable=True,
        namespace_change=mode)


class NamespaceTests(unittest.TestCase):
    def test_exact_membership(self):
        for mode in MODES:
            first,second=IMAGES,second_for(mode)
            transition(mode,receipt(first),receipt(second),first,second)
            if mode!="control":
                with self.assertRaises(ValueError):
                    transition(mode,receipt(first),receipt(first),first,first)
                changed=receipt(second)
                survivor=next(n for n in first if n in second)
                changed["members"][survivor]["inode"]=[1,88]
                with self.assertRaises(ValueError):
                    transition(mode,receipt(first),changed,first,second)

    def test_missing_and_temp_traces(self):
        for mode in MODES[1:]:
            lines=trace_for(mode)
            row=check(mode,lines)
            self.assertEqual(len(row["events"]),5 if mode=="residual-temp" else 4)
            self.assertEqual([x["errno"] for x in row["events"]],
                {"missing-anchor":[0,0,2,0],"missing-ledger":[0,0,0,2],
                 "residual-temp":[0,0,0,0,0]}[mode])
            for i in range(len(lines)):
                with self.subTest(mode=mode,remove=i),self.assertRaises(ValueError):
                    check(mode,lines[:i]+lines[i+1:])
            for i in range(len(lines)-1):
                with self.subTest(mode=mode,swap=i),self.assertRaises(ValueError):
                    check(mode,lines[:i]+[lines[i+1],lines[i]]+lines[i+2:])

    def test_wrong_errno_extra_temp_or_retry(self):
        for mode in MODES[1:3]:
            lines=trace_for(mode)
            i=next(i for i,s in enumerate(lines) if "ENOENT" in s)
            for bad in (lines[i].replace("ENOENT (No such file or directory)","EIO (Input/output error)"),
                        lines[i].replace("O_NOFOLLOW","O_CREAT")):
                with self.assertRaises(ValueError):
                    check(mode,lines[:i]+[bad]+lines[i+1:])
            with self.assertRaises(ValueError):
                check(mode,lines[:i]+[lines[i]]+lines[i:])
        lines=trace_for("residual-temp")
        with self.assertRaises(ValueError):
            check("residual-temp",[s.replace("anchor-1.tmp","anchor-0.tmp") for s in lines])

    def test_exact_refusal(self):
        err="Traceback (most recent call last):\nValueError: unstable snapshot\n"
        for mode in MODES[1:]:
            changed=receipt(second_for(mode))
            self.assertIsNone(result(mode,1,"",err,set(),changed,changed))
            for bad in ("ValueError: name changed","OSError: [Errno 5] Input/output error"):
                with self.assertRaises(ValueError):
                    result(mode,1,"",err.replace("ValueError: unstable snapshot",bad),set(),changed,changed)
            with self.assertRaises(ValueError):
                result(mode,1,"{}",err,set(),changed,changed)
            with self.assertRaises(ValueError):
                result(mode,1,"",err,{"temp"},changed,changed)
