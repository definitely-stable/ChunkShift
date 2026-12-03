import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from pack_native_eio_oracle import TARGETS,PREFIX,REQUEST,SIZES,native_plan,refusal,geometry_name,output_inventory


class NativeEioTests(unittest.TestCase):
    def calls(self,mode,partial=False):
        tag="4</fixture/pack.lab>"
        lines=[f'pread64({tag}, "data", {n}, {o}) = {n}' for o,n in PREFIX[mode]]
        o,n=REQUEST[mode]
        if partial:
            p=TARGETS[mode]-o
            lines.append(f'pread64({tag}, "data"..., {n}, {o}) = {p}')
            o+=p;n-=p
        lines.append(f"pread64({tag}, 0x1234, {n}, {o}) = -1 EIO (Input/output error)")
        return lines,tag

    def test_exact_native_boundaries(self):
        for mode in TARGETS:
            calls,tag=self.calls(mode)
            self.assertEqual(native_plan(calls,tag,mode)[-1]["errno"],5)
            for bad in (calls[:-1],calls+[calls[-1]],
                        calls[:-1]+[calls[-1].replace("EIO","EINVAL")],
                        calls[:-1]+[calls[-1].replace("0x1234",'"data"')],
                        calls[:-1]+[calls[-1].replace(") = -1 EIO (Input/output error)",") = 1")]):
                with self.assertRaises(ValueError):
                    native_plan(bad,tag,mode)
        calls,tag=self.calls("native-payload",True)
        self.assertEqual(native_plan(calls,tag,"native-payload")[-1]["offset"],8192)
        with self.assertRaises(ValueError):
            native_plan(calls[:-2]+[calls[-2].replace("= 8128","= 8127"),calls[-1]],tag,"native-payload")

    def test_structural_error_not_native(self):
        err="Traceback:\n in read_pack\n in verify_fd\nValueError: actual Pack verifier failed\n"
        native="System.IO.IOException: Input/output error\n at RawPackReader.VerifyAsync()\n"
        refusal(1,"",err,"",native,[])
        for bad in (native.replace("IOException","InvalidDataException"),
                    native.replace("Input/output error","Other error"),native+"AggregateException"):
            with self.assertRaises(ValueError):
                refusal(1,"",err,"",bad,[])

    def test_supervisor_namespace_and_unexpected_observer_output(self):
        for suite in ("sha256","blake3"):
            for mode in TARGETS:
                with TemporaryDirectory() as tmp:
                    evidence=Path(tmp)
                    key=suite+"-"+mode
                    control=key+"-control"
                    fault=key+"-fault"
                    for phase in ("prepared","control","fault"):
                        for member,size in SIZES.items():
                            for offset in range(0,size,4096):
                                (evidence/geometry_name(key,phase,member,offset)).touch()
                    self.assertEqual(len(list(evidence.iterdir())),57)
                    self.assertEqual(output_inventory(evidence,control,True),set())
                    self.assertEqual(output_inventory(evidence,fault,True),set())
                    expected={control+"-"+n+".bin" for n in SIZES}|{
                        f"snapshot-{control}-{p}-{n}.bin" for p in ("first","second") for n in SIZES}|{
                        f"snapshot-{control}.json"}
                    for name in expected:
                        (evidence/name).touch()
                    self.assertEqual(output_inventory(evidence,control,False),expected)
                    for name in (control+"-extra.bin","snapshot-"+control+"-extra.json",
                                 fault+"-pack.lab.bin","snapshot-"+fault+".json"):
                        p=evidence/name
                        p.touch()
                        with self.assertRaises(ValueError):
                            output_inventory(evidence,control if control in name else fault,fault in name)
                        p.unlink()
                    (evidence/next(iter(expected))).unlink()
                    with self.assertRaises(ValueError):
                        output_inventory(evidence,control,False)
        for args in (("bad","control","pack.lab",0),("sha256-native-header","bad","pack.lab",0),
                     ("sha256-native-header","control","pack.lab",1),
                     ("sha256-native-header","control","pack.lab",69632)):
            with self.assertRaises(ValueError):
                geometry_name(*args)
