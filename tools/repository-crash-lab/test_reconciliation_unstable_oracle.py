import json
import unittest
from copy import deepcopy
from integrated_crash_oracle import sha
from reconciliation_unstable_oracle import MODES,transition,result
from reconciliation_read_eio_oracle import witness
from test_reconciliation_second_eio_oracle import make_trace,MARKER,PIPES,IMAGES


def receipt(images):
    return dict(directory=dict(inode=[1,2]),peer=None,members={
        n:dict(inode=[1,i+3],size=len(v),sha256=sha(v),nlink=1)
        for i,(n,v) in enumerate(images.items())})


class UnstableTests(unittest.TestCase):
    def test_exact_mutations(self):
        for mode in MODES:
            first=dict(IMAGES)
            second=dict(first)
            if mode=="anchor-bytes":
                second["anchor.lab"]=bytes(160)
            if mode=="joint-advance":
                second["anchor.lab"]=bytes(160)
                second["intent.lab"]+=bytes(192)
            before,changed=receipt(first),receipt(second)
            if mode=="anchor-inode":
                changed["members"]["anchor.lab"]["inode"]=[1,88]
            transition(mode,before,changed,first,second)
            if mode!="control":
                with self.assertRaises(ValueError):
                    transition(mode,before,before,first,first)

    def test_unstable_refusal(self):
        before=receipt(IMAGES)
        err="Traceback (most recent call last):\nValueError: unstable snapshot\n"
        for mode in MODES[1:]:
            self.assertIsNone(result(mode,1,"",err,set(),before,before))
            for code,out,e,emitted,after in [(0,"",err,set(),before),(1,"{}",err,set(),before),
                    (1,"",err.replace("unstable","wrong"),set(),before),
                    (1,"",err,{"anchor"},before),(1,"",err,set(),{})]:
                with self.assertRaises(ValueError):
                    result(mode,code,out,e,emitted,before,after)

    def test_second_payload_and_no_result(self):
        lines=make_trace("anchor.lab",False)[:-1]
        def check(lines,second):
            return witness({"101":"\n".join(f"{i+1:06}.000001 {s}" for i,s in enumerate(lines))},
                "/private","anchor.lab",False,IMAGES,checkpoint_line=MARKER,
                result_line="",pipes=PIPES,second_images=second,unstable=True)
        check(lines,IMAGES)
        second=dict(IMAGES)
        second["anchor.lab"]=bytes([255])+IMAGES["anchor.lab"][1:]
        changed=list(lines)
        changed[12]=changed[12].replace(r"\x00",r"\xff",1)
        check(changed,second)
        with self.assertRaises(ValueError):
            check(lines,second)
        with self.assertRaises(ValueError):
            check(make_trace("anchor.lab",False),IMAGES)
